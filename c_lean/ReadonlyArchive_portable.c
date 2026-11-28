/* Cross-platform Zero-Commit ReadonlyArchive loader for Lean 4.33.1 standalone .olean archives.
 *
 * - Windows: PAGE_READONLY + MapViewOfFileEx at the saved .olean base address (zero pagefile commit).
 * - Linux / POSIX: mmap(..., PROT_READ, MAP_PRIVATE | MAP_NORESERVE | MAP_FIXED_NOREPLACE, fd, 0)
 *   (fallback on kernels without MAP_FIXED_NOREPLACE or MAP_NORESERVE: hint-address mmap + exact check).
 *
 * Link with -DALPOGE_EXPLICIT (for Lean 4.33.1 @[extern "alpoge_read_module"] 2-arg IO ABI)
 * or -Wl,--wrap=lean_compacted_region_read (3-arg stock runtime ABI).
 *
 * Safety:
 *  - Compile-time 64-bit ABI assertion; fast path disabled automatically under ASan/TSan.
 *  - Verifies exact Lean 4.33.1 header magic, pinned git commit hash, page alignment, regular file
 *    type, and canonical path containment (realpath on POSIX; .. rejection on all platforms).
 *  - On any mismatch, non-archive path, or address collision, transparently falls back to Lean's
 *    standard __real_lean_compacted_region_read with a valid world token.
 */
#define _GNU_SOURCE
#include <lean/lean.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

_Static_assert(sizeof(void *) == 8, "ZeroCommitSlice requires 64-bit pointers");

#ifdef _WIN32
  #include <windows.h>
#else
  #include <fcntl.h>
  #include <stdatomic.h>
  #include <sys/mman.h>
  #include <sys/stat.h>
  #include <unistd.h>
#endif

#if defined(__SANITIZE_ADDRESS__) || defined(__SANITIZE_THREAD__)
  #define ZCS_SANITIZER_BUILD 1
#elif defined(__has_feature)
  #if __has_feature(address_sanitizer) || __has_feature(thread_sanitizer)
    #define ZCS_SANITIZER_BUILD 1
  #else
    #define ZCS_SANITIZER_BUILD 0
  #endif
#else
  #define ZCS_SANITIZER_BUILD 0
#endif

#ifdef ALPOGE_EXPLICIT
  #define __real_lean_compacted_region_read lean_compacted_region_read
#endif

extern lean_object *__real_lean_compacted_region_read(lean_object *, lean_object *, lean_object *);

#ifdef _WIN32
  static LONG64 g_mapped = 0, g_fallback = 0, g_mapped_bytes = 0;
  static LONG g_started = 0;
#else
  static _Atomic uint64_t g_mapped = 0, g_fallback = 0, g_mapped_bytes = 0;
  static _Atomic int g_started = 0;
#endif

static void show_counts(void) {
#ifdef _WIN32
    fprintf(stderr, "ZeroCommitSlice [Windows PAGE_READONLY]: mapped=%llu bytes=%llu fallbacks=%llu\n",
            (unsigned long long)g_mapped, (unsigned long long)g_mapped_bytes, (unsigned long long)g_fallback);
#else
    fprintf(stderr, "ZeroCommitSlice [POSIX MAP_PRIVATE]: mapped=%llu bytes=%llu fallbacks=%llu\n",
            (unsigned long long)atomic_load(&g_mapped),
            (unsigned long long)atomic_load(&g_mapped_bytes),
            (unsigned long long)atomic_load(&g_fallback));
#endif
}

static int has_parent_traversal(const char *path) {
    const char *p = path;
    while (*p) {
        while (*p == '/'
#ifdef _WIN32
               || *p == '\\'
#endif
        ) {
            p++;
        }
        if (p[0] == '.' && p[1] == '.' &&
            (p[2] == '\0' || p[2] == '/'
#ifdef _WIN32
             || p[2] == '\\'
#endif
            )) {
            return 1;
        }
        while (*p && *p != '/'
#ifdef _WIN32
               && *p != '\\'
#endif
        ) {
            p++;
        }
    }
    return 0;
}

#ifndef _WIN32
static int in_root_posix(const char *path, const char *root, char out_real[PATH_MAX]) {
    if (!path || !root || !root[0]) return 0;
    if (has_parent_traversal(path) || has_parent_traversal(root)) return 0;
    char r_real[PATH_MAX];
    if (!realpath(root, r_real) || !realpath(path, out_real)) return 0;
    size_t n = strlen(r_real);
    while (n > 1 && r_real[n - 1] == '/') n--;
    if (strlen(out_real) <= n) return 0;
    if (strncmp(out_real, r_real, n) != 0) return 0;
    return out_real[n] == '/';
}
#else
static int in_root(const char *path, const char *root) {
    if (!path || !root || !root[0]) return 0;
    if (has_parent_traversal(path) || has_parent_traversal(root)) return 0;
    size_t n = strlen(root);
    while (n > 1 && (root[n - 1] == '\\' || root[n - 1] == '/')) n--;
    if (strlen(path) <= n) return 0;
    for (size_t i = 0; i < n; i++) {
        if ((path[i] == '/' || path[i] == '\\') && (root[i] == '/' || root[i] == '\\')) continue;
        if (_strnicmp(path + i, root + i, 1) != 0) return 0;
    }
    return path[n] == '\\' || path[n] == '/';
}
#endif

static int check_olean_header(const unsigned char prefix[96], uint64_t file_size,
                              uintptr_t *out_base, uintptr_t *out_ptr) {
    static const char toolcommit[] = "819816b2e0a3bf405af45ae5c7af2491d8f5bee6";
    if (file_size < 96) return 0;
    if (memcmp(prefix, "olean\002\0014.33.1", 13) != 0) return 0;
    if (memcmp(prefix + 40, toolcommit, 40) != 0) return 0;
    uintptr_t base = 0, ptr = 0;
    memcpy(&base, prefix + 80, sizeof(base));
    memcpy(&ptr, prefix + 88, sizeof(ptr));
#ifdef _WIN32
    const uintptr_t align = 65536;
#else
    long ps = sysconf(_SC_PAGESIZE);
    const uintptr_t align = (ps > 0) ? (uintptr_t)ps : 4096;
#endif
    if (!base || (base % align) != 0 || ptr < base + 96 || (ptr % sizeof(void *)) != 0) return 0;
    if ((uint64_t)(ptr - base) > file_size - sizeof(lean_object)) return 0;
    *out_base = base;
    *out_ptr = ptr;
    return 1;
}

static lean_object *wrap_compacted_region(lean_object *path, uintptr_t base, uintptr_t ptr, size_t file_len) {
    lean_object *root = (lean_object *)ptr;
    lean_object *region = lean_alloc_ctor(0, 2, sizeof(size_t) * 3 + 1);
    lean_inc(path);
    lean_ctor_set(region, 0, path);
    lean_ctor_set(region, 1, root);
    lean_ctor_set_usize(region, 2, file_len);
    lean_ctor_set_usize(region, 3, base);
    lean_ctor_set_usize(region, 4, ptr - base);
    lean_ctor_set_uint8(region, sizeof(void *) * 5, 1); /* mmap-backed flag for CompactedRegion.free */
    lean_object *pair = lean_alloc_ctor(0, 2, 0);
    lean_ctor_set(pair, 0, root);
    lean_ctor_set(pair, 1, region);
    return lean_io_result_mk_ok(pair);
}

static lean_object *read_archive_impl(lean_object *path, lean_object *deps, lean_object *world) {
#if ZCS_SANITIZER_BUILD
    return __real_lean_compacted_region_read(path, deps, world);
#else
    const char *original = lean_string_cstr(path);
    const char *plain = strncmp(original, "\\\\?\\", 4) == 0 ? original + 4 : original;
    const size_t pathlen = strlen(plain);
    if (lean_array_size(deps) != 0 || pathlen < 6 || strcmp(plain + pathlen - 6, ".olean") != 0) {
        return __real_lean_compacted_region_read(path, deps, world);
    }

#ifdef _WIN32
    if (!(in_root(plain, getenv("ALPOGE_READONLY_ARCHIVE")) || in_root(plain, getenv("ALPOGE_READONLY_PACK_DIR")))) {
        return __real_lean_compacted_region_read(path, deps, world);
    }
    if (InterlockedCompareExchange(&g_started, 1, 0) == 0) atexit(show_counts);
    wchar_t wide[32768];
    if (!MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, original, -1, wide, 32768)) goto fallback_read;
    HANDLE input = CreateFileW(wide, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    if (input == INVALID_HANDLE_VALUE) goto fallback_read;
    unsigned char prefix[96];
    DWORD nread = 0;
    LARGE_INTEGER len;
    uintptr_t base = 0, ptr = 0;
    if (!GetFileSizeEx(input, &len) || len.QuadPart < 96 ||
        !ReadFile(input, prefix, sizeof(prefix), &nread, NULL) ||
        nread != sizeof(prefix) || !check_olean_header(prefix, (uint64_t)len.QuadPart, &base, &ptr)) {
        CloseHandle(input);
        goto fallback_read;
    }
    HANDLE mapping = CreateFileMappingW(input, NULL, PAGE_READONLY, 0, 0, NULL);
    CloseHandle(input);
    if (!mapping) goto fallback_read;
    void *view = MapViewOfFileEx(mapping, FILE_MAP_READ, 0, 0, 0, (void *)base);
    CloseHandle(mapping);
    if (view != (void *)base) {
        if (view) UnmapViewOfFile(view);
        goto fallback_read;
    }
    LONG64 nm = InterlockedIncrement64(&g_mapped);
    InterlockedAdd64(&g_mapped_bytes, len.QuadPart);
    if (nm == 1 || nm % 1000 == 0) {
        fprintf(stderr, "ZeroCommitSlice: mapped=%llu bytes=%llu fallbacks=%llu\n",
                (unsigned long long)nm, (unsigned long long)g_mapped_bytes, (unsigned long long)g_fallback);
        fflush(stderr);
    }
    return wrap_compacted_region(path, base, ptr, (size_t)len.QuadPart);
fallback_read:
    InterlockedIncrement64(&g_fallback);
    return __real_lean_compacted_region_read(path, deps, world);
#else
    char resolved[PATH_MAX];
    if (!(in_root_posix(plain, getenv("ALPOGE_READONLY_ARCHIVE"), resolved) ||
          in_root_posix(plain, getenv("ALPOGE_READONLY_PACK_DIR"), resolved))) {
        return __real_lean_compacted_region_read(path, deps, world);
    }
    int expected = 0;
    if (atomic_compare_exchange_strong(&g_started, &expected, 1)) atexit(show_counts);
    int open_flags = O_RDONLY | O_CLOEXEC;
  #ifdef O_NOFOLLOW
    open_flags |= O_NOFOLLOW;
  #endif
    int fd = open(resolved, open_flags);
    if (fd < 0) goto fallback_read;
    struct stat st;
    unsigned char prefix[96];
    uintptr_t base = 0, ptr = 0;
    if (fstat(fd, &st) != 0 || !S_ISREG(st.st_mode) || st.st_size < 96 ||
        pread(fd, prefix, sizeof(prefix), 0) != (ssize_t)sizeof(prefix) ||
        !check_olean_header(prefix, (uint64_t)st.st_size, &base, &ptr)) {
        close(fd);
        goto fallback_read;
    }
    int flags = MAP_PRIVATE;
  #ifdef MAP_NORESERVE
    flags |= MAP_NORESERVE;
  #endif
  #ifdef MAP_FIXED_NOREPLACE
    flags |= MAP_FIXED_NOREPLACE;
  #endif
    void *view = mmap((void *)base, (size_t)st.st_size, PROT_READ, flags, fd, 0);
    close(fd);
    if (view == MAP_FAILED) goto fallback_read;
    if (view != (void *)base) {
        munmap(view, (size_t)st.st_size);
        goto fallback_read;
    }
    uint64_t nm = atomic_fetch_add(&g_mapped, 1) + 1;
    uint64_t nb = atomic_fetch_add(&g_mapped_bytes, (uint64_t)st.st_size) + (uint64_t)st.st_size;
    if (nm == 1 || nm % 1000 == 0) {
        fprintf(stderr, "ZeroCommitSlice [POSIX]: mapped=%llu bytes=%llu fallbacks=%llu\n",
                (unsigned long long)nm, (unsigned long long)nb, (unsigned long long)atomic_load(&g_fallback));
        fflush(stderr);
    }
    return wrap_compacted_region(path, base, ptr, (size_t)st.st_size);
fallback_read:
    atomic_fetch_add(&g_fallback, 1);
    return __real_lean_compacted_region_read(path, deps, world);
#endif
#endif
}

#ifdef ALPOGE_EXPLICIT
/* Exact 2-argument C ABI generated by Lean 4.33.1 for:
 * @[extern "alpoge_read_module"] opaque archiveRead (p : @& FilePath) (deps : @& Array CompactedRegion) : IO (...)
 */
lean_object *alpoge_read_module(lean_object *path, lean_object *deps) {
    return read_archive_impl(path, deps, lean_io_mk_world());
}
#else
lean_object *__wrap_lean_compacted_region_read(lean_object *path, lean_object *deps, lean_object *world) {
    return read_archive_impl(path, deps, world);
}
#endif
