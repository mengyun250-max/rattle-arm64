// Copyright 2026 Anthropic PBC
// SPDX-License-Identifier: Apache-2.0

// The target's names, Rust's std's values. This is a `.rs` file only so that it can say `cfg(target_os)`, which a
// `.rt` file can't: it was a module of fixed x86_64-linux names in env.rt, which were wrong on macOS (M4.3 found
// it). On x86_64-linux the items are as they were, so std's outputs are too.

#[cfg(target_os = "linux")]
pub const ARCH: &str = "x86_64";
#[cfg(target_os = "macos")]
pub const ARCH: &str = "aarch64";
pub const FAMILY: &str = "unix";
#[cfg(target_os = "linux")]
pub const OS: &str = "linux";
#[cfg(target_os = "macos")]
pub const OS: &str = "macos";
#[cfg(target_os = "linux")]
pub const DLL_EXTENSION: &str = "so";
#[cfg(target_os = "macos")]
pub const DLL_EXTENSION: &str = "dylib";
pub const DLL_PREFIX: &str = "lib";
#[cfg(target_os = "linux")]
pub const DLL_SUFFIX: &str = ".so";
#[cfg(target_os = "macos")]
pub const DLL_SUFFIX: &str = ".dylib";
pub const EXE_EXTENSION: &str = "";
pub const EXE_SUFFIX: &str = "";
