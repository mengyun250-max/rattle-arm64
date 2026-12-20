// SPDX-License-Identifier: Apache-2.0
#![cfg(all(target_os = "linux", target_arch = "aarch64"))]
use std::{fs, os::unix::fs::PermissionsExt, process::Command};

#[test]
fn linux_calls_main_and_returns_its_byte() {
    let dir = std::env::temp_dir().join(format!("rattle-elffile-{}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    let exe = dir.join("prog");
    for value in [0u8, 42, 255] {
        // A decoded fn main() -> u8 returning a single MIR constant.
        let image = rattle_aarch64::compile_words(&[
            3,
            5,
            0,
            1,
            1,
            5,
            0,
            8,
            0,
            0,
            2,
            1,
            8,
            value.into(),
            0,
        ])
        .unwrap();
        fs::write(&exe, image).unwrap();
        fs::set_permissions(&exe, fs::Permissions::from_mode(0o700)).unwrap();
        assert_eq!(
            Command::new(&exe).status().unwrap().code(),
            Some(value.into())
        );
    }
    fs::remove_file(exe).unwrap();
    fs::remove_dir(dir).unwrap();
}
