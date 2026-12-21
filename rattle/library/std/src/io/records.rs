// SPDX-License-Identifier: Apache-2.0
//! Buffered numeric records for the freestanding ARM64 ELF runtime.
//! The raw helper is not part of the checked-build interface.

#[cfg(all(target_arch = "aarch64", any(target_os = "linux", target_os = "android")))]
mod arm64;
#[cfg(all(target_arch = "aarch64", any(target_os = "linux", target_os = "android")))]
pub use arm64::StdoutRecords;
