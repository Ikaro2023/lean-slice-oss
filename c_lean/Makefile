# Portable POSIX (Linux/macOS) Makefile for ZeroCommitSlice & LeanXRayDump (pinned Lean 4.33.1)
LEAN_SYSROOT ?= $(shell lean --print-prefix)
LEAN := $(LEAN_SYSROOT)/bin/lean
LEANC := $(LEAN_SYSROOT)/bin/leanc
CC ?= cc
# D2: Linux `leanc -leanshared` adds only `-lLake_shared`; D5: RUNPATH so the binaries start without LD_LIBRARY_PATH.
LEAN_LINK_SHARED := -leanshared -lleanshared -Wl,-rpath,"$(LEAN_SYSROOT)/lib/lean"
override BUILD_DIR := $(CURDIR)/build

.PHONY: all clean check-c check-sysroot

all: $(BUILD_DIR)/SliceFrontendV2_OSS $(BUILD_DIR)/LeanXRayDump

check-sysroot:
	@"$(LEAN)" --version | grep -q "4.33.1" || (echo "ERROR: requires pinned Lean 4.33.1 sysroot"; exit 1)
	@"$(LEAN)" --version | grep -q "819816b2e0a3bf405af45ae5c7af2491d8f5bee6" || (echo "ERROR: commit mismatch"; exit 1)

$(BUILD_DIR):
	mkdir -p "$(BUILD_DIR)"

$(BUILD_DIR)/SliceFrontendV2_OSS.c: SliceFrontendV2_OSS.lean | check-sysroot $(BUILD_DIR)
	"$(LEAN)" -j 1 -R . -c "$@" SliceFrontendV2_OSS.lean

$(BUILD_DIR)/generated_abi_check.h: $(BUILD_DIR)/SliceFrontendV2_OSS.c
	{ echo "#include <lean/lean.h>"; grep -E "alpoge_read_module\(" "$(BUILD_DIR)/SliceFrontendV2_OSS.c" | head -n 1; } > "$@"
	grep -q "alpoge_read_module(" "$@"

$(BUILD_DIR)/ReadonlyArchive_portable.o: ReadonlyArchive_portable.c $(BUILD_DIR)/generated_abi_check.h | check-sysroot $(BUILD_DIR)
	"$(CC)" -O2 -DALPOGE_EXPLICIT -Wall -Wextra -Werror -I"$(LEAN_SYSROOT)/include" -include "$(BUILD_DIR)/generated_abi_check.h" -c ReadonlyArchive_portable.c -o "$@"

check-c: $(BUILD_DIR)/ReadonlyArchive_portable.o

$(BUILD_DIR)/SliceFrontendV2_OSS: $(BUILD_DIR)/SliceFrontendV2_OSS.c $(BUILD_DIR)/ReadonlyArchive_portable.o
	"$(LEANC)" $(LEAN_LINK_SHARED) -O2 -o "$@" "$(BUILD_DIR)/SliceFrontendV2_OSS.c" "$(BUILD_DIR)/ReadonlyArchive_portable.o"

$(BUILD_DIR)/LeanXRayDump.c: LeanXRayDump.lean | check-sysroot $(BUILD_DIR)
	"$(LEAN)" -j 1 -R . -c "$@" LeanXRayDump.lean

$(BUILD_DIR)/LeanXRayDump: $(BUILD_DIR)/LeanXRayDump.c
	"$(LEANC)" $(LEAN_LINK_SHARED) -O2 -o "$@" "$(BUILD_DIR)/LeanXRayDump.c"

clean:
	rm -f "$(BUILD_DIR)/ReadonlyArchive_portable.o" \
	      "$(BUILD_DIR)/SliceFrontendV2_OSS.c" \
	      "$(BUILD_DIR)/SliceFrontendV2_OSS" \
	      "$(BUILD_DIR)/LeanXRayDump.c" \
	      "$(BUILD_DIR)/LeanXRayDump" \
	      "$(BUILD_DIR)/generated_abi_check.h"
