# Rattle on AArch64 Linux

This directory contains the experimental ARM64 port. It is independent of the
x86-64 proof and has no verification theorem. The first milestone tests a
little-endian static ELF writer, PC-relative branches, function entry and
return, and the Linux exit syscall on a native AArch64 host.

Run `cargo test` here with a Rust 2024 toolchain. The native execution test
runs on AArch64 Linux only and needs an executable temporary directory.
