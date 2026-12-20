// SPDX-License-Identifier: Apache-2.0
//! Freestanding driver. AnTT executes the Rattle reference front end. The host
//! neither parses Rattle nor runs a C compiler, an assembler or a linker.
mod source;
use std::{
    env, fs,
    io::{self, Write},
    os::unix::fs::{DirBuilderExt, OpenOptionsExt},
    path::{Path, PathBuf},
    process::{Command, ExitCode},
};

const USAGE: &str =
    "rattle-aarch64 --unproved [--modules] [--core-index DIR] [--crate NAME=ROOT.rt[,DEP...]] INPUT.rt -o OUTPUT
rattle-aarch64 --unproved --emit-wire INPUT.rt

Experimental Linux AArch64 target for trusted programs. No ARM proof.
ANTT selects the AnTT executable. RATTLE_A64_ROOT selects the backend directory.";

type Res<T> = Result<T, String>;

struct Scratch(PathBuf);
impl Scratch {
    fn create(parent: &Path) -> Res<Self> {
        for n in 0..128 {
            let path = parent.join(format!(".rattle-a64-{}-{n}", std::process::id()));
            match fs::DirBuilder::new().mode(0o700).create(&path) {
                Ok(()) => return Ok(Self(path)),
                Err(e) if e.kind() == io::ErrorKind::AlreadyExists => continue,
                Err(e) => return Err(format!("create {}: {e}", path.display())),
            }
        }
        Err("cannot create a temporary directory".into())
    }
}
impl Drop for Scratch {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

fn json_path(path: &Path) -> Res<String> {
    let path = path.canonicalize().map_err(|e| {
        format!(
            "{}: {e} (set RATTLE_A64_ROOT to the backend directory)",
            path.display()
        )
    })?;
    let path = path.to_str().ok_or("project path must be UTF-8")?;
    if path.chars().any(char::is_control) {
        return Err("control character in project path".into());
    }
    Ok(path.replace('\\', "\\\\").replace('"', "\\\""))
}

fn parse_wire(s: &str) -> Res<Vec<u64>> {
    let value = s.trim();
    if let Some(err) = value.strip_prefix("RattleA64.failed ") {
        return Err(format!("Rattle reference front end: {err}"));
    }
    let raw = value
        .strip_prefix("RattleA64.encoded (")
        .and_then(|s| s.strip_suffix("[])"))
        .ok_or_else(|| {
            format!(
                "unexpected AnTT output: {}",
                value.chars().take(420).collect::<String>()
            )
        })?;
    raw.strip_suffix("∷ ")
        .ok_or("malformed AnTT list")?
        .split('∷')
        .map(|s| {
            s.trim().parse().map_err(|_| {
                format!(
                    "invalid or oversized MIR word: {}",
                    s.trim().chars().take(80).collect::<String>()
                )
            })
        })
        .collect()
}

fn frontend(query: String, index: Option<&Path>) -> Res<Vec<u64>> {
    let root = env::var_os("RATTLE_A64_ROOT")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from(env!("CARGO_MANIFEST_DIR")));
    let front = json_path(&root.join("frontend"))?;
    let stdlib = json_path(&root.join("../../../antt/lib"))?;
    let work = Scratch::create(&env::temp_dir())?;
    let mut extra = String::new();
    if let Some(index) = index {
        let absolute = index
            .canonicalize()
            .map_err(|e| format!("core index: {e}"))?;
        if !absolute.join("src/Every.antt").is_file()
            || !absolute.join("antt-project.json").is_file()
        {
            return Err("missing core index, see tools/core-index.sh".into());
        }
        extra = format!(r#","Build":"{}""#, json_path(&absolute)?);
    }
    let project = format!(
        r#"{{"name":"Entry","mounts":{{"RattleA64":"{front}","std":"{stdlib}"{extra}}},"native-extensions":["nat","char","string"]}}"#
    );
    fs::write(work.0.join("antt-project.json"), project).map_err(|e| e.to_string())?;
    fs::create_dir(work.0.join("src")).map_err(|e| e.to_string())?;
    fs::write(work.0.join("src/Lib.antt"), query).map_err(|e| e.to_string())?;
    let antt = env::var_os("ANTT").unwrap_or_else(|| "antt".into());
    let antt_path = Path::new(&antt);
    let exe = if antt_path.components().count() > 1 {
        antt_path
            .canonicalize()
            .map_err(|e| format!("locate AnTT: {e}"))?
    } else {
        antt_path.to_owned()
    };
    let output = Command::new(exe)
        .current_dir(&work.0)
        .arg("nf")
        .args(if index.is_some() {
            &["--arena-nodes", "48000000"][..]
        } else {
            &[]
        })
        .args([
            "--no-cache",
            "--whole",
            "--step-limit",
            "4000000000",
            "--memory-limit",
            "4GiB",
            "src/Lib.antt",
            "run",
        ])
        .output()
        .map_err(|e| format!("execute AnTT: {e}. Set ANTT to the path of the antt binary."))?;
    if !output.status.success() {
        return Err(format!(
            "AnTT {}: {}{}",
            output.status,
            String::from_utf8_lossy(&output.stderr),
            String::from_utf8_lossy(&output.stdout)
        ));
    }
    parse_wire(std::str::from_utf8(&output.stdout).map_err(|e| e.to_string())?)
}

// Only replace the destination after both compilation and writing succeed.
fn install(output: &Path, image: &[u8]) -> Res<()> {
    let dir = output.parent().ok_or("missing output path")?;
    let stage = Scratch::create(dir)?;
    let path = stage.0.join("image");
    let mut file = fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o755)
        .open(&path)
        .map_err(|e| e.to_string())?;
    file.write_all(image).map_err(|e| e.to_string())?;
    drop(file);
    fs::rename(path, output).map_err(|e| format!("{}: {e}", output.display()))
}

fn run() -> Res<()> {
    let (mut unproved, mut dump) = (false, false);
    let (mut input, mut output) = (None, None);
    let mut modules = false;
    let mut index = None;
    let mut crates = Vec::new();
    let mut args = env::args_os().skip(1);
    while let Some(a) = args.next() {
        match a.to_str() {
            Some("--help" | "-h") => {
                println!("{USAGE}");
                return Ok(());
            }
            Some("--version") => {
                println!(
                    "rattle-aarch64 {} (experimental, unproved)",
                    env!("CARGO_PKG_VERSION")
                );
                return Ok(());
            }
            Some("--modules") => modules = true,
            Some("--core-index") if index.is_none() => {
                index = Some(PathBuf::from(
                    args.next().ok_or("missing core index directory")?,
                ));
            }
            Some("--crate") => crates.push(
                args.next()
                    .ok_or("missing crate specification")?
                    .into_string()
                    .map_err(|_| "crate specification must be UTF-8")?,
            ),
            Some("--unproved") => unproved = true,
            Some("--emit-wire") => dump = true,
            Some("-o") if output.is_none() => {
                output = Some(PathBuf::from(args.next().ok_or("missing file after -o")?))
            }
            Some(s) if s.starts_with('-') => return Err(format!("unknown or repeated option {s}")),
            _ if input.is_none() => input = Some(PathBuf::from(a)),
            _ => return Err(USAGE.into()),
        }
    }
    if !unproved {
        return Err(format!("this target requires explicit --unproved\n{USAGE}"));
    }
    let input = input.ok_or(USAGE)?;
    if dump == output.is_some() {
        return Err(USAGE.into());
    }
    let query = source::query(&input, modules, &crates, output.as_deref(), index.is_some())?;
    let words = frontend(query, index.as_deref())?;
    if let Some(path) = output {
        let image = rattle_aarch64::compile_words(&words)?;
        install(&path, &image)?;
    } else {
        println!(
            "{}",
            words
                .iter()
                .map(u64::to_string)
                .collect::<Vec<_>>()
                .join(" ")
        );
    }
    Ok(())
}
fn main() -> ExitCode {
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("rattle-aarch64: {e}");
            ExitCode::FAILURE
        }
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn parses_only_complete_answers() {
        assert_eq!(
            parse_wire("RattleA64.encoded (1 ∷ 42 ∷ [])\n").unwrap(),
            [1, 42]
        );
        for bad in [
            "",
            "RattleA64.failed bad",
            "RattleA64.encoded (1 ∷ ??? ∷ [])",
            "RattleA64.encoded (1 ∷ 2",
        ] {
            assert!(parse_wire(bad).is_err());
        }
    }
}
