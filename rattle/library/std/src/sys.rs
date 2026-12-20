// Copyright 2026 Anthropic PBC
// SPDX-License-Identifier: Apache-2.0
// Modified for the ARMv8-A Android/Linux port.

//! The operating system's layer, which std's platform code calls. The target picks it: this file is
//! a `.rs` file only so that it can say `cfg(target_os)`, which a `.rt` file can't.
//!
//! - Linux and Android: `linux`, the very system calls that std has always made. Each name there is a
//!   `use` of the same item in `intrinsics` or `os::linux`, so the code and the proofs are as before.
//! - `aarch64-macos`: `macos`, the same names and signatures, made with C calls into libSystem
//!   (`darwin` declares them, with Darwin's own constants, errno values and layouts). On macOS raw
//!   system calls are no stable ABI; Apple supports only libSystem. A call that isn't here yet still
//!   goes through `os::linux`'s `#[system_call]` and the runtime's Linux-over-libSystem shim.
//!
//! Each answer is Linux's: the result, or minus a Linux errno, which `io::decode` reads.
//!
//! A proved build of std for `aarch64-macos` has the feature `linux-calls` (`rattle-prove` gives it), and
//! so the `linux` layer, as before P5.2: std's proofs and contracts are about Linux's system calls, and a
//! C call adds nothing to the log that they speak of. So `darwin`'s libSystem functions have no contracts,
//! and only an unproved build calls them. The runtime's C shim makes a proved build's system calls.

#[cfg(any(target_os = "linux", target_os = "android", feature = "linux-calls"))]
mod linux;
#[cfg(any(target_os = "linux", target_os = "android", feature = "linux-calls"))]
pub(crate) use linux::*;

#[cfg(all(target_os = "macos", not(feature = "linux-calls")))]
pub(crate) mod darwin;
#[cfg(all(target_os = "macos", not(feature = "linux-calls")))]
mod macos;
#[cfg(all(target_os = "macos", not(feature = "linux-calls")))]
pub(crate) use macos::*;
