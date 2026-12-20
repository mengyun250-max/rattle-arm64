// SPDX-License-Identifier: Apache-2.0
// Use the same OS cfg as std::env::consts. A cross build uses the target
// of the compiler being built, independent of its seed's host.
#[cfg(target_os = "android")]
pub const TARGET: &str = "aarch64-android";
#[cfg(target_os = "linux")]
pub const TARGET: &str = "aarch64-linux";
#[cfg(target_os = "macos")]
pub const TARGET: &str = "aarch64-macos";
