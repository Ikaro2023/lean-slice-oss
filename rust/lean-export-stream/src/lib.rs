//! Streaming NDJSON `lean4export 3.1.0` structural, SHA-256, contiguous-ID, back-reference,
//! and tagged-name axiom-whitelist verifier with optional structural proof-body liveness analysis.
//!
//! Epistemic scope:
//! - This tool is a pre-flight structural, back-reference, and tagged-name axiom-whitelist auditor.
//! - It does NOT perform dependent typechecking and does NOT verify axiom type/universe signatures
//!   (which remain the responsibility of full kernels: `lean`, `leanchecker`, `nanoda_bin`, `con-ron`, `con-leche`).
//! - In `--liveness` mode, the expression-graph partition is O(#exprs) in memory and produces a
//!   serialized structural node-count model (not an OS page-eviction measurement).

use serde::de::{self, DeserializeSeed, MapAccess, SeqAccess, Visitor};
use serde::Serialize;
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::collections::{BTreeMap, BTreeSet, HashSet};
use std::fmt;
use std::fs::File;
use std::io::{BufRead, BufReader};
use std::path::Path;
use std::time::Instant;

pub const TOOL_VERSION: &str = env!("CARGO_PKG_VERSION");
pub const MAX_LINE_BYTES: usize = 64 * 1024 * 1024; // 64 MiB single-record cap

#[derive(Debug, Clone, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize)]
#[serde(tag = "kind", content = "value")]
pub enum NameComp {
    #[serde(rename = "str")]
    Str(String),
    #[serde(rename = "num")]
    Num(u32),
}

pub type NamePath = Vec<NameComp>;

pub fn default_permitted_axiom_paths() -> HashSet<NamePath> {
    let mut s = HashSet::new();
    s.insert(vec![NameComp::Str("propext".into())]);
    s.insert(vec![NameComp::Str("Classical".into()), NameComp::Str("choice".into())]);
    s.insert(vec![NameComp::Str("Quot".into()), NameComp::Str("sound".into())]);
    s
}

pub fn parse_dotted_str_path(s: &str) -> NamePath {
    if s.is_empty() {
        vec![]
    } else {
        s.split('.').map(|seg| NameComp::Str(seg.to_string())).collect()
    }
}

pub fn format_name_path(path: &[NameComp]) -> String {
    let mut out = String::new();
    for (i, c) in path.iter().enumerate() {
        if i > 0 {
            out.push('.');
        }
        match c {
            NameComp::Str(s) => out.push_str(s),
            NameComp::Num(n) => out.push_str(&n.to_string()),
        }
    }
    out
}

/// Strict JSON parser rejecting duplicate object keys at EVERY nesting level.
#[derive(Debug, Clone)]
enum StrictJson {
    Null,
    Bool(bool),
    U64(u64),
    I64(i64),
    F64(f64),
    Str(String),
    Arr(Vec<StrictJson>),
    Obj(Vec<(String, StrictJson)>),
}

impl StrictJson {
    fn as_obj(&self) -> Option<&[(String, StrictJson)]> {
        match self {
            StrictJson::Obj(entries) => Some(entries),
            _ => None,
        }
    }
    fn get(&self, key: &str) -> Option<&StrictJson> {
        self.as_obj()?.iter().find(|(k, _)| k == key).map(|(_, v)| v)
    }
    fn as_u64(&self) -> Option<u64> {
        match self {
            StrictJson::U64(v) => Some(*v),
            _ => None,
        }
    }
    fn as_bool(&self) -> Option<bool> {
        match self {
            StrictJson::Bool(b) => Some(*b),
            _ => None,
        }
    }
    fn as_str(&self) -> Option<&str> {
        match self {
            StrictJson::Str(s) => Some(s.as_str()),
            _ => None,
        }
    }
    fn as_arr(&self) -> Option<&[StrictJson]> {
        match self {
            StrictJson::Arr(a) => Some(a.as_slice()),
            _ => None,
        }
    }
    fn to_serde_value(&self) -> Value {
        match self {
            StrictJson::Null => Value::Null,
            StrictJson::Bool(b) => Value::Bool(*b),
            StrictJson::U64(u) => Value::Number((*u).into()),
            StrictJson::I64(i) => Value::Number((*i).into()),
            StrictJson::F64(f) => serde_json::Number::from_f64(*f).map(Value::Number).unwrap_or(Value::Null),
            StrictJson::Str(s) => Value::String(s.clone()),
            StrictJson::Arr(a) => Value::Array(a.iter().map(StrictJson::to_serde_value).collect()),
            StrictJson::Obj(entries) => {
                let mut map = serde_json::Map::new();
                for (k, v) in entries {
                    map.insert(k.clone(), v.to_serde_value());
                }
                Value::Object(map)
            }
        }
    }
}

struct StrictJsonSeed;

impl<'de> DeserializeSeed<'de> for StrictJsonSeed {
    type Value = StrictJson;
    fn deserialize<D: serde::Deserializer<'de>>(self, deserializer: D) -> Result<Self::Value, D::Error> {
        struct StrictVisitor;
        impl<'de> Visitor<'de> for StrictVisitor {
            type Value = StrictJson;
            fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                f.write_str("any valid JSON value without duplicate object keys")
            }
            fn visit_unit<E: de::Error>(self) -> Result<StrictJson, E> { Ok(StrictJson::Null) }
            fn visit_bool<E: de::Error>(self, v: bool) -> Result<StrictJson, E> { Ok(StrictJson::Bool(v)) }
            fn visit_u64<E: de::Error>(self, v: u64) -> Result<StrictJson, E> { Ok(StrictJson::U64(v)) }
            fn visit_i64<E: de::Error>(self, v: i64) -> Result<StrictJson, E> {
                if v >= 0 { Ok(StrictJson::U64(v as u64)) } else { Ok(StrictJson::I64(v)) }
            }
            fn visit_f64<E: de::Error>(self, v: f64) -> Result<StrictJson, E> { Ok(StrictJson::F64(v)) }
            fn visit_str<E: de::Error>(self, v: &str) -> Result<StrictJson, E> { Ok(StrictJson::Str(v.to_string())) }
            fn visit_string<E: de::Error>(self, v: String) -> Result<StrictJson, E> { Ok(StrictJson::Str(v)) }
            fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<StrictJson, A::Error> {
                let mut out = Vec::new();
                while let Some(v) = seq.next_element_seed(StrictJsonSeed)? {
                    out.push(v);
                }
                Ok(StrictJson::Arr(out))
            }
            fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<StrictJson, A::Error> {
                let mut entries: Vec<(String, StrictJson)> = Vec::new();
                let mut seen: HashSet<String> = HashSet::new();
                while let Some(k) = map.next_key::<String>()? {
                    if !seen.insert(k.clone()) {
                        return Err(de::Error::custom(format!("duplicate JSON key '{k}'")));
                    }
                    let v = map.next_value_seed(StrictJsonSeed)?;
                    entries.push((k, v));
                }
                Ok(StrictJson::Obj(entries))
            }
        }
        deserializer.deserialize_any(StrictVisitor)
    }
}

fn parse_strict_json(s: &str) -> Result<StrictJson, serde_json::Error> {
    let mut de = serde_json::Deserializer::from_str(s);
    let val = StrictJsonSeed.deserialize(&mut de)?;
    de.end()?;
    Ok(val)
}

#[derive(Debug, Clone, Serialize)]
pub struct LivenessSummary {
    pub total_exprs: usize,
    pub retained_non_proof_exprs: usize,
    pub theorem_proof_only_exprs: usize,
    pub shared_proof_only_exprs_ge2_thms: usize,
    pub theorem_proof_only_pct: f64,
    pub modeled_serialized_peak_exprs: usize,
    pub modeled_serialized_expr_ratio: f64,
    pub note: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct AuditReport {
    pub tool: String,
    pub tool_version: String,
    pub file: String,
    pub bytes: u64,
    pub size_mib: f64,
    pub lines: usize,
    pub elapsed_ms: u128,
    pub throughput_mib_s: f64,
    pub sha256: String,
    pub meta: Option<Value>,
    pub counts: BTreeMap<String, usize>,
    pub effective_permitted_axioms: Vec<String>,
    pub axioms_found: Vec<String>,
    pub axioms_found_components: Vec<NamePath>,
    pub unpermitted_axioms: Vec<String>,
    pub errors_count: usize,
    pub errors_sample: Vec<String>,
    pub passed: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub liveness: Option<LivenessSummary>,
}

/// Compact fixed-arity child list for every `Expr` node (max 3 expr children in Lean 4: `letE`).
#[derive(Clone, Copy)]
struct ExprChildren {
    len: u8,
    kids: [u32; 3],
}

impl ExprChildren {
    #[inline]
    fn empty() -> Self { Self { len: 0, kids: [0; 3] } }
    #[inline]
    fn one(a: u32) -> Self { Self { len: 1, kids: [a, 0, 0] } }
    #[inline]
    fn two(a: u32, b: u32) -> Self { Self { len: 2, kids: [a, b, 0] } }
    #[inline]
    fn three(a: u32, b: u32, c: u32) -> Self { Self { len: 3, kids: [a, b, c] } }
    #[inline]
    fn as_slice(&self) -> &[u32] { &self.kids[..self.len as usize] }
}

/// Parent-linked tagged Name node (O(1) storage per name, avoiding quadratic prefix duplication).
struct NameNode {
    parent: u32,
    comp: Option<NameComp>,
}

fn resolve_name_path(nodes: &[NameNode], mut id: usize) -> NamePath {
    let mut rev = Vec::new();
    let mut guard = 0usize;
    while id != 0 && guard < nodes.len() {
        if let Some(ref c) = nodes[id].comp {
            rev.push(c.clone());
        }
        id = nodes[id].parent as usize;
        guard += 1;
    }
    rev.reverse();
    rev
}

fn push_err(errors: &mut Vec<String>, count: &mut usize, msg: String) {
    *count += 1;
    if errors.len() < 20 {
        errors.push(msg);
    }
}

fn check_u64_index(v: Option<u64>, len: usize) -> Option<usize> {
    let raw = v?;
    let idx = usize::try_from(raw).ok()?;
    if idx < len { Some(idx) } else { None }
}

fn check_name_ref(
    val: Option<&StrictJson>,
    names_len: usize,
    line_no: usize,
    ctx: &str,
    errors: &mut Vec<String>,
    err_count: &mut usize,
) -> Option<usize> {
    match check_u64_index(val.and_then(StrictJson::as_u64), names_len) {
        Some(idx) => Some(idx),
        None => {
            push_err(errors, err_count, format!("line {line_no}: dangling/invalid name ref in {ctx}"));
            None
        }
    }
}

fn check_level_ref(
    val: Option<&StrictJson>,
    levels_len: usize,
    line_no: usize,
    ctx: &str,
    errors: &mut Vec<String>,
    err_count: &mut usize,
) -> Option<usize> {
    match check_u64_index(val.and_then(StrictJson::as_u64), levels_len) {
        Some(idx) => Some(idx),
        None => {
            push_err(errors, err_count, format!("line {line_no}: dangling/invalid level ref in {ctx}"));
            None
        }
    }
}

fn check_expr_ref(
    val: Option<&StrictJson>,
    exprs_len: usize,
    line_no: usize,
    ctx: &str,
    errors: &mut Vec<String>,
    err_count: &mut usize,
) -> Option<u32> {
    match check_u64_index(val.and_then(StrictJson::as_u64), exprs_len) {
        Some(idx) => match u32::try_from(idx) {
            Ok(u) => Some(u),
            Err(_) => {
                push_err(errors, err_count, format!("line {line_no}: expr index exceeds u32::MAX in {ctx}"));
                None
            }
        },
        None => {
            push_err(errors, err_count, format!("line {line_no}: dangling/forward expr ref (>= {exprs_len}) in {ctx}"));
            None
        }
    }
}

fn check_name_list(
    val: Option<&StrictJson>,
    names_len: usize,
    line_no: usize,
    ctx: &str,
    errors: &mut Vec<String>,
    err_count: &mut usize,
) {
    let Some(arr) = val.and_then(StrictJson::as_arr) else {
        push_err(errors, err_count, format!("line {line_no}: expected list in {ctx}"));
        return;
    };
    for item in arr {
        check_name_ref(Some(item), names_len, line_no, ctx, errors, err_count);
    }
}

fn read_line_capped<R: BufRead>(
    reader: &mut R,
    buf: &mut Vec<u8>,
    cap: usize,
    hasher: &mut Sha256,
) -> std::io::Result<(usize, bool)> {
    buf.clear();
    let mut total = 0usize;
    let mut exceeded = false;
    loop {
        let avail = reader.fill_buf()?;
        if avail.is_empty() {
            return Ok((total, exceeded));
        }
        if let Some(pos) = avail.iter().position(|&b| b == b'\n') {
            let take = pos + 1;
            let chunk = &avail[..take];
            hasher.update(chunk);
            if total + take <= cap {
                buf.extend_from_slice(chunk);
            } else {
                exceeded = true;
                buf.clear();
            }
            total += take;
            reader.consume(take);
            return Ok((total, exceeded));
        } else {
            let take = avail.len();
            hasher.update(avail);
            if total + take <= cap {
                buf.extend_from_slice(avail);
            } else {
                exceeded = true;
                buf.clear();
            }
            total += take;
            reader.consume(take);
        }
    }
}

fn is_valid_binder_info(v: Option<&StrictJson>) -> bool {
    matches!(
        v.and_then(StrictJson::as_str),
        Some("default" | "implicit" | "strictImplicit" | "instImplicit")
    )
}

fn is_valid_format_version_3_1(v: &str) -> bool {
    let mut parts = v.split('.');
    match (parts.next(), parts.next(), parts.next(), parts.next()) {
        (Some("3"), Some("1"), Some(patch), None) => !patch.is_empty() && patch.parse::<u32>().is_ok(),
        _ => false,
    }
}

const MAX_LIVENESS_TRAVERSAL_STEPS: usize = 500_000_000;

pub fn audit_reader<R: BufRead>(
    mut reader: R,
    label: &str,
    permitted: &HashSet<NamePath>,
    compute_liveness: bool,
) -> std::io::Result<AuditReport> {
    let t0 = Instant::now();
    let mut hasher = Sha256::new();
    let mut names: Vec<NameNode> = vec![NameNode { parent: 0, comp: None }];
    let mut levels_len: usize = 1; // level 0 is implicit zero
    let mut exprs_len: usize = 0;

    let mut expr_kids: Vec<ExprChildren> = Vec::new();
    let mut non_proof_roots: Vec<u32> = Vec::new();
    let mut thm_val_roots: Vec<u32> = Vec::new();

    let mut counts: BTreeMap<String, usize> = BTreeMap::new();
    let mut axioms_found: BTreeSet<NamePath> = BTreeSet::new();
    let mut unpermitted_axioms: BTreeSet<NamePath> = BTreeSet::new();
    let mut errors: Vec<String> = Vec::new();
    let mut errors_count: usize = 0;
    let mut meta: Option<Value> = None;

    let mut line_no: usize = 0;
    let mut seen_nonempty: usize = 0;
    let mut total_bytes: u64 = 0;
    let mut raw_buf: Vec<u8> = Vec::with_capacity(4096);

    loop {
        let (n, exceeded) = read_line_capped(&mut reader, &mut raw_buf, MAX_LINE_BYTES, &mut hasher)?;
        if n == 0 {
            break;
        }
        line_no += 1;
        total_bytes += n as u64;
        if exceeded {
            push_err(
                &mut errors,
                &mut errors_count,
                format!("line {line_no}: line exceeds {MAX_LINE_BYTES}-byte resource limit"),
            );
            continue;
        }
        let Ok(line_str) = std::str::from_utf8(&raw_buf) else {
            push_err(&mut errors, &mut errors_count, format!("line {line_no}: invalid UTF-8"));
            continue;
        };
        let trimmed = line_str.trim();
        if trimmed.is_empty() {
            continue;
        }
        seen_nonempty += 1;
        let val = match parse_strict_json(trimmed) {
            Ok(v) => v,
            Err(e) => {
                push_err(&mut errors, &mut errors_count, format!("line {line_no}: invalid JSON: {e}"));
                continue;
            }
        };
        let Some(entries) = val.as_obj() else {
            push_err(&mut errors, &mut errors_count, format!("line {line_no}: non-object JSON record"));
            continue;
        };

        // Determine record kind strictly (rejecting multi-key or unknown records)
        let has_key = |k: &str| entries.iter().any(|(ek, _)| ek == k);

        if has_key("meta") {
            if entries.len() != 1 {
                push_err(&mut errors, &mut errors_count, format!("line {line_no}: multi-key meta record"));
                continue;
            }
            if seen_nonempty != 1 || meta.is_some() {
                push_err(&mut errors, &mut errors_count, format!("line {line_no}: meta header must appear exactly once on first record"));
                continue;
            }
            let m = val.get("meta").unwrap();
            let ver = m.get("format").and_then(|f| f.get("version")).and_then(StrictJson::as_str);
            let exp_name = m.get("exporter").and_then(|e| e.get("name")).and_then(StrictJson::as_str);
            let exp_ver = m.get("exporter").and_then(|e| e.get("version")).and_then(StrictJson::as_str);
            let lean_ver = m.get("lean").and_then(|l| l.get("version")).and_then(StrictJson::as_str);
            let lean_git = m.get("lean").and_then(|l| l.get("githash")).and_then(StrictJson::as_str);
            if m.as_obj().is_none()
                || !matches!(ver, Some(v) if is_valid_format_version_3_1(v))
                || exp_name.map_or(true, str::is_empty)
                || exp_ver.map_or(true, str::is_empty)
                || lean_ver.map_or(true, str::is_empty)
                || lean_git.map_or(true, str::is_empty)
            {
                push_err(&mut errors, &mut errors_count, format!("line {line_no}: invalid or incomplete meta header (format.version={ver:?})"));
                continue;
            }
            meta = Some(m.to_serde_value());
            *counts.entry("meta".into()).or_insert(0) += 1;
            continue;
        }

        if meta.is_none() && seen_nonempty == 1 {
            push_err(&mut errors, &mut errors_count, format!("line {line_no}: first record must be 'meta'"));
        }

        if let Some(in_val) = val.get("in") {
            *counts.entry("name_table".into()).or_insert(0) += 1;
            let expected = names.len() as u64;
            if in_val.as_u64() != Some(expected) || entries.len() != 2 {
                push_err(&mut errors, &mut errors_count, format!("line {line_no}: invalid/non-contiguous name record (expected id {expected})"));
                continue;
            }
            if let Some(st) = val.get("str").filter(|v| v.as_obj().is_some()) {
                let pre = check_name_ref(st.get("pre"), names.len(), line_no, "in.str.pre", &mut errors, &mut errors_count);
                let s = st.get("str").and_then(StrictJson::as_str);
                if s.is_none() {
                    push_err(&mut errors, &mut errors_count, format!("line {line_no}: in.str.str must be string"));
                }
                if let (Some(p), Some(sv)) = (pre, s) {
                    let Ok(p32) = u32::try_from(p) else {
                        push_err(&mut errors, &mut errors_count, format!("line {line_no}: name table exceeds u32::MAX"));
                        continue;
                    };
                    names.push(NameNode { parent: p32, comp: Some(NameComp::Str(sv.to_string())) });
                }
            } else if let Some(nm) = val.get("num").filter(|v| v.as_obj().is_some()) {
                let pre = check_name_ref(nm.get("pre"), names.len(), line_no, "in.num.pre", &mut errors, &mut errors_count);
                let i = nm.get("i").and_then(StrictJson::as_u64).and_then(|x| u32::try_from(x).ok());
                if i.is_none() {
                    push_err(&mut errors, &mut errors_count, format!("line {line_no}: in.num.i must be u32"));
                }
                if let (Some(p), Some(iv)) = (pre, i) {
                    let Ok(p32) = u32::try_from(p) else {
                        push_err(&mut errors, &mut errors_count, format!("line {line_no}: name table exceeds u32::MAX"));
                        continue;
                    };
                    names.push(NameNode { parent: p32, comp: Some(NameComp::Num(iv)) });
                }
            } else {
                push_err(&mut errors, &mut errors_count, format!("line {line_no}: unknown name payload"));
            }
        } else if let Some(il_val) = val.get("il") {
            *counts.entry("level_table".into()).or_insert(0) += 1;
            let expected = levels_len as u64;
            if il_val.as_u64() != Some(expected) || entries.len() != 2 {
                push_err(&mut errors, &mut errors_count, format!("line {line_no}: invalid/non-contiguous level record (expected id {expected})"));
                continue;
            }
            let ok_l = if let Some(s) = val.get("succ") {
                check_level_ref(Some(s), levels_len, line_no, "il.succ", &mut errors, &mut errors_count).is_some()
            } else if let Some(arr) = val.get("max").and_then(StrictJson::as_arr) {
                if arr.len() != 2 {
                    push_err(&mut errors, &mut errors_count, format!("line {line_no}: il.max must have length 2"));
                    false
                } else {
                    arr.iter().all(|x| check_level_ref(Some(x), levels_len, line_no, "il.max", &mut errors, &mut errors_count).is_some())
                }
            } else if let Some(arr) = val.get("imax").and_then(StrictJson::as_arr) {
                if arr.len() != 2 {
                    push_err(&mut errors, &mut errors_count, format!("line {line_no}: il.imax must have length 2"));
                    false
                } else {
                    arr.iter().all(|x| check_level_ref(Some(x), levels_len, line_no, "il.imax", &mut errors, &mut errors_count).is_some())
                }
            } else if let Some(p) = val.get("param") {
                check_name_ref(Some(p), names.len(), line_no, "il.param", &mut errors, &mut errors_count).is_some()
            } else {
                push_err(&mut errors, &mut errors_count, format!("line {line_no}: unknown level payload"));
                false
            };
            if ok_l {
                levels_len += 1;
            }
        } else if let Some(ie_val) = val.get("ie") {
            *counts.entry("expr_table".into()).or_insert(0) += 1;
            let expected = exprs_len as u64;
            if ie_val.as_u64() != Some(expected) || entries.len() != 2 {
                push_err(&mut errors, &mut errors_count, format!("line {line_no}: invalid/non-contiguous expr record (expected id {expected})"));
                continue;
            }
            let mut kids = ExprChildren::empty();
            let ok_e = if let Some(bv) = val.get("bvar") {
                let ok = bv.as_u64().is_some();
                if !ok { push_err(&mut errors, &mut errors_count, format!("line {line_no}: invalid ie.bvar")); }
                ok
            } else if let Some(s) = val.get("sort") {
                check_level_ref(Some(s), levels_len, line_no, "ie.sort", &mut errors, &mut errors_count).is_some()
            } else if let Some(c) = val.get("const").filter(|v| v.as_obj().is_some()) {
                let ok_n = check_name_ref(c.get("name"), names.len(), line_no, "ie.const.name", &mut errors, &mut errors_count).is_some();
                let ok_u = match c.get("us").and_then(StrictJson::as_arr) {
                    Some(us) => us.iter().all(|l| check_level_ref(Some(l), levels_len, line_no, "ie.const.us", &mut errors, &mut errors_count).is_some()),
                    None => {
                        push_err(&mut errors, &mut errors_count, format!("line {line_no}: ie.const.us must be array"));
                        false
                    }
                };
                ok_n && ok_u
            } else if let Some(a) = val.get("app").filter(|v| v.as_obj().is_some()) {
                let f = check_expr_ref(a.get("fn"), exprs_len, line_no, "ie.app.fn", &mut errors, &mut errors_count);
                let arg = check_expr_ref(a.get("arg"), exprs_len, line_no, "ie.app.arg", &mut errors, &mut errors_count);
                if let (Some(f), Some(arg)) = (f, arg) { kids = ExprChildren::two(f, arg); true } else { false }
            } else if let Some(l) = val.get("lam").filter(|v| v.as_obj().is_some()) {
                let ok_n = check_name_ref(l.get("name"), names.len(), line_no, "ie.lam.name", &mut errors, &mut errors_count).is_some();
                let ok_bi = is_valid_binder_info(l.get("binderInfo"));
                if !ok_bi { push_err(&mut errors, &mut errors_count, format!("line {line_no}: invalid or missing ie.lam.binderInfo")); }
                let t = check_expr_ref(l.get("type"), exprs_len, line_no, "ie.lam.type", &mut errors, &mut errors_count);
                let b = check_expr_ref(l.get("body"), exprs_len, line_no, "ie.lam.body", &mut errors, &mut errors_count);
                if let (true, true, Some(t), Some(b)) = (ok_n, ok_bi, t, b) { kids = ExprChildren::two(t, b); true } else { false }
            } else if let Some(f) = val.get("forallE").filter(|v| v.as_obj().is_some()) {
                let ok_n = check_name_ref(f.get("name"), names.len(), line_no, "ie.forallE.name", &mut errors, &mut errors_count).is_some();
                let ok_bi = is_valid_binder_info(f.get("binderInfo"));
                if !ok_bi { push_err(&mut errors, &mut errors_count, format!("line {line_no}: invalid or missing ie.forallE.binderInfo")); }
                let t = check_expr_ref(f.get("type"), exprs_len, line_no, "ie.forallE.type", &mut errors, &mut errors_count);
                let b = check_expr_ref(f.get("body"), exprs_len, line_no, "ie.forallE.body", &mut errors, &mut errors_count);
                if let (true, true, Some(t), Some(b)) = (ok_n, ok_bi, t, b) { kids = ExprChildren::two(t, b); true } else { false }
            } else if let Some(le) = val.get("letE").filter(|v| v.as_obj().is_some()) {
                let ok_n = check_name_ref(le.get("name"), names.len(), line_no, "ie.letE.name", &mut errors, &mut errors_count).is_some();
                let t = check_expr_ref(le.get("type"), exprs_len, line_no, "ie.letE.type", &mut errors, &mut errors_count);
                let v = check_expr_ref(le.get("value"), exprs_len, line_no, "ie.letE.value", &mut errors, &mut errors_count);
                let b = check_expr_ref(le.get("body"), exprs_len, line_no, "ie.letE.body", &mut errors, &mut errors_count);
                if let (true, Some(t), Some(v), Some(b)) = (ok_n, t, v, b) { kids = ExprChildren::three(t, v, b); true } else { false }
            } else if let Some(p) = val.get("proj").filter(|v| v.as_obj().is_some()) {
                let ok_n = check_name_ref(p.get("typeName"), names.len(), line_no, "ie.proj.typeName", &mut errors, &mut errors_count).is_some();
                let ok_i = p.get("idx").and_then(StrictJson::as_u64).is_some();
                if !ok_i { push_err(&mut errors, &mut errors_count, format!("line {line_no}: invalid ie.proj.idx")); }
                let st = check_expr_ref(p.get("struct"), exprs_len, line_no, "ie.proj.struct", &mut errors, &mut errors_count);
                if let (true, true, Some(st)) = (ok_n, ok_i, st) { kids = ExprChildren::one(st); true } else { false }
            } else if let Some(md) = val.get("mdata").filter(|v| v.as_obj().is_some()) {
                if let Some(e) = check_expr_ref(md.get("expr"), exprs_len, line_no, "ie.mdata.expr", &mut errors, &mut errors_count) {
                    kids = ExprChildren::one(e); true
                } else { false }
            } else if let Some(nv) = val.get("natVal") {
                let ok = nv.as_str().map(|s| !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit())).unwrap_or(false);
                if !ok { push_err(&mut errors, &mut errors_count, format!("line {line_no}: invalid ie.natVal")); }
                ok
            } else if let Some(sv) = val.get("strVal") {
                let ok = sv.as_str().is_some();
                if !ok { push_err(&mut errors, &mut errors_count, format!("line {line_no}: invalid ie.strVal")); }
                ok
            } else {
                push_err(&mut errors, &mut errors_count, format!("line {line_no}: unknown expr payload"));
                false
            };
            if ok_e {
                if compute_liveness {
                    expr_kids.push(kids);
                }
                exprs_len += 1;
            }
        } else if entries.len() == 1 && has_key("axiom") {
            let Some(ax) = val.get("axiom").filter(|v| v.as_obj().is_some()) else {
                push_err(&mut errors, &mut errors_count, format!("line {line_no}: axiom must be object"));
                continue;
            };
            *counts.entry("axiom".into()).or_insert(0) += 1;
            let nid = check_name_ref(ax.get("name"), names.len(), line_no, "axiom.name", &mut errors, &mut errors_count);
            check_name_list(ax.get("levelParams"), names.len(), line_no, "axiom.levelParams", &mut errors, &mut errors_count);
            if ax.get("isUnsafe").and_then(StrictJson::as_bool).is_none() {
                push_err(&mut errors, &mut errors_count, format!("line {line_no}: axiom missing boolean isUnsafe"));
            }
            if let Some(ty) = check_expr_ref(ax.get("type"), exprs_len, line_no, "axiom.type", &mut errors, &mut errors_count) {
                if compute_liveness { non_proof_roots.push(ty); }
            }
            if let Some(nid) = nid {
                let path = resolve_name_path(&names, nid);
                let disp = format_name_path(&path);
                if !axioms_found.insert(path.clone()) {
                    push_err(&mut errors, &mut errors_count, format!("line {line_no}: duplicate axiom '{disp}'"));
                }
                if !permitted.contains(&path) {
                    unpermitted_axioms.insert(path.clone());
                    push_err(&mut errors, &mut errors_count, format!("line {line_no}: UNPERMITTED AXIOM '{disp}' ({path:?})"));
                }
            }
        } else if entries.len() == 1 && has_key("thm") {
            let Some(thm) = val.get("thm").filter(|v| v.as_obj().is_some()) else {
                push_err(&mut errors, &mut errors_count, format!("line {line_no}: thm must be object"));
                continue;
            };
            *counts.entry("theorem".into()).or_insert(0) += 1;
            check_name_ref(thm.get("name"), names.len(), line_no, "thm.name", &mut errors, &mut errors_count);
            check_name_list(thm.get("levelParams"), names.len(), line_no, "thm.levelParams", &mut errors, &mut errors_count);
            check_name_list(thm.get("all"), names.len(), line_no, "thm.all", &mut errors, &mut errors_count);
            if let Some(ty) = check_expr_ref(thm.get("type"), exprs_len, line_no, "thm.type", &mut errors, &mut errors_count) {
                if compute_liveness { non_proof_roots.push(ty); }
            }
            if let Some(val_id) = check_expr_ref(thm.get("value"), exprs_len, line_no, "thm.value", &mut errors, &mut errors_count) {
                if compute_liveness { thm_val_roots.push(val_id); }
            }
        } else if entries.len() == 1 && has_key("def") {
            let Some(def) = val.get("def").filter(|v| v.as_obj().is_some()) else {
                push_err(&mut errors, &mut errors_count, format!("line {line_no}: def must be object"));
                continue;
            };
            *counts.entry("def".into()).or_insert(0) += 1;
            check_name_ref(def.get("name"), names.len(), line_no, "def.name", &mut errors, &mut errors_count);
            check_name_list(def.get("levelParams"), names.len(), line_no, "def.levelParams", &mut errors, &mut errors_count);
            check_name_list(def.get("all"), names.len(), line_no, "def.all", &mut errors, &mut errors_count);
            if let Some(ty) = check_expr_ref(def.get("type"), exprs_len, line_no, "def.type", &mut errors, &mut errors_count) {
                if compute_liveness { non_proof_roots.push(ty); }
            }
            if let Some(v) = check_expr_ref(def.get("value"), exprs_len, line_no, "def.value", &mut errors, &mut errors_count) {
                if compute_liveness { non_proof_roots.push(v); }
            }
        } else if entries.len() == 1 && has_key("opaque") {
            let Some(op) = val.get("opaque").filter(|v| v.as_obj().is_some()) else {
                push_err(&mut errors, &mut errors_count, format!("line {line_no}: opaque must be object"));
                continue;
            };
            *counts.entry("opaque".into()).or_insert(0) += 1;
            check_name_ref(op.get("name"), names.len(), line_no, "opaque.name", &mut errors, &mut errors_count);
            check_name_list(op.get("levelParams"), names.len(), line_no, "opaque.levelParams", &mut errors, &mut errors_count);
            check_name_list(op.get("all"), names.len(), line_no, "opaque.all", &mut errors, &mut errors_count);
            if op.get("isUnsafe").and_then(StrictJson::as_bool).is_none() {
                push_err(&mut errors, &mut errors_count, format!("line {line_no}: opaque missing boolean isUnsafe"));
            }
            if let Some(ty) = check_expr_ref(op.get("type"), exprs_len, line_no, "opaque.type", &mut errors, &mut errors_count) {
                if compute_liveness { non_proof_roots.push(ty); }
            }
            if let Some(v) = check_expr_ref(op.get("value"), exprs_len, line_no, "opaque.value", &mut errors, &mut errors_count) {
                if compute_liveness { non_proof_roots.push(v); }
            }
        } else if entries.len() == 1 && has_key("inductive") {
            let Some(ind) = val.get("inductive").filter(|v| v.as_obj().is_some()) else {
                push_err(&mut errors, &mut errors_count, format!("line {line_no}: inductive must be object"));
                continue;
            };
            *counts.entry("inductive".into()).or_insert(0) += 1;
            for sec in ["types", "ctors", "recs"] {
                let Some(arr) = ind.get(sec).and_then(StrictJson::as_arr) else {
                    push_err(&mut errors, &mut errors_count, format!("line {line_no}: inductive.{sec} must be array"));
                    continue;
                };
                for item in arr {
                    if item.as_obj().is_none() {
                        push_err(&mut errors, &mut errors_count, format!("line {line_no}: inductive.{sec} element must be object"));
                        continue;
                    }
                    check_name_ref(item.get("name"), names.len(), line_no, &format!("inductive.{sec}.name"), &mut errors, &mut errors_count);
                    check_name_list(item.get("levelParams"), names.len(), line_no, &format!("inductive.{sec}.levelParams"), &mut errors, &mut errors_count);
                    if let Some(ty) = check_expr_ref(item.get("type"), exprs_len, line_no, &format!("inductive.{sec}.type"), &mut errors, &mut errors_count) {
                        if compute_liveness { non_proof_roots.push(ty); }
                    }
                    if sec == "types" {
                        check_name_list(item.get("all"), names.len(), line_no, "inductive.types.all", &mut errors, &mut errors_count);
                        check_name_list(item.get("ctors"), names.len(), line_no, "inductive.types.ctors", &mut errors, &mut errors_count);
                    } else if sec == "ctors" {
                        check_name_ref(item.get("induct"), names.len(), line_no, "inductive.ctors.induct", &mut errors, &mut errors_count);
                    } else if sec == "recs" {
                        check_name_list(item.get("all"), names.len(), line_no, "inductive.recs.all", &mut errors, &mut errors_count);
                        let Some(rules) = item.get("rules").and_then(StrictJson::as_arr) else {
                            push_err(&mut errors, &mut errors_count, format!("line {line_no}: inductive.recs.rules must be array"));
                            continue;
                        };
                        for r in rules {
                            check_name_ref(r.get("ctor"), names.len(), line_no, "inductive.recs.rules.ctor", &mut errors, &mut errors_count);
                            if let Some(rhs) = check_expr_ref(r.get("rhs"), exprs_len, line_no, "inductive.recs.rules.rhs", &mut errors, &mut errors_count) {
                                if compute_liveness { non_proof_roots.push(rhs); }
                            }
                        }
                    }
                }
            }
        } else if entries.len() == 1 && has_key("quot") {
            let Some(q) = val.get("quot").filter(|v| v.as_obj().is_some()) else {
                push_err(&mut errors, &mut errors_count, format!("line {line_no}: quot must be object"));
                continue;
            };
            *counts.entry("quotient".into()).or_insert(0) += 1;
            check_name_ref(q.get("name"), names.len(), line_no, "quot.name", &mut errors, &mut errors_count);
            check_name_list(q.get("levelParams"), names.len(), line_no, "quot.levelParams", &mut errors, &mut errors_count);
            if let Some(ty) = check_expr_ref(q.get("type"), exprs_len, line_no, "quot.type", &mut errors, &mut errors_count) {
                if compute_liveness { non_proof_roots.push(ty); }
            }
        } else {
            push_err(&mut errors, &mut errors_count, format!("line {line_no}: unrecognized or multi-key record"));
        }
    }

    let mut passed = errors_count == 0 && unpermitted_axioms.is_empty() && meta.is_some();
    let liveness = if compute_liveness && passed {
        match analyze_liveness(&expr_kids, &non_proof_roots, &thm_val_roots) {
            Ok(summary) => Some(summary),
            Err(msg) => {
                push_err(&mut errors, &mut errors_count, msg);
                passed = false;
                None
            }
        }
    } else {
        None
    };

    let elapsed = t0.elapsed();
    let elapsed_ms = elapsed.as_millis();
    let secs = elapsed.as_secs_f64().max(1e-6);
    let size_mib = ((total_bytes as f64) / 1_048_576.0 * 100.0).round() / 100.0;
    let throughput_mib_s = (((total_bytes as f64) / 1_048_576.0) / secs * 100.0).round() / 100.0;

    let mut eff_perm: Vec<String> = permitted.iter().map(|p| format_name_path(p)).collect();
    eff_perm.sort();

    Ok(AuditReport {
        tool: "lean-export-stream".into(),
        tool_version: TOOL_VERSION.into(),
        file: label.to_string(),
        bytes: total_bytes,
        size_mib,
        lines: line_no,
        elapsed_ms,
        throughput_mib_s,
        sha256: format!("{:x}", hasher.finalize()),
        meta,
        counts,
        effective_permitted_axioms: eff_perm,
        axioms_found: axioms_found.iter().map(|p| format_name_path(p)).collect(),
        axioms_found_components: axioms_found.into_iter().collect(),
        unpermitted_axioms: unpermitted_axioms.iter().map(|p| format_name_path(p)).collect(),
        errors_count,
        errors_sample: errors,
        passed,
        liveness,
    })
}

fn analyze_liveness(
    expr_kids: &[ExprChildren],
    non_proof_roots: &[u32],
    thm_val_roots: &[u32],
) -> Result<LivenessSummary, String> {
    let n = expr_kids.len();
    let mut non_proof = vec![false; n];
    let mut stack: Vec<u32> = Vec::with_capacity(4096);
    let mut steps: usize = 0;
    for &r in non_proof_roots {
        let idx = r as usize;
        if idx < n && !non_proof[idx] {
            non_proof[idx] = true;
            stack.push(r);
        }
    }
    while let Some(u) = stack.pop() {
        steps += 1;
        if steps > MAX_LIVENESS_TRAVERSAL_STEPS {
            return Err(format!("liveness traversal exceeded resource budget ({MAX_LIVENESS_TRAVERSAL_STEPS} visits)"));
        }
        for &c in expr_kids[u as usize].as_slice() {
            let ci = c as usize;
            if ci < n && !non_proof[ci] {
                non_proof[ci] = true;
                stack.push(c);
            }
        }
    }

    // Count how many distinct theorem closures reach each proof-only expression (u8 saturating at 2)
    let mut thm_reach_cnt = vec![0u8; n];
    let mut seen_stamp = vec![0u64; n];
    let mut max_single_thm_proof_only: usize = 0;

    for (t_idx, &root) in thm_val_roots.iter().enumerate() {
        let stamp = (t_idx as u64) + 1;
        let ri = root as usize;
        if ri >= n || non_proof[ri] {
            continue;
        }
        let mut local_count = 0usize;
        seen_stamp[ri] = stamp;
        thm_reach_cnt[ri] = thm_reach_cnt[ri].saturating_add(1);
        stack.push(root);
        while let Some(u) = stack.pop() {
            steps += 1;
            if steps > MAX_LIVENESS_TRAVERSAL_STEPS {
                return Err(format!("liveness traversal exceeded resource budget ({MAX_LIVENESS_TRAVERSAL_STEPS} visits)"));
            }
            local_count += 1;
            for &c in expr_kids[u as usize].as_slice() {
                let ci = c as usize;
                if ci < n && !non_proof[ci] && seen_stamp[ci] != stamp {
                    seen_stamp[ci] = stamp;
                    thm_reach_cnt[ci] = thm_reach_cnt[ci].saturating_add(1);
                    stack.push(c);
                }
            }
        }
        if local_count > max_single_thm_proof_only {
            max_single_thm_proof_only = local_count;
        }
    }

    let retained_non_proof_exprs = non_proof.iter().filter(|&&b| b).count();
    let theorem_proof_only_exprs = thm_reach_cnt.iter().filter(|&&c| c >= 1).count();
    let shared_proof_only_exprs_ge2_thms = thm_reach_cnt.iter().filter(|&&c| c >= 2).count();
    let pct = if n > 0 {
        ((theorem_proof_only_exprs as f64) * 10000.0 / (n as f64)).round() / 100.0
    } else {
        0.0
    };
    let modeled_peak = retained_non_proof_exprs + max_single_thm_proof_only;
    let modeled_ratio = if modeled_peak > 0 {
        ((n as f64) * 100.0 / (modeled_peak as f64)).round() / 100.0
    } else {
        1.0
    };

    Ok(LivenessSummary {
        total_exprs: n,
        retained_non_proof_exprs,
        theorem_proof_only_exprs,
        shared_proof_only_exprs_ge2_thms,
        theorem_proof_only_pct: pct,
        modeled_serialized_peak_exprs: modeled_peak,
        modeled_serialized_expr_ratio: modeled_ratio,
        note: "Serialized structural expression-count model: retained non-proof expressions plus largest single-theorem proof-only closure (ignoring execution order, byte sizes, and OS paging; shared_proof_only_exprs_ge2_thms counts nodes shared across >=2 theorem closures).".into(),
    })
}

pub fn audit_file(path: &Path, label: &str, permitted: &HashSet<NamePath>, compute_liveness: bool) -> std::io::Result<AuditReport> {
    let f = File::open(path)?;
    let reader = BufReader::with_capacity(1 << 20, f);
    audit_reader(reader, label, permitted, compute_liveness)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Cursor;

    const META: &str = "{\"meta\":{\"format\":{\"version\":\"3.1.0\"},\"exporter\":{\"name\":\"lean4export\",\"version\":\"3.1.0\"},\"lean\":{\"version\":\"4.33.1\",\"githash\":\"819816b2e0a3bf405af45ae5c7af2491d8f5bee6\"}}}\n";

    #[test]
    fn valid_exporter_stream_and_liveness_separates_proof_only_exprs() {
        let data = format!(
            "{META}\
            {{\"in\":1,\"str\":{{\"pre\":0,\"str\":\"propext\"}}}}\n\
            {{\"in\":2,\"str\":{{\"pre\":0,\"str\":\"MyThm\"}}}}\n\
            {{\"ie\":0,\"sort\":0}}\n\
            {{\"ie\":1,\"app\":{{\"fn\":0,\"arg\":0}}}}\n\
            {{\"ie\":2,\"app\":{{\"fn\":1,\"arg\":0}}}}\n\
            {{\"ie\":3,\"app\":{{\"fn\":2,\"arg\":1}}}}\n\
            {{\"axiom\":{{\"name\":1,\"levelParams\":[],\"type\":0,\"isUnsafe\":false}}}}\n\
            {{\"thm\":{{\"name\":2,\"levelParams\":[],\"type\":0,\"value\":3,\"all\":[2]}}}}\n"
        );
        let r = audit_reader(Cursor::new(data.as_bytes()), "mem", &default_permitted_axiom_paths(), true).unwrap();
        assert!(r.passed, "expected pass, got errors: {:?}", r.errors_sample);
        assert_eq!(r.axioms_found, vec!["propext".to_string()]);
        assert_eq!(r.axioms_found_components, vec![vec![NameComp::Str("propext".into())]]);
        let liv = r.liveness.unwrap();
        assert_eq!(liv.total_exprs, 4);
        assert_eq!(liv.retained_non_proof_exprs, 1);
        assert_eq!(liv.theorem_proof_only_exprs, 3);
        assert_eq!(liv.shared_proof_only_exprs_ge2_thms, 0);
        assert_eq!(liv.theorem_proof_only_pct, 75.0);
    }

    #[test]
    fn rejects_all_16_tampered_streams_with_exact_reasons() {
        let cases: &[(&str, String, &str)] = &[
            ("sorryAx", format!("{META}{{\"ie\":0,\"sort\":0}}\n{{\"in\":1,\"str\":{{\"pre\":0,\"str\":\"sorryAx\"}}}}\n{{\"axiom\":{{\"name\":1,\"levelParams\":[],\"type\":0,\"isUnsafe\":false}}}}\n"), "UNPERMITTED AXIOM 'sorryAx'"),
            ("custom_axiom", format!("{META}{{\"ie\":0,\"sort\":0}}\n{{\"in\":1,\"str\":{{\"pre\":0,\"str\":\"FakeRH\"}}}}\n{{\"axiom\":{{\"name\":1,\"levelParams\":[],\"type\":0,\"isUnsafe\":false}}}}\n"), "UNPERMITTED AXIOM 'FakeRH'"),
            ("ofReduceBool", format!("{META}{{\"ie\":0,\"sort\":0}}\n{{\"in\":1,\"str\":{{\"pre\":0,\"str\":\"Lean\"}}}}\n{{\"in\":2,\"str\":{{\"pre\":1,\"str\":\"ofReduceBool\"}}}}\n{{\"axiom\":{{\"name\":2,\"levelParams\":[],\"type\":0,\"isUnsafe\":false}}}}\n"), "UNPERMITTED AXIOM 'Lean.ofReduceBool'"),
            ("trustCompiler", format!("{META}{{\"ie\":0,\"sort\":0}}\n{{\"in\":1,\"str\":{{\"pre\":0,\"str\":\"Lean\"}}}}\n{{\"in\":2,\"str\":{{\"pre\":1,\"str\":\"trustCompiler\"}}}}\n{{\"axiom\":{{\"name\":2,\"levelParams\":[],\"type\":0,\"isUnsafe\":false}}}}\n"), "UNPERMITTED AXIOM 'Lean.trustCompiler'"),
            ("dotted_name_collision", format!("{META}{{\"ie\":0,\"sort\":0}}\n{{\"in\":1,\"str\":{{\"pre\":0,\"str\":\"Quot.sound\"}}}}\n{{\"axiom\":{{\"name\":1,\"levelParams\":[],\"type\":0,\"isUnsafe\":false}}}}\n"), "UNPERMITTED AXIOM 'Quot.sound'"),
            ("dangling_expr", format!("{META}{{\"ie\":0,\"sort\":0}}\n{{\"in\":1,\"str\":{{\"pre\":0,\"str\":\"T\"}}}}\n{{\"thm\":{{\"name\":1,\"levelParams\":[],\"type\":99999,\"value\":0,\"all\":[1]}}}}\n"), "dangling/forward expr ref"),
            ("dangling_inductive", format!("{META}{{\"ie\":0,\"sort\":0}}\n{{\"in\":1,\"str\":{{\"pre\":0,\"str\":\"I\"}}}}\n{{\"inductive\":{{\"types\":[{{\"name\":1,\"levelParams\":[],\"type\":9999,\"all\":[1],\"ctors\":[]}}],\"ctors\":[],\"recs\":[]}}}}\n"), "dangling/forward expr ref"),
            ("dangling_quot_name", format!("{META}{{\"ie\":0,\"sort\":0}}\n{{\"quot\":{{\"name\":999,\"levelParams\":[],\"type\":0}}}}\n"), "dangling/invalid name ref"),
            ("dangling_opaque_all", format!("{META}{{\"ie\":0,\"sort\":0}}\n{{\"in\":1,\"str\":{{\"pre\":0,\"str\":\"O\"}}}}\n{{\"opaque\":{{\"name\":1,\"levelParams\":[],\"type\":0,\"value\":0,\"isUnsafe\":false,\"all\":[999]}}}}\n"), "dangling/invalid name ref"),
            ("bad_lam_binderInfo", format!("{META}{{\"ie\":0,\"sort\":0}}\n{{\"in\":1,\"str\":{{\"pre\":0,\"str\":\"x\"}}}}\n{{\"ie\":1,\"lam\":{{\"name\":1,\"type\":0,\"body\":0,\"binderInfo\":\"bogus\"}}}}\n"), "invalid or missing ie.lam.binderInfo"),
            ("bad_meta_version", "{\"meta\":{\"format\":{\"version\":\"3.1.bogus\"},\"exporter\":{\"name\":\"lean4export\",\"version\":\"3.1.0\"},\"lean\":{\"version\":\"4.33.1\",\"githash\":\"abc\"}}}\n".to_string(), "invalid or incomplete meta header"),
            ("duplicate_axiom", format!("{META}{{\"ie\":0,\"sort\":0}}\n{{\"in\":1,\"str\":{{\"pre\":0,\"str\":\"propext\"}}}}\n{{\"axiom\":{{\"name\":1,\"levelParams\":[],\"type\":0,\"isUnsafe\":false}}}}\n{{\"axiom\":{{\"name\":1,\"levelParams\":[],\"type\":0,\"isUnsafe\":false}}}}\n"), "duplicate axiom 'propext'"),
            ("non_contiguous_expr", format!("{META}{{\"ie\":5,\"sort\":0}}\n"), "non-contiguous expr record"),
            ("missing_meta", "{\"ie\":0,\"sort\":0}\n".to_string(), "first record must be 'meta'"),
            ("unknown_record", format!("{META}{{\"bogus\":123}}\n"), "unrecognized or multi-key record"),
            ("duplicate_json_key", format!("{META}{{\"in\":1,\"str\":{{\"pre\":0,\"str\":\"a\"}},\"str\":{{\"pre\":0,\"str\":\"b\"}}}}\n"), "duplicate JSON key"),
        ];
        for (name, payload, expected_substr) in cases {
            for liv in [false, true] {
                let r = audit_reader(Cursor::new(payload.as_bytes()), name, &default_permitted_axiom_paths(), liv).unwrap();
                assert!(!r.passed, "tampered case '{name}' (liveness={liv}) unexpectedly passed!");
                assert!(
                    r.errors_sample.iter().any(|e| e.contains(expected_substr)),
                    "case '{name}' (liveness={liv}): expected '{expected_substr}' in {:?}",
                    r.errors_sample
                );
            }
        }
    }
}
