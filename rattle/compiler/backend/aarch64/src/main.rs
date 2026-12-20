// SPDX-License-Identifier: Apache-2.0
//! Freestanding driver. AnTT executes the Rattle reference front end. The host
//! neither parses Rattle nor runs a C compiler, an assembler or a linker.
mod source;
use std::{
    env, fs,
    io::{self, Read, Write},
    os::unix::fs::{DirBuilderExt, OpenOptionsExt},
    path::{Path, PathBuf},
    process::{Command, ExitCode, Stdio},
};

const USAGE: &str =
    "rattle-aarch64 --unproved [--modules] [--core-index DIR [--stage0-libs [--staged DIR]]] [--extern NAME] [--elf-writer PATH | --linker PATH | --codegen PATH | --rattle-backend] [--crate NAME=ROOT.rt[,DEP...]] INPUT.rt -o OUTPUT
rattle-aarch64 --unproved --emit-wire INPUT.rt
rattle-aarch64 --unproved --from-wire INPUT.mir [--elf-writer PATH | --linker PATH | --codegen PATH | --rattle-backend] -o OUTPUT

Experimental Linux AArch64 target for trusted programs. No ARM proof.
--stage0-libs trusts indexed library bodies as in the upstream bootstrap.
--rattle-backend selects the bundled Rattle MIR compiler (RATTLE_A64_SEED).
--codegen PATH sends MIR directly to a trusted native code generator.
--staged DIR caches trusted MIR and uses rattle-antt-query and Python 3.11+.
RATTLE_A64_QUERY selects the path of the optional query executable.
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

// Replay an explicitly selected, trusted stream. This bypasses AnTT and is
// useful for comparing two code generators without rebuilding a large index.
fn replay(src: &Path, dst: &Path) -> Res<Vec<u64>> {
    let actual = fs::canonicalize(src).map_err(|e| format!("{}: {e}", src.display()))?;
    if dst.canonicalize().ok().as_ref() == Some(&actual) {
        return Err("input and output must be different files".into());
    }
    let data = fs::read_to_string(src).map_err(|e| format!("{}: {e}", src.display()))?;
    word_list(&data)
}

fn word_list(data: &str) -> Res<Vec<u64>> {
    data.split_ascii_whitespace()
        .enumerate()
        .map(|(i, n)| {
            n.parse::<u64>()
                .map_err(|_| format!("invalid MIR word at index {i}"))
        })
        .collect()
}

fn backend() -> PathBuf {
    env::var_os("RATTLE_A64_ROOT")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from(env!("CARGO_MANIFEST_DIR")))
}

fn staged(query: &str, index: &Path, cache: &Path) -> Res<Vec<u64>> {
    let script = backend().join("tools/staged.py");
    let mut child = Command::new("python3")
        .arg("-I")
        .arg(script)
        .arg(index)
        .arg(cache)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .map_err(|e| format!("launch staged front end: {e}"))?;
    let sent = child.stdin.take().unwrap().write_all(query.as_bytes());
    let output = child
        .wait_with_output()
        .map_err(|e| format!("staged front end: {e}"))?;
    if !output.status.success() {
        return Err(format!("staged front end {}", output.status));
    }
    sent.map_err(|e| format!("write staged query: {e}"))?;
    word_list(std::str::from_utf8(&output.stdout).map_err(|e| e.to_string())?)
}

fn frontend(query: String, index: Option<&Path>) -> Res<Vec<u64>> {
    let root = backend();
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

enum Payload {
    Relocated(rattle_aarch64::Sections),
    Object(rattle_aarch64::Object),
    Mir(Vec<u64>),
}

// Only replace the destination after both compilation and writing succeed.
fn install(output: &Path, payload: Payload, writer: Option<&Path>) -> Res<()> {
    let dir = output.parent().ok_or("missing output path")?;
    let stage = Scratch::create(dir)?;
    let path = stage.0.join("image");
    let mut file = fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o755)
        .open(&path)
        .map_err(|e| e.to_string())?;
    if let Some(exe) = writer {
        let phase = if matches!(payload, Payload::Mir(_)) {
            "native code generator"
        } else {
            "ELF writer"
        };
        if exe
            .canonicalize()
            .ok()
            .is_some_and(|p| output.canonicalize().ok() == Some(p))
        {
            return Err(format!("output path would replace the {phase}"));
        }
        let mut child = Command::new(exe)
            .stdin(Stdio::piped())
            .stdout(file)
            .spawn()
            .map_err(|e| format!("execute {phase} {}: {e}", exe.display()))?;
        let input = child.stdin.take().unwrap();
        let sent = match payload {
            Payload::Relocated(sections) => sections.send(input),
            Payload::Object(object) => object.send(input),
            Payload::Mir(words) => {
                let mut stream = io::BufWriter::new(input);
                words
                    .iter()
                    .try_for_each(|word| writeln!(stream, "{word}"))
                    .and_then(|_| stream.flush())
            }
        };
        let status = child.wait().map_err(|e| format!("wait for {phase}: {e}"))?;
        if !status.success() {
            return Err(format!("{phase} returned {status}"));
        }
        sent.map_err(|e| format!("send input to {phase}: {e}"))?;
        let mut head = [0u8; 20];
        fs::File::open(&path)
            .and_then(|mut f| f.read_exact(&mut head))
            .map_err(|e| format!("read {phase} output: {e}"))?;
        if &head[..7] != b"\x7fELF\x02\x01\x01" || head[16..20] != [2, 0, 183, 0] {
            return Err(format!(
                "expected a Linux AArch64 executable from the {phase}"
            ));
        }
    } else {
        let Payload::Relocated(sections) = payload else {
            return Err("unlinked object requires a linker".into());
        };
        file.write_all(&sections.image())
            .map_err(|e| e.to_string())?;
        drop(file);
    }
    fs::rename(path, output).map_err(|e| format!("{}: {e}", output.display()))
}

fn run() -> Res<()> {
    let (mut unproved, mut dump) = (false, false);
    let (mut input, mut output) = (None, None);
    let mut modules = false;
    let mut from_wire = false;
    let mut stage0 = false;
    let mut stage_dir = None;
    let mut index = None;
    let mut writer = None;
    let mut link = false;
    let mut codegen = false;
    let mut crates = Vec::new();
    let mut externs = Vec::new();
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
            Some("--stage0-libs") if !stage0 => stage0 = true,
            Some("--staged") if stage_dir.is_none() => {
                stage_dir = Some(PathBuf::from(args.next().ok_or("missing stage directory")?));
            }
            Some("--rattle-backend") if writer.is_none() => {
                writer = Some(PathBuf::from(env::var_os("RATTLE_A64_SEED").ok_or(
                    "no bundled Rattle backend, set RATTLE_A64_SEED or use --codegen PATH",
                )?));
                codegen = true;
            }
            Some("--codegen") if writer.is_none() => {
                writer = Some(PathBuf::from(
                    args.next().ok_or("missing code generator path")?,
                ));
                codegen = true;
            }
            Some("--linker") if writer.is_none() => {
                link = true;
                writer = Some(PathBuf::from(args.next().ok_or("missing linker path")?));
            }
            Some("--elf-writer") if writer.is_none() => {
                writer = Some(PathBuf::from(args.next().ok_or("missing ELF writer path")?));
            }
            Some("--core-index") if index.is_none() => {
                index = Some(PathBuf::from(
                    args.next().ok_or("missing core index directory")?,
                ));
            }
            Some("--extern") => externs.push(
                args.next()
                    .ok_or("missing indexed crate name")?
                    .into_string()
                    .map_err(|_| "crate name must be UTF-8")?,
            ),
            Some("--crate") => crates.push(
                args.next()
                    .ok_or("missing crate specification")?
                    .into_string()
                    .map_err(|_| "crate specification must be UTF-8")?,
            ),
            Some("--unproved") => unproved = true,
            Some("--emit-wire") => dump = true,
            Some("--from-wire") => from_wire = true,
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
    if dump == output.is_some() || (dump && writer.is_some()) {
        return Err(USAGE.into());
    }
    if stage_dir.is_some() && !stage0 {
        return Err("--staged requires --stage0-libs and --core-index".into());
    }
    if stage0 && index.is_none() {
        return Err("--stage0-libs requires --core-index".into());
    }
    let words = if from_wire {
        if dump || index.is_some() || modules || !crates.is_empty() || !externs.is_empty() {
            return Err("--from-wire accepts only a trusted MIR file and output options".into());
        }
        replay(&input, output.as_deref().ok_or(USAGE)?)?
    } else {
        let query = source::query(
            &input,
            modules,
            &crates,
            output.as_deref(),
            index.is_some(),
            stage0,
            &externs,
        )?;
        if let Some(cache) = stage_dir {
            staged(
                &query,
                index.as_deref().ok_or("--staged requires --core-index")?,
                &cache,
            )?
        } else {
            frontend(query, index.as_deref())?
        }
    };
    if let Some(path) = output {
        if codegen {
            return install(&path, Payload::Mir(words), writer.as_deref());
        }
        let object = rattle_aarch64::compile_object(&words)?;
        let payload = if link {
            Payload::Object(object)
        } else {
            Payload::Relocated(object.link()?)
        };
        install(&path, payload, writer.as_deref())?;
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
