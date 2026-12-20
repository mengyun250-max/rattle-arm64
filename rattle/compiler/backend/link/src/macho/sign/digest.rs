// Copyright 2026 Anthropic PBC
// SPDX-License-Identifier: Apache-2.0

//! The SHA-256 of the signature's pages, picked by the target that the linker itself is built for. This
//! file is a `.rs` file only so that it can say `cfg(target_os)`, which a `.rt` file can't.
//!
//! - `aarch64-macos`: `libsystem`, CommonCrypto's `CC_SHA256` from libSystem, which every program here
//!   loads already, and which uses the processor's SHA-256 instructions.
//! - any other, such as x86-64 Linux cross-linking for macOS: this crate's own (`sign::sha256_into`).
//!
//! Both give the same bytes.

#[cfg(target_os = "macos")]
mod libsystem;
#[cfg(target_os = "macos")]
pub(crate) use libsystem::sha256;

#[cfg(not(target_os = "macos"))]
pub(crate) use super::sha256_into as sha256;
