// Copyright 2026 Anthropic PBC
// SPDX-License-Identifier: Apache-2.0

//! What is particular to an operating system.

// This is a `.rs` file (it was os.rt) only so that it can say `cfg(target_os)`, which a `.rt` file can't:
// `darwin` is there only on macOS, and not in a proved build (`sys.rs`'s feature `linux-calls`), since its
// libSystem functions have no contracts. Every other module is the same on each target, and so are its `.rt` files.

pub mod fd;
pub mod linux;
pub mod raw;
pub mod unix;

#[cfg(all(target_os = "macos", not(feature = "linux-calls")))]
pub mod darwin;
