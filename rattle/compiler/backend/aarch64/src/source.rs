// SPDX-License-Identifier: Apache-2.0
//! Build a typed Rattle reference query. Treat every path and source byte
//! as data. Only the Rattle reference compiler decides what a module means.
use super::Res;
use std::{
    fmt::Write,
    fs,
    path::{Path, PathBuf},
};

fn text(input: &[u8]) -> String {
    if input.is_empty() {
        return "[]".into();
    }
    // Like reference/stage0, use quoted ASCII runs and lists for other bytes.
    // Non-ASCII is encoded byte by byte, never as Unicode scalar values.
    let ascii = |b: u8| (32..=126).contains(&b) || b == b'\n';
    let mut parts = Vec::new();
    let mut rest = input;
    while let Some(&first) = rest.first() {
        let literal = ascii(first);
        let limit = if literal { 2048 } else { 128 };
        let len = rest
            .iter()
            .take(limit)
            .take_while(|&&c| ascii(c) == literal)
            .count();
        let (part, tail) = rest.split_at(len);
        let mut value = String::new();
        if literal {
            value.push_str("ascii \"");
            for &b in part {
                match b {
                    b'\\' => value.push_str("\\\\"),
                    b'"' => value.push_str("\\\""),
                    b'\n' => value.push_str("\\n"),
                    _ => value.push(b as char),
                }
            }
            value.push('"');
        } else {
            value.push_str("[ ");
            for (i, b) in part.iter().enumerate() {
                if i != 0 {
                    value.push_str(", ");
                }
                write!(&mut value, "{b}").unwrap();
            }
            value.push_str(" ]");
        }
        parts.push(value);
        rest = tail;
    }
    format!("(joined [ {} ])", parts.join(", "))
}
fn names(parts: &[String]) -> String {
    if parts.is_empty() {
        return "[]".into();
    }
    format!(
        "[ {} ]",
        parts
            .iter()
            .map(|s| text(s.as_bytes()))
            .collect::<Vec<_>>()
            .join(", ")
    )
}
fn source(name: &str, dependencies: &[String], files: &[String]) -> String {
    format!(
        "source_crate {} {} [ {} ]",
        text(name.as_bytes()),
        names(dependencies),
        files.join(", ")
    )
}

fn collect(dir: &Path, depth: usize, files: &mut Vec<PathBuf>) -> Res<()> {
    if depth > 64 {
        return Err("module directory nesting exceeds 64".into());
    }
    for entry in fs::read_dir(dir).map_err(|e| format!("{}: {e}", dir.display()))? {
        let entry = entry.map_err(|e| e.to_string())?;
        let path = entry.path();
        let ty = entry.file_type().map_err(|e| e.to_string())?;
        if ty.is_dir() {
            if !entry.file_name().as_encoded_bytes().starts_with(b".") {
                collect(&path, depth + 1, files)?;
            }
        } else if path.extension().is_some_and(|x| x == "rt") && path.is_file() {
            files.push(path);
        }
    }
    Ok(())
}

fn encode_files(root: &Path, modules: bool, dest: Option<&Path>) -> Res<Vec<String>> {
    let root = std::path::absolute(root).map_err(|e| e.to_string())?;
    let parent = root.parent().ok_or("missing input directory")?;
    let mut paths = Vec::new();
    if modules {
        collect(parent, 0, &mut paths)?;
        paths.retain(|p| p != &root);
        paths.sort();
    }
    paths.insert(0, root.clone());
    let mut files = Vec::new();
    for path in paths {
        if dest.is_some() && path.canonicalize().ok().as_deref() == dest {
            return Err("input and output must be different files".into());
        }
        let mut module = Vec::new();
        if path != root {
            let stem = path.strip_prefix(parent).unwrap().with_extension("");
            for part in stem.iter() {
                module.push(
                    part.to_str()
                        .ok_or("module names must be UTF-8")?
                        .to_string(),
                );
            }
        }
        let bytes = fs::read(&path).map_err(|e| format!("{}: {e}", path.display()))?;
        files.push(format!("({}, {})", names(&module), text(&bytes)));
    }
    Ok(files)
}

pub fn query(
    input: &Path,
    modules: bool,
    crates: &[String],
    dest: Option<&Path>,
    indexed: bool,
    stage0: bool,
    externs: &[String],
) -> Res<String> {
    let canonical = dest.and_then(|p| p.canonicalize().ok());
    let dest = canonical.as_deref();
    let mut units = Vec::new();
    let mut visible = Vec::<String>::new();
    if !indexed && !externs.is_empty() {
        return Err("--extern requires --core-index".into());
    }
    for name in externs {
        if name.is_empty() || name == "app" || name == "core" || visible.contains(name) {
            return Err(format!("invalid or duplicate indexed crate {name}"));
        }
        visible.push(name.clone());
    }
    let custom = crates.first().is_some_and(|spec| spec.starts_with("core="));
    if indexed && custom {
        return Err("--core-index and --crate core=... cannot be combined".into());
    }
    if !indexed && !custom {
        let builtin = text(include_bytes!("../runtime/core.rt"));
        units.push(source("core", &[], &[format!("([], {builtin})")]));
    }
    for spec in crates {
        let (name, files) = spec
            .split_once('=')
            .ok_or("expected --crate NAME=ROOT.rt[,DEP...]")?;
        if name.is_empty()
            || name == "app"
            || (name == "core" && !units.is_empty())
            || visible.iter().any(|s| s == name)
        {
            return Err(format!("invalid or duplicate crate {name}"));
        }
        let mut parts = files.split(',');
        let path = Path::new(parts.next().unwrap());
        let dependencies = parts
            .filter(|s| *s != "core")
            .map(String::from)
            .collect::<Vec<_>>();
        for dep in &dependencies {
            if !visible.contains(dep) {
                return Err(format!(
                    "crate {name} needs {dep} earlier on the command line"
                ));
            }
        }
        units.push(source(
            name,
            &dependencies,
            &encode_files(path, true, dest)?,
        ));
        if name != "core" {
            visible.push(name.to_string());
        }
    }
    units.push(source(
        "app",
        &visible,
        &encode_files(input, modules, dest)?,
    ));
    let (prelude, entry, prefix) = if indexed {
        (
            "from Build.Every use value as resolved\n",
            if stage0 {
                "emit_stage0"
            } else {
                "emit_indexed"
            },
            "resolved ",
        )
    } else {
        ("", "emit_all", "")
    };
    Ok(format!(
        "{prelude}from RattleA64 use Output, {entry}, source_crate, ascii, joined\nfrom std.List use [], ◌∷◌\npub run : Output\nrun = {entry} {prefix}[ {} ]\n",
        units.join(",\n    ")
    ))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn escaped_and_non_ascii_source() {
        assert_eq!(
            text(b"\"\\\n\xff"),
            r#"(joined [ ascii "\"\\\n", [ 255 ] ])"#
        );
        assert_eq!(text("港".as_bytes()), "(joined [ [ 230, 184, 175 ] ])");
    }
}
