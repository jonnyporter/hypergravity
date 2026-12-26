// Unpacks weights of 4 bits into 16 bit numbers, rows and columns exchanged.
#include <arm_neon.h>
#include <dispatch/dispatch.h>
#include <stdint.h>

enum { GROUP = 64, HIGH = 64, WIDE = 512 };

// A number of 16 bits, of either kind: the usual one, or the upper half of a float.
static inline float wide_of(const uint16_t *number, int upper) {
    if (!upper) return *(const float16_t *)number;
    union { uint32_t bits; float value; } one = {.bits = (uint32_t)*number << 16};
    return one.value;
}

// One group: its 16 possible values first, then a look into that table for each weight.
static inline void unpack_group(const uint8_t *w, float by, float off, float16_t *out) {
    static const float steps[16] = {0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15};
    const float32x4_t s = vdupq_n_f32(by), b = vdupq_n_f32(off);
    float16x8_t lower = vcvt_high_f16_f32(vcvt_f16_f32(vfmaq_f32(b, vld1q_f32(steps), s)), vfmaq_f32(b, vld1q_f32(steps + 4), s));
    float16x8_t upper = vcvt_high_f16_f32(vcvt_f16_f32(vfmaq_f32(b, vld1q_f32(steps + 8), s)), vfmaq_f32(b, vld1q_f32(steps + 12), s));
    const uint8x16_t first = vuzp1q_u8(vreinterpretq_u8_f16(lower), vreinterpretq_u8_f16(upper));
    const uint8x16_t second = vuzp2q_u8(vreinterpretq_u8_f16(lower), vreinterpretq_u8_f16(upper));
    for (int n = 0; n < GROUP / 32; ++n) {
        const uint8x16_t packed = vld1q_u8(w + 16 * n), low = vandq_u8(packed, vdupq_n_u8(15)), high = vshrq_n_u8(packed, 4);
        const uint8x16_t q[2] = {vzip1q_u8(low, high), vzip2q_u8(low, high)};
        for (int k = 0; k < 2; ++k) {
            const uint8x16_t one = vqtbl1q_u8(first, q[k]), two = vqtbl1q_u8(second, q[k]);
            vst1q_u8((uint8_t *)(out + 32 * n + 16 * k), vzip1q_u8(one, two));
            vst1q_u8((uint8_t *)(out + 32 * n + 16 * k + 8), vzip2q_u8(one, two));
        }
    }
}

// Eight rows of eight numbers become eight columns.
static inline void turn_eight(const float16_t *from, long across, float16_t *to, long down) {
    uint16x8_t a[8], b[8];
    for (int n = 0; n < 8; ++n) a[n] = vld1q_u16((const uint16_t *)(from + n * across));
    for (int n = 0; n < 4; ++n) { b[2 * n] = vtrn1q_u16(a[2 * n], a[2 * n + 1]); b[2 * n + 1] = vtrn2q_u16(a[2 * n], a[2 * n + 1]); }
#define PAIR(kind, x, y) vreinterpretq_u16_u32(kind(vreinterpretq_u32_u16(x), vreinterpretq_u32_u16(y)))
    for (int n = 0; n < 2; ++n) {
        a[4 * n] = PAIR(vtrn1q_u32, b[4 * n], b[4 * n + 2]); a[4 * n + 1] = PAIR(vtrn1q_u32, b[4 * n + 1], b[4 * n + 3]);
        a[4 * n + 2] = PAIR(vtrn2q_u32, b[4 * n], b[4 * n + 2]); a[4 * n + 3] = PAIR(vtrn2q_u32, b[4 * n + 1], b[4 * n + 3]);
    }
#undef PAIR
#define HALVES(kind, x, y) vreinterpretq_u16_u64(kind(vreinterpretq_u64_u16(x), vreinterpretq_u64_u16(y)))
    for (int n = 0; n < 4; ++n) {
        vst1q_u16((uint16_t *)(to + n * down), HALVES(vtrn1q_u64, a[n], a[n + 4]));
        vst1q_u16((uint16_t *)(to + (n + 4) * down), HALVES(vtrn2q_u64, a[n], a[n + 4]));
    }
#undef HALVES
}

// `rows` and `columns` of a packed matrix, from `row` and `column` on. `wide` is its number of columns, `step` how
// far two rows of the result lie apart, in numbers. Everything is a multiple of 64. `upper` tells the kind of the scales.
static void unpack_turned(const uint8_t *w, const uint16_t *s, const uint16_t *b, int upper, long wide, long row, long rows, long column, long columns,
                          float scale, float16_t *out, long step, int threads) {
    const long strips = rows / HIGH;
    dispatch_apply((size_t)threads, dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^(size_t thread) {
        float16_t part[HIGH * WIDE] __attribute__((aligned(128)));
        for (long strip = strips * (long)thread / threads; strip < strips * ((long)thread + 1) / threads; ++strip) {
            for (long c = 0; c < columns; c += WIDE) {
                const long some = columns - c < WIDE ? columns - c : WIDE;
                for (long r = 0; r < HIGH; ++r) {
                    const long from = (row + strip * HIGH + r) * wide + column + c;
                    for (long g = 0; g < some; g += GROUP) {
                        const long group = (from + g) / GROUP;
                        unpack_group(w + (from + g) / 2, wide_of(s + group, upper) * scale, wide_of(b + group, upper) * scale, part + r * WIDE + g);
                    }
                }
                for (long r = 0; r < HIGH; r += 8)
                    for (long g = 0; g < some; g += 8) turn_eight(part + r * WIDE + g, WIDE, out + (c + g) * step + strip * HIGH + r, step);
            }
        }
    });
}
