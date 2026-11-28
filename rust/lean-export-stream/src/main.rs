use lean_export_stream::{
    audit_file, default_permitted_axiom_paths, parse_dotted_str_path, NamePath,
};
use std::collections::HashSet;
use std::ffi::OsString;
use std::fs;
use std::io::{self, Write};
use std::path::{Path, PathBuf};
use std::process::ExitCode;

fn usage() {
    let _ = writeln!(
        io::stderr(),
        "Usage: lean-export-stream --export <file.export> [--liveness] [--out <receipt.json>] [--expect-sha256 <hex>] [--permit <dotted.axiom>...]\n\
         Note: Passing one or more --permit flags replaces the default whitelist (propext, Classical.choice, Quot.sound)."
    );
}

fn same_path_or_file(a: &Path, b: &Path) -> bool {
    if let (Ok(ca), Ok(cb)) = (fs::canonicalize(a), fs::canonicalize(b)) {
        return ca == cb;
    }
    a == b
}

fn write_atomic(out: &Path, content: &str) -> io::Result<()> {
    if out.is_dir() {
        return Err(io::Error::new(io::ErrorKind::InvalidInput, "output path is a directory"));
    }
    let parent = out.parent().filter(|p| !p.as_os_str().is_empty()).unwrap_or_else(|| Path::new("."));
    fs::create_dir_all(parent)?;
    let stem = out.file_name().and_then(|s| s.to_str()).unwrap_or("receipt");
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    let tmp_path = parent.join(format!(".{stem}.tmp.{}.{nanos}", std::process::id()));
    let mut f = fs::OpenOptions::new().create_new(true).write(true).open(&tmp_path)?;
    if let Err(e) = f.write_all(content.as_bytes()).and_then(|_| f.sync_all()) {
        drop(f);
        let _ = fs::remove_file(&tmp_path);
        return Err(e);
    }
    drop(f);
    if let Err(e) = fs::rename(&tmp_path, out) {
        let _ = fs::remove_file(&tmp_path);
        return Err(e);
    }
    Ok(())
}

fn main() -> ExitCode {
    let args: Vec<OsString> = std::env::args_os().skip(1).collect();
    let mut export_path: Option<PathBuf> = None;
    let mut out_path: Option<PathBuf> = None;
    let mut expect_sha: Option<String> = None;
    let mut compute_liveness = false;
    let mut custom_permitted: Vec<String> = Vec::new();

    let mut i = 0;
    while i < args.len() {
        let arg = args[i].to_string_lossy();
        match arg.as_ref() {
            "--export" if i + 1 < args.len() => {
                export_path = Some(PathBuf::from(&args[i + 1]));
                i += 2;
            }
            "--out" if i + 1 < args.len() => {
                out_path = Some(PathBuf::from(&args[i + 1]));
                i += 2;
            }
            "--expect-sha256" if i + 1 < args.len() => {
                expect_sha = Some(args[i + 1].to_string_lossy().to_lowercase());
                i += 2;
            }
            "--permit" if i + 1 < args.len() => {
                custom_permitted.push(args[i + 1].to_string_lossy().into_owned());
                i += 2;
            }
            "--liveness" => {
                compute_liveness = true;
                i += 1;
            }
            "-h" | "--help" => {
                usage();
                return ExitCode::SUCCESS;
            }
            other => {
                let _ = writeln!(io::stderr(), "Unknown argument: {other}");
                usage();
                return ExitCode::from(2);
            }
        }
    }

    let Some(path) = export_path else {
        usage();
        return ExitCode::from(2);
    };

    if let Some(ref out) = out_path {
        if same_path_or_file(&path, out) {
            let _ = writeln!(io::stderr(), "Refusing to overwrite input export with --out");
            return ExitCode::from(2);
        }
    }

    let permitted: HashSet<NamePath> = if custom_permitted.is_empty() {
        default_permitted_axiom_paths()
    } else {
        custom_permitted.iter().map(|s| parse_dotted_str_path(s)).collect()
    };

    let label = path
        .file_name()
        .map(|s| s.to_string_lossy().into_owned())
        .unwrap_or_else(|| path.display().to_string());

    match audit_file(&path, &label, &permitted, compute_liveness) {
        Ok(mut report) => {
            if let Some(exp) = expect_sha {
                if report.sha256 != exp {
                    report.passed = false;
                    report.errors_count += 1;
                    report.errors_sample.push(format!("sha256 mismatch: expected {exp}, got {}", report.sha256));
                }
            }
            let json = serde_json::to_string_pretty(&report).expect("serialize report") + "\n";
            if let Some(out) = out_path {
                if let Err(e) = write_atomic(&out, &json) {
                    let _ = writeln!(io::stderr(), "Failed to write {}: {e}", out.display());
                    return ExitCode::from(2);
                }
            } else {
                let mut stdout = io::stdout().lock();
                if let Err(e) = stdout.write_all(json.as_bytes()).and_then(|_| stdout.flush()) {
                    let _ = writeln!(io::stderr(), "Failed writing stdout: {e}");
                    return ExitCode::from(2);
                }
            }
            let mut stderr = io::stderr().lock();
            if let Some(ref liv) = report.liveness {
                let _ = writeln!(
                    stderr,
                    "[lean-export-stream] passed={} size={:.2}MiB time={}ms ({:.1} MiB/s) axioms={:?} proof_only={:.2}% (shared>=2={}, modeled_ratio={:.2}x)",
                    report.passed,
                    report.size_mib,
                    report.elapsed_ms,
                    report.throughput_mib_s,
                    report.axioms_found,
                    liv.theorem_proof_only_pct,
                    liv.shared_proof_only_exprs_ge2_thms,
                    liv.modeled_serialized_expr_ratio
                );
            } else {
                let _ = writeln!(
                    stderr,
                    "[lean-export-stream] passed={} size={:.2}MiB time={}ms ({:.1} MiB/s) axioms={:?} errors={}",
                    report.passed,
                    report.size_mib,
                    report.elapsed_ms,
                    report.throughput_mib_s,
                    report.axioms_found,
                    report.errors_count
                );
            }
            if report.passed {
                ExitCode::SUCCESS
            } else {
                ExitCode::from(1)
            }
        }
        Err(e) => {
            let _ = writeln!(io::stderr(), "Error reading {}: {e}", path.display());
            ExitCode::from(2)
        }
    }
}
