// Copyright 2026 Anthropic PBC
// SPDX-License-Identifier: Apache-2.0
// Modified for the ARMv8-A Android/Linux port.

// Use the processor and OS independently. Both Linux targets use .so.
#[cfg(target_arch = "x86_64")]
pub const ARCH: &str = "x86_64";
#[cfg(target_arch = "aarch64")]
pub const ARCH: &str = "aarch64";
pub const FAMILY: &str = "unix";
#[cfg(target_os = "linux")]
pub const OS: &str = "linux";
#[cfg(target_os = "android")]
pub const OS: &str = "android";
#[cfg(target_os = "macos")]
pub const OS: &str = "macos";
#[cfg(any(target_os = "linux", target_os = "android"))]
pub const DLL_EXTENSION: &str = "so";
#[cfg(target_os = "macos")]
pub const DLL_EXTENSION: &str = "dylib";
pub const DLL_PREFIX: &str = "lib";
#[cfg(any(target_os = "linux", target_os = "android"))]
pub const DLL_SUFFIX: &str = ".so";
#[cfg(target_os = "macos")]
pub const DLL_SUFFIX: &str = ".dylib";
pub const EXE_EXTENSION: &str = "";
pub const EXE_SUFFIX: &str = "";
