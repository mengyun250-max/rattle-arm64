// SPDX-License-Identifier: Apache-2.0
// Linux AArch64 freestanding syscall layer for the Rattle ARM64 backend.
// Only the kernel ABI is involved. No bionic or dynamic loader is required.
typedef unsigned long U;
typedef long S;
typedef unsigned int W;
typedef unsigned char Byte;
#define INLINE static __attribute__((always_inline)) inline

INLINE S trap(U nr, U a, U b, U c, U d, U e, U f) {
    register U x8 __asm__("x8") = nr;
    register U x0 __asm__("x0") = a;
    register U x1 __asm__("x1") = b;
    register U x2 __asm__("x2") = c;
    register U x3 __asm__("x3") = d;
    register U x4 __asm__("x4") = e;
    register U x5 __asm__("x5") = f;
    __asm__ volatile("svc #0" : "+r"(x0)
                     : "r"(x8), "r"(x1), "r"(x2), "r"(x3), "r"(x4), "r"(x5)
                     : "memory", "cc");
    return (S)x0;
}
#define SC0(n) trap(n,0,0,0,0,0,0)
#define SC1(n,a) trap(n,(U)(a),0,0,0,0,0)
#define SC2(n,a,b) trap(n,(U)(a),(U)(b),0,0,0,0)
#define SC3(n,a,b,c) trap(n,(U)(a),(U)(b),(U)(c),0,0,0)
#define SC4(n,a,b,c,d) trap(n,(U)(a),(U)(b),(U)(c),(U)(d),0,0)
#define SC5(n,a,b,c,d,e) trap(n,(U)(a),(U)(b),(U)(c),(U)(d),(U)(e),0)

#define GUARD 16384UL
#define MAX_STACK (1UL << 40)
#define AT_FDCWD (-100L)
#define ENOSYS 38
#define EINVAL 22
#define EBADF 9
#define EFAULT 14
#define NOFOLLOW 0x100
#define REMOVEDIR 0x200
#define KERNEL_ERROR(x) ((U)(x) >= (U)-4095L)

INLINE U map(U bytes) {
    if (bytes > (1UL << 47)) return 0;
    S addr = trap(222,0,bytes ? bytes : 1,3,0x22,(U)-1,0); // mmap anonymous private
    return KERNEL_ERROR(addr) ? 0 : (U)addr;
}

INLINE U guarded(U bytes) {
    U addr = map(GUARD + bytes);
    if (addr && SC3(226,addr,GUARD,0) != 0) {
        SC2(215,addr,GUARD+bytes);
        return 0;
    }
    return addr;
}
