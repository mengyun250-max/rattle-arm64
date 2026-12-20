// SPDX-License-Identifier: Apache-2.0
// Each entry has its own relocation-free section. See embed.py.
#include "syscall.h"

U linux_map_pages(U n) { return map(n); }
S linux_unmap_pages(U p, U n) { return n ? SC2(215,p,n) : 0; }
U linux_remap_pages(U p, U n, U new_n) {
    if (!n || !new_n || new_n > (1UL << 47)) return 0;
    S result=SC4(216,p,n,new_n,1); // MREMAP_MAYMOVE
    return KERNEL_ERROR(result) ? 0 : (U)result;
}

S linux_wait(U word, W expected, W timed, U ns) {
    U timeout[2] = {ns / 1000000000UL, ns % 1000000000UL};
    return SC4(98,word,128,expected,timed ? timeout : 0); // FUTEX_WAIT_PRIVATE
}
S linux_wake(U word, W count) {
    return SC3(98,word,129,count > 0x7fffffff ? 0x7fffffff : count);
}
S linux_report(U text, U len) { return SC3(64,2,text,len); }

struct Stack { U top, limit; };

INLINE U main_stack_size(const Byte *s, U fallback) {
    // Parse RATTLE_STACK_BYTES without introducing a global string relocation.
    if (s[0]!='R' || s[1]!='A' || s[2]!='T' || s[3]!='T' || s[4]!='L'
        || s[5]!='E' || s[6]!='_' || s[7]!='S' || s[8]!='T' || s[9]!='A'
        || s[10]!='C' || s[11]!='K' || s[12]!='_' || s[13]!='B'
        || s[14]!='Y' || s[15]!='T' || s[16]!='E' || s[17]!='S' || s[18]!='=') return fallback;
    U value=0;
    for (s+=19; *s; ++s) {
        if (*s<'0' || *s>'9') return 0;
        value = value * 10 + *s - '0';
        if (value > MAX_STACK) return 0;
    }
    return value;
}

// The kernel's input vectors are on the initial stack. Keep an independent
// contiguous copy with the six bounds that std::env and the intrinsics expect.
struct Stack linux_start(U argc, Byte **argv, Byte **envp, U *bounds, U *settings, U def, U reserve) {
    const struct Stack bad = {0,0};
    if (reserve > MAX_STACK || argc > (1UL<<28)) return bad;
    U bytes=0, envc=0;
    if (!def || def > MAX_STACK) def = 8UL<<20;
    U stack=def;
    U limits[2];
    if (SC4(261,0,3,0,limits)==0 && limits[0] && limits[0]<=MAX_STACK) stack=limits[0];
    settings[2]=stack;
    // One shared exit stack. A child holds the first word from its last
    // private stack access until the kernel clears child_tid at exit.
    settings[3]=map(GUARD);
    if (!settings[3]) return bad;
    for (U i=0; i<argc; i++) {
        const Byte *s=argv[i];
        do { bytes++; } while (*s++);
    }
    while (envp && envp[envc]) {
        const Byte *s=envp[envc++];
        stack=main_stack_size(s,stack);
        do { bytes++; } while (*s++);
    }
    if (!stack || stack > MAX_STACK) return bad;
    U list=(argc+envc+2)*8;
    U region=map(list+bytes+1);
    if (!region) return bad;
    Byte **ptr=(Byte **)region, *at=(Byte *)(region+list);
    for (U set=0; set<2; set++) {
        U count=set ? envc : argc;
        Byte **source=set ? envp : argv;
        bounds[set]=(U)at;
        bounds[3+set]=(U)ptr;
        for (U i=0; i<count; i++) {
            const Byte *p=source[i];
            *ptr++=at;
            do { *at++=*p; } while (*p++);
        }
        *ptr++=0;
    }
    bounds[2]=(U)at;
    bounds[5]=(U)ptr;
    volatile U action[4]; // SIG_IGN for SIGPIPE
    action[0]=1;
    action[1]=action[2]=action[3]=0;
    if (SC4(134,13,action,0,8)<0) return bad;
    U size=(stack+reserve+15)&~15UL;
    U addr=guarded(size);
    if (!addr) return bad;
    struct Stack out={addr+GUARD+size,addr+GUARD+reserve};
    return out;
}

// clone starts directly at the next instruction. The child's short-lived
// call frame is above the Rattle TLS range. After enter returns it unmaps
// the entire allocation and calls SYS_exit without another stack access.
U linux_spawn(U entry, U argument, U size, U enter, U reserve, U locals, U def, U exit_stack) {
    if (!exit_stack) return 0;
    if (!size) size=def;
    if (!size || size>MAX_STACK || reserve>MAX_STACK || locals>(1UL<<46)) return 0;
    U stack=(size+reserve+15)&~15UL;
    // The kernel may align mmap to 4 KiB, even though the ELF layout
    // rounds the TLS start to at least 16 KiB. Keep that padding, the 96
    // bytes saved by enter_code and our 64-byte argument frame disjoint.
    U region=stack+((locals+15)&~15UL)+GUARD+96+64;
    U addr=guarded(region);
    if (!addr) return 0;
    U *frame=(U *)(addr+GUARD+region-64);
    frame[0]=addr+GUARD+stack;
    frame[1]=addr+GUARD+reserve;
    frame[2]=entry;
    frame[3]=argument;
    frame[4]=addr;
    frame[5]=GUARD+region;
    frame[6]=enter;
    frame[7]=exit_stack;
    register S result __asm__("x0")=0x250f00; // VM, FS, FILES, SIGHAND, THREAD, SYSVSEM, CHILD_CLEARTID
    register U child_sp __asm__("x1")=(U)frame;
    register U child_tid __asm__("x4")=exit_stack;
    __asm__ volatile(
        "mov x2,xzr\nmov x3,xzr\nmov x8,#220\nsvc #0\n"
        "cbnz x0,1f\n"
        "ldp x0,x1,[sp]\nldp x2,x3,[sp,#16]\nldr x16,[sp,#48]\nblr x16\n"
        // An Android syscall boundary may need to access the current SP.
        // Transfer to a valid stack *before* dropping the old mapping.
        "ldr x9,[sp,#56]\n"
        "2: ldaxr w10,[x9]\ncbnz w10,3f\nmov w10,#1\n"
        "stxr w11,w10,[x9]\ncbnz w11,2b\n"
        "ldp x0,x1,[sp,#32]\nadd sp,x9,#4,lsl #12\n"
        "mov x8,#215\nsvc #0\n"
        "mov x0,xzr\nmov x8,#93\nsvc #0\nbrk #0\n"
        "3: clrex\nmov x8,#124\nsvc #0\nb 2b\n1:"
        : "+r"(result), "+r"(child_sp) : "r"(child_tid) : "x2","x3","x8","memory","cc");
    if (result>0) return 1;
    SC2(215,addr,region+GUARD);
    return 0;
}
