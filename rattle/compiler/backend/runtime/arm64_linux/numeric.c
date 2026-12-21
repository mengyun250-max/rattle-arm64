// SPDX-License-Identifier: Apache-2.0
// Freestanding ARM64 numeric-record adapter. Integer arithmetic only.
// The rounding interval and tie policy follow library/core/src/str/print_float.rt.
// Build with embed_numeric.py. No process globals, libc, FP environment or filesystem.
typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned int u32;
typedef unsigned long long u64;
typedef unsigned __int128 u128;
#define INLINE static inline __attribute__((always_inline))
struct __attribute__((packed, aligned(4))) tables {
    u64 five[28];
    u16 pairs[100];
};

INLINE void two(u8 *dst, u16 value) {
    __builtin_memcpy(dst, &value, 2);
}

INLINE void four(u8 *dst, u32 n, const struct tables *t) {
    two(dst, t->pairs[n / 100]);
    two(dst + 2, t->pairs[n % 100]);
}

INLINE void eight(u8 *dst, u32 n, const struct tables *t) {
    four(dst, n / 10000, t);
    four(dst + 4, n % 10000, t);
}

// A non-padded leading group of 1..4 digits, including zero.
INLINE u8 *leading(u8 *dst, u32 n, const struct tables *t) {
    if (n >= 100) {
        u32 hi = n / 100;
        if (hi < 10) *dst++ = '0' + hi;
        else { two(dst, t->pairs[hi]); dst += 2; }
        two(dst, t->pairs[n % 100]);
        return dst + 2;
    }
    if (n < 10) { *dst = '0' + n; return dst + 1; }
    two(dst, t->pairs[n]);
    return dst + 2;
}

INLINE u8 *natural(u8 *dst, u64 n, const struct tables *t) {
    if (n < 10000) return leading(dst, (u32)n, t);
    if (n < 100000000) {
        dst = leading(dst, (u32)n / 10000, t);
        four(dst, (u32)n % 10000, t);
        return dst + 4;
    }
    u64 hi = n / 100000000;
    if (hi >= 100000000) {
        dst = leading(dst, (u32)(hi / 100000000), t);
        eight(dst, (u32)(hi % 100000000), t);
        dst += 8;
    } else if (hi >= 10000) {
        dst = leading(dst, (u32)hi / 10000, t);
        four(dst, (u32)hi % 10000, t);
        dst += 4;
    } else dst = leading(dst, (u32)hi, t);
    eight(dst, (u32)(n % 100000000), t);
    return dst + 8;
}

// For places 28..54 the divisor has 64..127 binary zeroes. Compute
// floor(a * 5^p / 2^shift) exactly, discarding the low 64 bits first.
// No endpoint is integral here: a != 0 has fewer than 57 bits and 5 is odd.
INLINE u64 wide(u64 a, u64 high, u64 low, u32 shift) {
    u128 m = (u128)a * high;
    return (u64)(((u128)(u64)(m >> 64) * low + ((u128)(u64)m * low >> 64)) >> (shift - 64));
}

INLINE u8 *decimal(u8 *out, u64 bits, const struct tables *t) {
    if (bits >> 63) *out++ = '-';
    u32 exponent = (bits >> 52) & 2047;
    u64 fraction = bits & ((1ull << 52) - 1);
    if (exponent == 0 && fraction == 0) { *out = '0'; return out + 1; }
    if (!exponent || exponent == 2047) return (u8 *)0;
    u32 twos = exponent - 1;
    u32 p = 324 - ((twos * 78913 + 182094) >> 18);
    if (p < 1 || p > 54) return (u8 *)0;
    u32 shift = 1076 - twos - p;
    u64 s = fraction | (1ull << 52);
    u64 q = 4 * s, lower = fraction ? 2 : 1;
    u64 lo, hi, rounded;
    // For p in 1..26 shift is in 2..62, so both halves fit a shift.
    if (p <= 26) {
        u64 k = t->five[p];
        u128 v = (u128)q * k;
        // The endpoints are included only for an even significand.
        u128 start = v - lower * k - (1 - (s & 1));
        u128 end = v + 2 * k - (s & 1);
        lo = ((u64)start >> shift | (u64)(start >> 64) << (64 - shift)) + 1;
        hi = (u64)end >> shift | (u64)(end >> 64) << (64 - shift);
        rounded = (((u64)v >> (shift - 1) | (u64)(v >> 64) << (65 - shift)) + 1) >> 1;
    } else if (p == 27) {
        u64 k = t->five[27];
        u128 v = (u128)q * k;
        lo = (u64)((v - lower * k) >> shift) + 1;
        hi = (u64)((v + 2 * k) >> shift);
        rounded = ((u64)(v >> (shift - 1)) + 1) >> 1;
    } else {
        u64 a = t->five[27], b = t->five[p - 27];
        lo = wide(q - lower, a, b, shift) + 1;
        hi = wide(q + 2, a, b, shift);
        rounded = (wide(2 * q, a, b, shift) + 1) >> 1;
    }
    // A narrow power of two can require another place. Let core do it.
    if (lo > hi) return (u8 *)0;
    u64 digits = hi / 10 * 10;
    if (digits < lo) {
        digits = rounded < lo ? lo : rounded > hi ? hi : rounded;
    } else {
        while (p && digits % 10 == 0) { digits /= 10; --p; }
    }
    // The shortest coefficient is at most 17 digits. Format adjacent
    // pairs, then make one gap for the point without per-digit copies.
    // The temporary is fully initialized: the two fixed-size copies may
    // read into its suffix. Extra destination bytes stay in spare room.
    u8 text[24] = {0};
    u32 count = (u32)(natural(text, digits, t) - text);
    if (count <= p) {
        *out++ = '0';
        *out++ = '.';
        u32 pad = p - count;
        while (pad >= 8) {
            __builtin_memset(out, '0', 8);
            out += 8;
            pad -= 8;
        }
        __builtin_memset(out, '0', 8);
        out += pad;
        __builtin_memcpy(out, text, 24);
        return out + count;
    }
    if (!p) {
        __builtin_memcpy(out, text, 24);
        return out + count;
    }
    u32 left = count - p;
    __builtin_memcpy(out + 1, text, 24);
    if (left < 4) {
        *out = text[0];
        if (left > 1) out[1] = text[1];
        if (left > 2) out[2] = text[2];
    } else {
        for (u32 i = 0; i < left; ++i) out[i] = text[i];
    }
    out[left] = '.';
    return out + count + 1;
}

// Arguments: fresh byte buffer, two-byte prefix | separator<<16 | kind<<24,
// 3 or 4 words, and the PC-relative constants supplied by embed_numeric.py.
// Kind 0 = three binary64 bit patterns, 1 = three unsigned, 2 = four
// unsigned. The caller reserves 208 bytes including scratch. On
// a miss the caller leaves the logical length untouched and uses core.
long linux_numeric_record(u8 *dst, u32 tag, u64 a, u64 b, u64 c, u64 d,
                          const struct tables *t) {
    u8 *out = dst + 2;
    two(dst, tag);
    u8 separator = tag >> 16;
    u32 kind = tag >> 24;
    if (kind == 0) {
        u64 words[3] = {a, b, c};
        for (u32 i = 0; i < 3; i++) {
            out = decimal(out, words[i], t);
            if (!out) return 0;
            *out++ = i == 2 ? '\n' : separator;
        }
    } else {
        out = natural(out, a, t);
        *out++ = separator;
        out = natural(out, b, t);
        *out++ = separator;
        out = natural(out, c, t);
        if (kind == 2) {
            *out++ = separator;
            out = natural(out, d, t);
        }
        *out++ = '\n';
    }
    return out - dst;
}
