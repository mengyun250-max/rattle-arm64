// SPDX-License-Identifier: Apache-2.0
//! ARM64 ELF notes of the executable into which AnTT is statically linked.
//! A userspace loader may be the file behind /proc/self/exe. Use the
//! loaded program headers and select the image containing this callback.

use std::{mem, ptr, slice};

type Notes = Vec<(u64, Vec<u8>)>;

const READ: u32 = 4;
const WRITE: u32 = 2;
const EXEC: u32 = 1;

pub fn loaded_elf_notes() -> Notes {
    let mut notes = Notes::new();
    // SAFETY: dl_iterate_phdr calls visit synchronously, with this pointer.
    // The vector stays live and exclusively borrowed throughout the call.
    unsafe { libc::dl_iterate_phdr(Some(visit), ptr::from_mut(&mut notes).cast()) };
    notes
}

unsafe extern "C" fn visit(
    object: *mut libc::dl_phdr_info,
    size: usize,
    data: *mut libc::c_void,
) -> libc::c_int {
    if object.is_null() || size < mem::offset_of!(libc::dl_phdr_info, dlpi_phnum) + 2 {
        return 0;
    }
    // SAFETY: the loader provides at least the checked prefix of its record.
    // Read only those fields, even if the target libc defines a longer record.
    let (base, phdr, count) = unsafe {
        (
            (*object).dlpi_addr,
            (*object).dlpi_phdr,
            (*object).dlpi_phnum,
        )
    };
    if phdr.is_null() || count == 0 {
        return 0;
    }
    // SAFETY: the loader holds this object's count program headers live
    // during the callback. No borrow escapes it.
    let headers = unsafe { slice::from_raw_parts(phdr, usize::from(count)) };
    let address = visit as *const () as usize as u64;
    let Some(pc) = address.checked_sub(base) else {
        return 0;
    };
    if !headers.iter().any(|ph| {
        ph.p_type == libc::PT_LOAD
            && ph.p_flags & EXEC != 0
            && pc >= ph.p_vaddr
            && pc - ph.p_vaddr < ph.p_filesz
    }) {
        return 0;
    }
    // SAFETY: loaded_elf_notes supplied this unique Notes for the duration
    // of the synchronous callback, and the loader makes no concurrent calls.
    let notes = unsafe { &mut *data.cast::<Notes>() };
    for note in headers {
        if note.p_type != libc::PT_NOTE || note.p_filesz == 0 || note.p_filesz > 65536 {
            continue;
        }
        // An ELF note need not be mapped at all. Read only file-backed
        // bytes that belong to an immutable, readable segment of this image.
        if !headers.iter().any(|load| {
            load.p_type == libc::PT_LOAD
                && load.p_flags & (READ | WRITE) == READ
                && note
                    .p_vaddr
                    .checked_sub(load.p_vaddr)
                    .is_some_and(|offset| {
                        note.p_offset.checked_sub(load.p_offset) == Some(offset)
                            && offset
                                .checked_add(note.p_filesz)
                                .is_some_and(|end| end <= load.p_filesz && end <= load.p_memsz)
                    })
        }) {
            continue;
        }
        let Some(at) = base.checked_add(note.p_vaddr) else {
            continue;
        };
        if at == 0 || at.checked_add(note.p_filesz).is_none() {
            continue;
        }
        // SAFETY: this live image's read-only PT_LOAD contains the entire
        // note at base + vaddr. It is copied while the loader holds the image.
        let bytes = unsafe { slice::from_raw_parts(at as *const u8, note.p_filesz as usize) };
        notes.push((note.p_align, bytes.to_vec()));
    }
    1
}
