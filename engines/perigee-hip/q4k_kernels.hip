#pragma once
// Perigee-HIP: Paired Q4K_N32_K256 VRAM layout, Wave32 M=1 GEMV (with K-splitting
// and precomputed x_sum), and RDNA3 FP16 WMMA dispatch family (M=8..2048) for gfx1100.

#include <hip/hip_runtime.h>
#include <hip/hip_fp16.h>
#include <cstdint>
#include <cstdio>

namespace perigee {

using fp16x2  = _Float16 __attribute__((ext_vector_type(2)));
using fp16x8  = _Float16 __attribute__((ext_vector_type(8)));
using fp16x16 = _Float16 __attribute__((ext_vector_type(16)));
using fp32x8  = float    __attribute__((ext_vector_type(8)));

// Standard GGML Q4_K superblock (256 weights = 144 bytes).
struct __attribute__((packed)) BlockQ4K {
    uint16_t d;           // FP16 super-block scale
    uint16_t dmin;        // FP16 super-block min
    uint8_t  scales[12];  // 8 x 6-bit scale + 8 x 6-bit min
    uint8_t  qs[128];     // 256 x 4-bit weights (4 chunks of 64: low 32, high 32)
};
static_assert(sizeof(BlockQ4K) == 144, "BlockQ4K must be 144 bytes");

// Q4K_N32_K256 with one contiguous 16-byte payload per channel and group
// 32 output channels x 256 K-elements = exactly 4,608 bytes = 32 * 144 bytes (0% VRAM overhead).
// Even and odd nibbles share shifts, matching the two halves of a packed FP16 pair.
struct alignas(256) Q4KTile {
    uint32_t dm[32];        //  128 B: packed FP16 {d (lo16), dmin (hi16)}
    uint32_t sm[3][32];     //  384 B: 8 x 12-bit fields (s | (m << 6)) packed into 96 bits
    uint32_t q[8][32][4];   // 4096 B: 8 groups of 32 elems x 4 DWORDs (8 logical nibbles/DWORD)
};
static_assert(sizeof(Q4KTile) == 4608, "Q4KTile must be exactly 4608 bytes");

// Extract 12-bit field g (0..7) from 96-bit stream (sm0, sm1, sm2).
template <int G>
__device__ __forceinline__ uint32_t extract_sm12(uint32_t sm0, uint32_t sm1, uint32_t sm2) {
    if constexpr (G == 0) return sm0 & 0xFFFu;
    if constexpr (G == 1) return (sm0 >> 12) & 0xFFFu;
    if constexpr (G == 2) return (sm0 >> 24) | ((sm1 & 0xFu) << 8);
    if constexpr (G == 3) return (sm1 >> 4) & 0xFFFu;
    if constexpr (G == 4) return (sm1 >> 16) & 0xFFFu;
    if constexpr (G == 5) return (sm1 >> 28) | ((sm2 & 0xFFu) << 4);
    if constexpr (G == 6) return (sm2 >> 8) & 0xFFFu;
    if constexpr (G == 7) return (sm2 >> 20) & 0xFFFu;
}

__device__ __forceinline__ uint32_t extract_sm12_dyn(int g, uint32_t sm0, uint32_t sm1, uint32_t sm2) {
    switch (g) {
        case 0: return sm0 & 0xFFFu;
        case 1: return (sm0 >> 12) & 0xFFFu;
        case 2: return (sm0 >> 24) | ((sm1 & 0xFu) << 8);
        case 3: return (sm1 >> 4) & 0xFFFu;
        case 4: return (sm1 >> 16) & 0xFFFu;
        case 5: return (sm1 >> 28) | ((sm2 & 0xFFu) << 4);
        case 6: return (sm2 >> 8) & 0xFFFu;
        default: return (sm2 >> 20) & 0xFFFu;
    }
}

// The repacker interleaves each group of eight nibbles as 0246|1357.
// Each shift now produces two adjacent values without lane permutations.
__device__ __forceinline__ fp16x2 unpack_qpair(uint32_t w, int shift) {
    uint32_t bits = ((w >> shift) & 0x000F000Fu) | 0x64006400u;
    fp16x2 h = __builtin_bit_cast(fp16x2, bits);
    return h - fp16x2{(_Float16)1024.0f, (_Float16)1024.0f};
}

// One binary16 ULP at 1024 equals one. At 64 it equals 1/16.
// A complete prompt tile can therefore read bits 4..7 of each byte
// with a mask and bias 64. This shares a shift with the lower pairs.
// Shorter tiles retain the original instruction sequence.
template<bool Paired=false>
__device__ __forceinline__ fp16x8 dequant_dword_f16x8(uint32_t w, fp16x2 d_h2, fp16x2 neg_m_h2) {
    constexpr fp16x2 k1024 = {1024,1024};
    constexpr fp16x2 k64 = {64,64};
    const uint32_t upper = w >> 8;
    fp16x2 q01 = __builtin_bit_cast(fp16x2,(w & 0x000f000fu) | 0x64006400u) - k1024;
    fp16x2 q45 = __builtin_bit_cast(fp16x2,(upper & 0x000f000fu) | 0x64006400u) - k1024;
    fp16x2 q23,q67;
    if constexpr (Paired) {
        q23 = __builtin_bit_cast(fp16x2,(w & 0x00f000f0u) | 0x54005400u) - k64;
        q67 = __builtin_bit_cast(fp16x2,(upper & 0x00f000f0u) | 0x54005400u) - k64;
    } else {
        q23 = __builtin_bit_cast(fp16x2,((w >> 4) & 0x000f000fu) | 0x64006400u) - k1024;
        q67 = __builtin_bit_cast(fp16x2,((w >> 12) & 0x000f000fu) | 0x64006400u) - k1024;
    }
    fp16x2 v01 = q01 * d_h2 + neg_m_h2;
    fp16x2 v23 = q23 * d_h2 + neg_m_h2;
    fp16x2 v45 = q45 * d_h2 + neg_m_h2;
    fp16x2 v67 = q67 * d_h2 + neg_m_h2;
    return fp16x8{v01[0],v01[1],v23[0],v23[1],v45[0],v45[1],v67[0],v67[1]};
}

template<bool Paired=false>
__device__ __forceinline__ fp16x16 dequant_q4k_16_fast(uint32_t w0, uint32_t w1, fp16x2 d_h2, fp16x2 neg_m_h2) {
    fp16x8 lo = dequant_dword_f16x8<Paired>(w0, d_h2, neg_m_h2);
    fp16x8 hi = dequant_dword_f16x8<Paired>(w1, d_h2, neg_m_h2);
    fp16x16 out;
    #pragma unroll
    for (int i = 0; i < 8; ++i) {
        out[i]     = lo[i];
        out[i + 8] = hi[i];
    }
    return out;
}

// ============================================================================
// 1. Load-time GPU Repacker: Raw GGML BlockQ4K [N, K/256] -> Q4KTile [N/32, K/256]
// ============================================================================
__global__ void kernel_repack_q4k_n32_k256(
    const BlockQ4K* __restrict__ src,
    Q4KTile*        __restrict__ dst,
    int N, int nb_k) {
    const int nb   = blockIdx.x;
    const int kb   = blockIdx.y;
    const int lane = threadIdx.x; // 0..31
    const int row  = nb * 32 + lane;

    Q4KTile* tile = dst + (int64_t)nb * nb_k + kb;
    if (row >= N) {
        tile->dm[lane] = 0;
        tile->sm[0][lane] = 0; tile->sm[1][lane] = 0; tile->sm[2][lane] = 0;
        for (int g = 0; g < 8; ++g)
            for (int j = 0; j < 4; ++j)
                tile->q[g][lane][j] = 0;
        return;
    }

    const BlockQ4K* b = src + (int64_t)row * nb_k + kb;
    tile->dm[lane] = (uint32_t)b->d | ((uint32_t)b->dmin << 16);

    uint32_t f[8];
    #pragma unroll
    for (int g = 0; g < 8; ++g) {
        uint32_t s, m;
        if (g < 4) {
            s = b->scales[g] & 63u;
            m = b->scales[g + 4] & 63u;
        } else {
            s = (b->scales[g + 4] & 15u) | ((b->scales[g - 4] >> 6) << 4);
            m = (b->scales[g + 4] >> 4)  | ((b->scales[g]     >> 6) << 4);
        }
        f[g] = s | (m << 6);
    }
    tile->sm[0][lane] = f[0] | (f[1] << 12) | ((f[2] & 0xFFu) << 24);
    tile->sm[1][lane] = (f[2] >> 8) | (f[3] << 4) | (f[4] << 16) | ((f[5] & 0xFu) << 28);
    tile->sm[2][lane] = (f[5] >> 4) | (f[6] << 8) | (f[7] << 20);

    #pragma unroll
    for (int g = 0; g < 8; ++g) {
        const uint8_t* qs_g = b->qs + (g >> 1) * 32;
        const int shift = 4 * (g & 1);
        #pragma unroll
        for (int j = 0; j < 4; ++j) {
            uint32_t packed = 0;
            #pragma unroll
            for (int u = 0; u < 8; ++u) {
                uint32_t qv = (qs_g[j * 8 + u] >> shift) & 15u;
                packed |= (qv << (4 * ((u >> 1) + (u & 1)*4)));
            }
            tile->q[g][lane][j] = packed;
        }
    }
}

inline void launch_repack_q4k(const BlockQ4K* d_src, Q4KTile* d_dst, int N, int K, hipStream_t stream = 0) {
    kernel_repack_q4k_n32_k256<<<dim3((N + 31) / 32, K / 256), dim3(32), 0, stream>>>(d_src, d_dst, N, K / 256);
}

// ============================================================================
// 2. Raw BlockQ4K Embedding Lookup + Optional Parameter-Free RMSNorm
// ============================================================================
template <bool APPLY_RMS_NORM, typename OutT = __half>
__global__ void kernel_embed_q4k(
    const BlockQ4K* __restrict__ table,
    const int32_t*  __restrict__ token_ids,
    OutT*           __restrict__ out_buf,
    int K, float eps) {
    int tok_idx = blockIdx.x;
    int tid     = threadIdx.x; // 0..255
    int nb_k    = K / 256;
    int32_t id  = token_ids[tok_idx];
    const BlockQ4K* row = table + (int64_t)id * nb_k;
    OutT* dst = out_buf + (int64_t)tok_idx * K;

    __shared__ float s_sum[8];
    float local_sq = 0.0f;
    float vals[28];

    for (int k_blk = 0; k_blk < nb_k; ++k_blk) {
        const BlockQ4K* b = row + k_blk;
        float d    = __half2float(__builtin_bit_cast(__half, b->d));
        float dmin = __half2float(__builtin_bit_cast(__half, b->dmin));

        int chunk = tid >> 6;
        int in_c  = tid & 63;
        int is_hi = in_c >> 5;
        int l     = in_c & 31;
        int sb    = chunk * 2 + is_hi;

        uint8_t sc, m;
        if (sb < 4) {
            sc = b->scales[sb] & 63;
            m  = b->scales[sb + 4] & 63;
        } else {
            sc = (b->scales[sb + 4] & 0xF) | ((b->scales[sb - 4] >> 6) << 4);
            m  = (b->scales[sb + 4] >> 4)  | ((b->scales[sb]     >> 6) << 4);
        }
        uint8_t qbyte = b->qs[chunk * 32 + l];
        uint8_t qval  = is_hi ? (qbyte >> 4) : (qbyte & 0xF);
        float val = (d * float(sc)) * float(qval) - (dmin * float(m));
        vals[k_blk] = val;
        if constexpr (APPLY_RMS_NORM) {
            local_sq += val * val;
        } else {
            if constexpr (sizeof(OutT) == 2) dst[k_blk * 256 + tid] = __float2half(val);
            else                             dst[k_blk * 256 + tid] = val;
        }
    }

    if constexpr (APPLY_RMS_NORM) {
        for (int off = 16; off > 0; off >>= 1) local_sq += __shfl_xor(local_sq, off);
        if ((tid & 31) == 0) s_sum[tid >> 5] = local_sq;
        __syncthreads();
        float total = 0.0f;
        #pragma unroll
        for (int w = 0; w < 8; ++w) total += s_sum[w];
        float inv_rms = rsqrtf(total / float(K) + eps);
        for (int k_blk = 0; k_blk < nb_k; ++k_blk) {
            float v = vals[k_blk] * inv_rms;
            if constexpr (sizeof(OutT) == 2) dst[k_blk * 256 + tid] = __float2half(v);
            else                             dst[k_blk * 256 + tid] = v;
        }
    }
}

__global__ void kernel_compute_xsum(const __half* __restrict__ X, float* __restrict__ x_sum, int M, int K) {
    int n_groups = K >> 5;
    int g_idx = blockIdx.x * blockDim.x + threadIdx.x;
    int m = blockIdx.y;
    if (g_idx >= n_groups) return;
    const __half* ptr = X + (int64_t)m * K + g_idx * 32;
    float s = 0.0f;
    #pragma unroll
    for (int i = 0; i < 32; ++i) s += __half2float(ptr[i]);
    x_sum[(int64_t)m * n_groups + g_idx] = s;
}

// ============================================================================
// 3. Astra 6.3 M=1 Wave32 GEMV on Q4K_N32_K256
//    Uses adjacent weight pairs for native FP16 dot products.
// ============================================================================
__device__ __forceinline__ float dot_dword_fdot2(uint32_t w, const fp16x8& xv) {
    fp16x2 x01 = {xv[0], xv[1]};
    fp16x2 x23 = {xv[2], xv[3]};
    fp16x2 x45 = {xv[4], xv[5]};
    fp16x2 x67 = {xv[6], xv[7]};
    float d0 = 0.0f, d1 = 0.0f;
    d0 = __builtin_amdgcn_fdot2(unpack_qpair(w, 0),  x01, d0, false);
    d1 = __builtin_amdgcn_fdot2(unpack_qpair(w, 4),  x23, d1, false);
    d0 = __builtin_amdgcn_fdot2(unpack_qpair(w, 8),  x45, d0, false);
    d1 = __builtin_amdgcn_fdot2(unpack_qpair(w, 12), x67, d1, false);
    return d0 + d1;
}

template <bool USE_XSUM, bool WRITE_PARTIAL, typename OutT>
__global__ __launch_bounds__(128)
void kernel_q4k_gemv_n32_k256(
    const Q4KTile* __restrict__ W,
    const __half*  __restrict__ X,
    const float*   __restrict__ x_sum,
    OutT*          __restrict__ Y,
    float*         __restrict__ partials,
    int N, int nb_k, int splits) {
    const int wave   = threadIdx.x >> 5;
    const int lane   = threadIdx.x & 31;
    const int nb     = blockIdx.x * 4 + wave;
    const int n      = nb * 32 + lane;
    if (n >= N) return;

    const int split  = blockIdx.y;
    const int kb_beg = (split * nb_k) / splits;
    const int kb_end = ((split + 1) * nb_k) / splits;

    const Q4KTile* tile_base = W + (int64_t)nb * nb_k;
    const uint4* X8 = reinterpret_cast<const uint4*>(X);

    float acc0 = 0.0f, acc1 = 0.0f;

    for (int kb = kb_beg; kb < kb_end; ++kb) {
        const Q4KTile* tile = tile_base + kb;
        fp16x2 dm_h2 = __builtin_bit_cast(fp16x2, tile->dm[lane]);
        float d    = float(dm_h2[0]);
        float dmin = float(dm_h2[1]);
        uint32_t sm0 = tile->sm[0][lane];
        uint32_t sm1 = tile->sm[1][lane];
        uint32_t sm2 = tile->sm[2][lane];
        const uint4* x_kb = X8 + kb * 32;

        auto process_group = [&]<int G>() {
            uint32_t f12 = extract_sm12<G>(sm0, sm1, sm2);
            float d_g = d    * float(f12 & 63u);
            float m_g = dmin * float(f12 >> 6);

            uint32_t q0 = tile->q[G][lane][0];
            uint32_t q1 = tile->q[G][lane][1];
            uint32_t q2 = tile->q[G][lane][2];
            uint32_t q3 = tile->q[G][lane][3];

            fp16x8 xv0 = __builtin_bit_cast(fp16x8, x_kb[G * 4 + 0]);
            fp16x8 xv1 = __builtin_bit_cast(fp16x8, x_kb[G * 4 + 1]);
            fp16x8 xv2 = __builtin_bit_cast(fp16x8, x_kb[G * 4 + 2]);
            fp16x8 xv3 = __builtin_bit_cast(fp16x8, x_kb[G * 4 + 3]);

            float sx;
            if constexpr (USE_XSUM) {
                sx = x_sum[kb * 8 + G];
            } else {
                sx = 0.0f;
                #pragma unroll
                for (int i = 0; i < 8; ++i)
                    sx += float(xv0[i]) + float(xv1[i]) + float(xv2[i]) + float(xv3[i]);
            }

            float dot = dot_dword_fdot2(q0, xv0) + dot_dword_fdot2(q1, xv1)
                      + dot_dword_fdot2(q2, xv2) + dot_dword_fdot2(q3, xv3);

            if constexpr ((G & 1) == 0) acc0 = fmaf(d_g, dot, fmaf(-m_g, sx, acc0));
            else                        acc1 = fmaf(d_g, dot, fmaf(-m_g, sx, acc1));
        };

        process_group.template operator()<0>();
        process_group.template operator()<1>();
        process_group.template operator()<2>();
        process_group.template operator()<3>();
        process_group.template operator()<4>();
        process_group.template operator()<5>();
        process_group.template operator()<6>();
        process_group.template operator()<7>();
    }

    float total = acc0 + acc1;
    if constexpr (WRITE_PARTIAL) {
        partials[(int64_t)split * N + n] = total;
    } else {
        if constexpr (sizeof(OutT) == 2) Y[n] = __float2half(total);
        else                             Y[n] = total;
    }
}

template <typename OutT>
__global__ void kernel_reduce_splitk(
    const float* __restrict__ partials, OutT* __restrict__ Y, int N, int splits) {
    int n = blockIdx.x * blockDim.x + threadIdx.x;
    if (n >= N) return;
    float s = 0.0f;
    for (int k = 0; k < splits; ++k) s += partials[(int64_t)k * N + n];
    if constexpr (sizeof(OutT) == 2) Y[n] = __float2half(s);
    else                             Y[n] = s;
}

template <int WAVES_PER_WG, bool USE_XSUM, typename OutT>
__global__ __launch_bounds__(WAVES_PER_WG * 32)
void kernel_q4k_gemv_n32_intra_splitk(
    const Q4KTile* __restrict__ W,
    const __half*  __restrict__ X,
    const float*   __restrict__ x_sum,
    OutT*          __restrict__ Y,
    int N, int nb_k) {
    const int nb   = blockIdx.x;
    const int wave = threadIdx.x >> 5;
    const int lane = threadIdx.x & 31;
    const int n    = nb * 32 + lane;
    if (n >= N) return;

    const Q4KTile* tile_base = W + (int64_t)nb * nb_k;
    const uint4* X8 = reinterpret_cast<const uint4*>(X);

    float acc0 = 0.0f, acc1 = 0.0f;
    for (int kb = wave; kb < nb_k; kb += WAVES_PER_WG) {
        const Q4KTile* tile = tile_base + kb;
        fp16x2 dm_h2 = __builtin_bit_cast(fp16x2, tile->dm[lane]);
        float d    = float(dm_h2[0]);
        float dmin = float(dm_h2[1]);
        uint32_t sm0 = tile->sm[0][lane];
        uint32_t sm1 = tile->sm[1][lane];
        uint32_t sm2 = tile->sm[2][lane];
        const uint4* x_kb = X8 + kb * 32;

        auto process_group = [&]<int G>() {
            uint32_t f12 = extract_sm12<G>(sm0, sm1, sm2);
            float d_g = d    * float(f12 & 63u);
            float m_g = dmin * float(f12 >> 6);

            uint32_t q0 = tile->q[G][lane][0];
            uint32_t q1 = tile->q[G][lane][1];
            uint32_t q2 = tile->q[G][lane][2];
            uint32_t q3 = tile->q[G][lane][3];

            fp16x8 xv0 = __builtin_bit_cast(fp16x8, x_kb[G * 4 + 0]);
            fp16x8 xv1 = __builtin_bit_cast(fp16x8, x_kb[G * 4 + 1]);
            fp16x8 xv2 = __builtin_bit_cast(fp16x8, x_kb[G * 4 + 2]);
            fp16x8 xv3 = __builtin_bit_cast(fp16x8, x_kb[G * 4 + 3]);

            float sx;
            if constexpr (USE_XSUM) {
                sx = x_sum[kb * 8 + G];
            } else {
                sx = 0.0f;
                #pragma unroll
                for (int i = 0; i < 8; ++i)
                    sx += float(xv0[i]) + float(xv1[i]) + float(xv2[i]) + float(xv3[i]);
            }

            float dot = dot_dword_fdot2(q0, xv0) + dot_dword_fdot2(q1, xv1)
                      + dot_dword_fdot2(q2, xv2) + dot_dword_fdot2(q3, xv3);

            if constexpr ((G & 1) == 0) acc0 = fmaf(d_g, dot, fmaf(-m_g, sx, acc0));
            else                        acc1 = fmaf(d_g, dot, fmaf(-m_g, sx, acc1));
        };

        process_group.template operator()<0>();
        process_group.template operator()<1>();
        process_group.template operator()<2>();
        process_group.template operator()<3>();
        process_group.template operator()<4>();
        process_group.template operator()<5>();
        process_group.template operator()<6>();
        process_group.template operator()<7>();
    }

    __shared__ float s_part[WAVES_PER_WG][32];
    s_part[wave][lane] = acc0 + acc1;
    __syncthreads();
    if (wave == 0) {
        float sum = s_part[0][lane];
        #pragma unroll
        for (int w = 1; w < WAVES_PER_WG; ++w) sum += s_part[w][lane];
        if constexpr (sizeof(OutT) == 2) Y[n] = __float2half(sum);
        else                             Y[n] = sum;
    }
}

// Hybrid Inter+Intra Split-K M=1 GEMV: splits nb_k across blockIdx.y (for small N like 6656 -> 208*3=624 WGs = 13*48 WGPs!)
// AND across WAVES_PER_WG waves within each WG (e.g. 2 waves -> 78/3/2 = 13 exact tiles/wave, zero imbalance!).
template <int WAVES_PER_WG, bool USE_XSUM>
__global__ __launch_bounds__(WAVES_PER_WG * 32)
void kernel_q4k_gemv_n32_split_intra(
    const Q4KTile* __restrict__ W,
    const __half*  __restrict__ X,
    const float*   __restrict__ x_sum,
    float*         __restrict__ partials,
    int N, int nb_k, int splits) {
    const int nb     = blockIdx.x;
    const int split  = blockIdx.y;
    const int wave   = threadIdx.x >> 5;
    const int lane   = threadIdx.x & 31;
    const int n      = nb * 32 + lane;
    if (n >= N) return;

    const int kb_beg = (split * nb_k) / splits;
    const int kb_end = ((split + 1) * nb_k) / splits;

    const Q4KTile* tile_base = W + (int64_t)nb * nb_k;
    const uint4* X8 = reinterpret_cast<const uint4*>(X);

    float acc0 = 0.0f, acc1 = 0.0f;
    for (int kb = kb_beg + wave; kb < kb_end; kb += WAVES_PER_WG) {
        const Q4KTile* tile = tile_base + kb;
        fp16x2 dm_h2 = __builtin_bit_cast(fp16x2, tile->dm[lane]);
        float d    = float(dm_h2[0]);
        float dmin = float(dm_h2[1]);
        uint32_t sm0 = tile->sm[0][lane];
        uint32_t sm1 = tile->sm[1][lane];
        uint32_t sm2 = tile->sm[2][lane];
        const uint4* x_kb = X8 + kb * 32;

        auto process_group = [&]<int G>() {
            uint32_t f12 = extract_sm12<G>(sm0, sm1, sm2);
            float d_g = d    * float(f12 & 63u);
            float m_g = dmin * float(f12 >> 6);
            uint32_t q0 = tile->q[G][lane][0];
            uint32_t q1 = tile->q[G][lane][1];
            uint32_t q2 = tile->q[G][lane][2];
            uint32_t q3 = tile->q[G][lane][3];
            fp16x8 xv0 = __builtin_bit_cast(fp16x8, x_kb[G * 4 + 0]);
            fp16x8 xv1 = __builtin_bit_cast(fp16x8, x_kb[G * 4 + 1]);
            fp16x8 xv2 = __builtin_bit_cast(fp16x8, x_kb[G * 4 + 2]);
            fp16x8 xv3 = __builtin_bit_cast(fp16x8, x_kb[G * 4 + 3]);
            float sx;
            if constexpr (USE_XSUM) {
                sx = x_sum[kb * 8 + G];
            } else {
                sx = 0.0f;
                #pragma unroll
                for (int i = 0; i < 8; ++i)
                    sx += float(xv0[i]) + float(xv1[i]) + float(xv2[i]) + float(xv3[i]);
            }
            float dot = dot_dword_fdot2(q0, xv0) + dot_dword_fdot2(q1, xv1)
                      + dot_dword_fdot2(q2, xv2) + dot_dword_fdot2(q3, xv3);
            if constexpr ((G & 1) == 0) acc0 = fmaf(d_g, dot, fmaf(-m_g, sx, acc0));
            else                        acc1 = fmaf(d_g, dot, fmaf(-m_g, sx, acc1));
        };
        process_group.template operator()<0>();
        process_group.template operator()<1>();
        process_group.template operator()<2>();
        process_group.template operator()<3>();
        process_group.template operator()<4>();
        process_group.template operator()<5>();
        process_group.template operator()<6>();
        process_group.template operator()<7>();
    }

    if constexpr (WAVES_PER_WG == 1) {
        partials[(int64_t)split * N + n] = acc0 + acc1;
    } else {
        __shared__ float s_part[WAVES_PER_WG][32];
        s_part[wave][lane] = acc0 + acc1;
        __syncthreads();
        if (wave == 0) {
            float sum = s_part[0][lane];
            #pragma unroll
            for (int w = 1; w < WAVES_PER_WG; ++w) sum += s_part[w][lane];
            partials[(int64_t)split * N + n] = sum;
        }
    }
}

// Fused M=1 Two-Pass FFN Gate+Up + SwiGLU + x_sum!
// Eliminates 52 kernel launches + 52 GPU barriers + 100% of intermediate 39936-elem Gate+Up VRAM traffic!
// Runs Gate pass THEN Up pass sequentially so VGPR footprint is IDENTICAL to `intra-4w` (full ~875 GB/s GDDR6!)
// while X (13 KB) stays 100% resident in L1 cache across both passes!
// Grid = n_ff / 32 (624 WGs = exact 13 * 48 WGPs on RX 7900 XTX!).
template <int WAVES_PER_WG, bool USE_XSUM>
__global__ __launch_bounds__(WAVES_PER_WG * 32)
void kernel_q4k_m1_ffn_gate_up_swiglu(
    const Q4KTile* __restrict__ W_gate,
    const Q4KTile* __restrict__ W_up,
    const __half*  __restrict__ X,
    const float*   __restrict__ x_sum_in,
    __half*        __restrict__ act_out,
    float*         __restrict__ x_sum_out,
    int n_ff, int nb_k) {
    const int nb   = blockIdx.x;
    const int wave = threadIdx.x >> 5;
    const int lane = threadIdx.x & 31;
    const int n    = nb * 32 + lane;
    if (n >= n_ff) return;

    const uint4* X8 = reinterpret_cast<const uint4*>(X);

    auto run_half = [&](const Q4KTile* base_w) -> float {
        float acc0 = 0.0f, acc1 = 0.0f;
        for (int kb = wave; kb < nb_k; kb += WAVES_PER_WG) {
            const Q4KTile* tile = base_w + kb;
            fp16x2 dm_h2 = __builtin_bit_cast(fp16x2, tile->dm[lane]);
            float d    = float(dm_h2[0]);
            float dmin = float(dm_h2[1]);
            uint32_t sm0 = tile->sm[0][lane];
            uint32_t sm1 = tile->sm[1][lane];
            uint32_t sm2 = tile->sm[2][lane];
            const uint4* x_kb = X8 + kb * 32;

            auto proc = [&]<int G>() {
                uint32_t f12 = extract_sm12<G>(sm0, sm1, sm2);
                float d_g = d    * float(f12 & 63u);
                float m_g = dmin * float(f12 >> 6);
                uint32_t q0 = tile->q[G][lane][0];
                uint32_t q1 = tile->q[G][lane][1];
                uint32_t q2 = tile->q[G][lane][2];
                uint32_t q3 = tile->q[G][lane][3];
                fp16x8 xv0 = __builtin_bit_cast(fp16x8, x_kb[G * 4 + 0]);
                fp16x8 xv1 = __builtin_bit_cast(fp16x8, x_kb[G * 4 + 1]);
                fp16x8 xv2 = __builtin_bit_cast(fp16x8, x_kb[G * 4 + 2]);
                fp16x8 xv3 = __builtin_bit_cast(fp16x8, x_kb[G * 4 + 3]);
                float sx;
                if constexpr (USE_XSUM) {
                    sx = x_sum_in[kb * 8 + G];
                } else {
                    sx = 0.0f;
                    #pragma unroll
                    for (int i = 0; i < 8; ++i)
                        sx += float(xv0[i]) + float(xv1[i]) + float(xv2[i]) + float(xv3[i]);
                }
                float dot = dot_dword_fdot2(q0, xv0) + dot_dword_fdot2(q1, xv1)
                          + dot_dword_fdot2(q2, xv2) + dot_dword_fdot2(q3, xv3);
                if constexpr ((G & 1) == 0) acc0 = fmaf(d_g, dot, fmaf(-m_g, sx, acc0));
                else                        acc1 = fmaf(d_g, dot, fmaf(-m_g, sx, acc1));
            };
            proc.template operator()<0>();
            proc.template operator()<1>();
            proc.template operator()<2>();
            proc.template operator()<3>();
            proc.template operator()<4>();
            proc.template operator()<5>();
            proc.template operator()<6>();
            proc.template operator()<7>();
        }
        return acc0 + acc1;
    };

    float acc_g = run_half(W_gate + (int64_t)nb * nb_k);
    float acc_u = run_half(W_up   + (int64_t)nb * nb_k);

    __shared__ float s_g[WAVES_PER_WG][32];
    __shared__ float s_u[WAVES_PER_WG][32];
    s_g[wave][lane] = acc_g;
    s_u[wave][lane] = acc_u;
    __syncthreads();
    if (wave == 0) {
        float g = s_g[0][lane], u = s_u[0][lane];
        #pragma unroll
        for (int w = 1; w < WAVES_PER_WG; ++w) { g += s_g[w][lane]; u += s_u[w][lane]; }
        float silu_g = g / (1.0f + expf(-g));
        __half ah = __float2half(silu_g * u);
        act_out[n] = ah;
        if (x_sum_out) {
            float gs = __half2float(ah);
            for (int off = 16; off > 0; off >>= 1) gs += __shfl_xor(gs, off);
            if (lane == 0) x_sum_out[nb] = gs;
        }
    }
}

// The last workgroup performs both normalizations after a ticket barrier.
struct FusedAddNormArgs {
    float*       sub_out_f32;
    uint32_t*    sync_cnt;
    const float* before;
    const float* w_post;
    const float* w_next;
    float*       hidden_out;
    __half*      next_out;
    float*       x_sum_out;
    float        eps_post;
    float        eps_next;
};

// ============================================================================
// 3b. Experimental fused M=1 GEMV, residual, normalization and group sums.
// Keep the same FP32 reduction order as kernel_add_and_norm_m1_vec.
// ============================================================================
template <int WAVES_PER_WG, bool USE_XSUM>
__global__ __launch_bounds__(WAVES_PER_WG * 32)
void kernel_q4k_m1_gemv_add_norm(
    const Q4KTile*          __restrict__ W,
    const __half*           __restrict__ X,
    const float*            __restrict__ x_sum_in,
    const FusedAddNormArgs* __restrict__ args,
    int N, int nb_k) {
    const int nb   = blockIdx.x;
    const int wave = threadIdx.x >> 5;
    const int lane = threadIdx.x & 31;
    const int n    = nb * 32 + lane;

    const Q4KTile* tile_base = W + (int64_t)nb * nb_k;
    const uint4* X8 = reinterpret_cast<const uint4*>(X);

    float acc0 = 0.0f, acc1 = 0.0f;
    if (n < N) {
        for (int kb = wave; kb < nb_k; kb += WAVES_PER_WG) {
            const Q4KTile* tile = tile_base + kb;
            fp16x2 dm_h2 = __builtin_bit_cast(fp16x2, tile->dm[lane]);
            float d    = float(dm_h2[0]);
            float dmin = float(dm_h2[1]);
            uint32_t sm0 = tile->sm[0][lane];
            uint32_t sm1 = tile->sm[1][lane];
            uint32_t sm2 = tile->sm[2][lane];
            const uint4* x_kb = X8 + kb * 32;

            auto proc = [&]<int G>() {
                uint32_t f12 = extract_sm12<G>(sm0, sm1, sm2);
                float d_g = d    * float(f12 & 63u);
                float m_g = dmin * float(f12 >> 6);
                uint32_t q0 = tile->q[G][lane][0];
                uint32_t q1 = tile->q[G][lane][1];
                uint32_t q2 = tile->q[G][lane][2];
                uint32_t q3 = tile->q[G][lane][3];
                fp16x8 xv0 = __builtin_bit_cast(fp16x8, x_kb[G * 4 + 0]);
                fp16x8 xv1 = __builtin_bit_cast(fp16x8, x_kb[G * 4 + 1]);
                fp16x8 xv2 = __builtin_bit_cast(fp16x8, x_kb[G * 4 + 2]);
                fp16x8 xv3 = __builtin_bit_cast(fp16x8, x_kb[G * 4 + 3]);
                float sx;
                if constexpr (USE_XSUM) {
                    sx = x_sum_in[kb * 8 + G];
                } else {
                    sx = 0.0f;
                    #pragma unroll
                    for (int i = 0; i < 8; ++i)
                        sx += float(xv0[i]) + float(xv1[i]) + float(xv2[i]) + float(xv3[i]);
                }
                float dot = dot_dword_fdot2(q0, xv0) + dot_dword_fdot2(q1, xv1)
                          + dot_dword_fdot2(q2, xv2) + dot_dword_fdot2(q3, xv3);
                if constexpr ((G & 1) == 0) acc0 = fmaf(d_g, dot, fmaf(-m_g, sx, acc0));
                else                        acc1 = fmaf(d_g, dot, fmaf(-m_g, sx, acc1));
            };
            proc.template operator()<0>();
            proc.template operator()<1>();
            proc.template operator()<2>();
            proc.template operator()<3>();
            proc.template operator()<4>();
            proc.template operator()<5>();
            proc.template operator()<6>();
            proc.template operator()<7>();
        }
    }

    __shared__ float s_part[WAVES_PER_WG][32];
    __shared__ int   s_is_last;
    s_part[wave][lane] = acc0 + acc1;
    __syncthreads();

    if (wave == 0) {
        float sum = s_part[0][lane];
        #pragma unroll
        for (int w = 1; w < WAVES_PER_WG; ++w) sum += s_part[w][lane];
        float hf = (n < N) ? __half2float(__float2half(sum)) : 0.0f;
        if (n < N) {
            __hip_atomic_store(&args->sub_out_f32[n], hf, __ATOMIC_RELAXED, __HIP_MEMORY_SCOPE_AGENT);
        }
        __threadfence();
        if (lane == 0) {
            uint32_t done = __hip_atomic_fetch_add(args->sync_cnt, 1u, __ATOMIC_ACQ_REL, __HIP_MEMORY_SCOPE_AGENT) + 1u;
            s_is_last = (done == gridDim.x) ? 1 : 0;
        }
    }
    __syncthreads();
    if (!s_is_last) return;

    // Match the vectorized reference. There are 32 logical waves of
    // four-element lanes, even when the GEMV has a narrower workgroup.
    // Reducing the squares per GEMV block changes FP16 rounding at the
    // next layer. Keep the two-pass order of the standalone kernel.
    constexpr int parts=32;
    __shared__ float s_wave[parts];
    if (wave==0 && lane==0)
        __hip_atomic_store(args->sync_cnt,0u,__ATOMIC_RELAXED,__HIP_MEMORY_SCOPE_AGENT);
    const auto* before=reinterpret_cast<const float4*>(args->before);
    const auto* post=reinterpret_cast<const float4*>(args->w_post);
    const auto* next=reinterpret_cast<const float4*>(args->w_next);
    auto* hidden=reinterpret_cast<float4*>(args->hidden_out);
    auto* output=reinterpret_cast<uint2*>(args->next_out);
    auto normalize=[&]<bool residual>(float factor,float eps) {
        for(int part=wave;part<parts;part+=WAVES_PER_WG) {
            float sq=0;
            for (int i=part*32+lane;i<N/4;i+=1024) {
                auto value=[&](int d) {
                    return __hip_atomic_load(&args->sub_out_f32[i*4+d],__ATOMIC_RELAXED,__HIP_MEMORY_SCOPE_AGENT);
                };
                float4 x=make_float4(value(0),value(1),value(2),value(3));
                if constexpr (residual) {
                    const float4 b=before[i], w=post[i];
                    x.x=b.x+(x.x*factor)*w.x;
                    x.y=b.y+(x.y*factor)*w.y;
                    x.z=b.z+(x.z*factor)*w.z;
                    x.w=b.w+(x.w*factor)*w.w;
                    hidden[i]=x;
                }
                sq+=x.x*x.x+x.y*x.y+x.z*x.z+x.w*x.w;
            }
            for (int off=16;off>0;off>>=1) sq+=__shfl_xor(sq,off);
            if (!lane) s_wave[part]=sq;
        }
        __syncthreads();
        float total=0;
        #pragma unroll
        for (int i=0;i<parts;++i) total+=s_wave[i];
        const float result=rsqrtf(total/float(N)+eps);
        __syncthreads();
        return result;
    };
    const float r=normalize.template operator()<false>(1.f,args->eps_post);
    const float s=normalize.template operator()<true>(r,args->eps_next);
    for (int base=wave*32;base<N/4;base+=WAVES_PER_WG*32) {
        const int i=base+lane;
        float sum=0;
        if (i<N/4) {
            const float4 h=hidden[i], w=next ? next[i] : make_float4(1,1,1,1);
            using Pack=_Float16 __attribute__((ext_vector_type(4)));
            Pack y={(_Float16)(h.x*s*w.x),(_Float16)(h.y*s*w.y),
                      (_Float16)(h.z*s*w.z),(_Float16)(h.w*s*w.w)};
            output[i]=__builtin_bit_cast(uint2,y);
            sum=float(y[0])+float(y[1])+float(y[2])+float(y[3]);
        }
        if (args->x_sum_out) {
            sum+=__shfl_xor(sum,4);
            sum+=__shfl_xor(sum,2);
            sum+=__shfl_xor(sum,1);
            if ((i&7)==0 && i<N/4) args->x_sum_out[i>>3]=sum;
        }
    }
}

// ============================================================================
// 4. Multi-Row Wave32 GEMV for M = 2..7 (FP32 sum_x for full precision!)
// ============================================================================
template <int M_ROWS, int WAVES_PER_WG, typename OutT>
__global__ __launch_bounds__(WAVES_PER_WG * 32)
void kernel_q4k_gemv_multirow(
    const Q4KTile* __restrict__ W,
    const __half*  __restrict__ X,
    OutT*          __restrict__ Y,
    int N, int K) {
    const int nb_k = K / 256;
    const int nb   = blockIdx.x;
    const int wave = threadIdx.x >> 5;
    const int lane = threadIdx.x & 31;
    const int n    = nb * 32 + lane;
    if (n >= N) return;

    const Q4KTile* tile_base = W + (int64_t)nb * nb_k;
    float acc[M_ROWS];
    #pragma unroll
    for (int m = 0; m < M_ROWS; ++m) acc[m] = 0.0f;

    for (int kb = wave; kb < nb_k; kb += WAVES_PER_WG) {
        const Q4KTile* tile = tile_base + kb;
        fp16x2 dm_h2 = __builtin_bit_cast(fp16x2, tile->dm[lane]);
        float d    = float(dm_h2[0]);
        float dmin = float(dm_h2[1]);
        uint32_t sm0 = tile->sm[0][lane];
        uint32_t sm1 = tile->sm[1][lane];
        uint32_t sm2 = tile->sm[2][lane];

        #pragma unroll
        for (int g = 0; g < 8; ++g) {
            uint32_t f12 = extract_sm12_dyn(g, sm0, sm1, sm2);
            float d_g = d    * float(f12 & 63u);
            float m_g = dmin * float(f12 >> 6);
            uint32_t q0 = tile->q[g][lane][0];
            uint32_t q1 = tile->q[g][lane][1];
            uint32_t q2 = tile->q[g][lane][2];
            uint32_t q3 = tile->q[g][lane][3];

            #pragma unroll
            for (int m = 0; m < M_ROWS; ++m) {
                const uint4* xg = reinterpret_cast<const uint4*>(X + (int64_t)m * K + kb * 256 + g * 32);
                fp16x8 xv0 = __builtin_bit_cast(fp16x8, xg[0]);
                fp16x8 xv1 = __builtin_bit_cast(fp16x8, xg[1]);
                fp16x8 xv2 = __builtin_bit_cast(fp16x8, xg[2]);
                fp16x8 xv3 = __builtin_bit_cast(fp16x8, xg[3]);
                float sx = 0.0f;
                #pragma unroll
                for (int i = 0; i < 8; ++i)
                    sx += float(xv0[i]) + float(xv1[i]) + float(xv2[i]) + float(xv3[i]);
                float dot = dot_dword_fdot2(q0, xv0) + dot_dword_fdot2(q1, xv1)
                          + dot_dword_fdot2(q2, xv2) + dot_dword_fdot2(q3, xv3);
                acc[m] = fmaf(d_g, dot, fmaf(-m_g, sx, acc[m]));
            }
        }
    }

    __shared__ float s_part[WAVES_PER_WG][M_ROWS][32];
    #pragma unroll
    for (int m = 0; m < M_ROWS; ++m) s_part[wave][m][lane] = acc[m];
    __syncthreads();
    if (wave == 0) {
        #pragma unroll
        for (int m = 0; m < M_ROWS; ++m) {
            float sum = s_part[0][m][lane];
            #pragma unroll
            for (int w = 1; w < WAVES_PER_WG; ++w) sum += s_part[w][m][lane];
            if constexpr (sizeof(OutT) == 2) Y[(int64_t)m * N + n] = __float2half(sum);
            else                             Y[(int64_t)m * N + n] = sum;
        }
    }
}

// Every lane reads and dequantizes a unique channel. Each WMMA input
// needs the same fragment in both halves of the wave. Broadcast packed
// pairs only after decoding, halving the dequantization work. The larger
// prefill tile uses direct loads to leave register space for accumulators.
__device__ __forceinline__ void broadcast_wmma_channels(fp16x16 mine, fp16x16& low, fp16x16& high) {
    using Words = uint32_t __attribute__((ext_vector_type(8)));
    const Words src = __builtin_bit_cast(Words, mine);
    const int col = threadIdx.x & 15;
    Words a, b;
    #pragma unroll
    for (int i=0; i<8; ++i) {
        a[i] = __shfl(src[i], col);
        b[i] = __shfl(src[i], col + 16);
    }
    low = __builtin_bit_cast(fp16x16, a);
    high = __builtin_bit_cast(fp16x16, b);
}

template <int BM, int WAVES_K, typename OutT, bool Full=false, bool Gate=false>
__global__ __launch_bounds__(WAVES_K * 32)
void kernel_q4k_wmma_regB_splitk(
    const Q4KTile* __restrict__ W,
    const __half*  __restrict__ A,
    OutT*          __restrict__ C,
    int M, int N, int K) {
    static_assert(BM == 16 || BM == 32);
    // Paired gate/up projections read one 16-channel stripe from
    // each half of a single packed weight table. The arithmetic order
    // must match independent projections, including the FP16 round.
    static_assert(!Gate || (Full && sizeof(OutT)==2 &&
        ((BM==16 && WAVES_K==4) || (BM==32 && WAVES_K==2))));
    constexpr int WM = BM / 16;
    constexpr bool preload = Full && BM==32 && !Gate;

    const int nb_k = K / 256;
    // Full groups can traverse M first for K=6656. Nearby groups
    // then reuse the same compressed weight tile across several rows.
    constexpr bool row_first=Full && BM==32 && WAVES_K==2;
    const int nb   = row_first ? blockIdx.y : blockIdx.x;
    const int bm0  = (row_first ? blockIdx.x : blockIdx.y) * BM;
    const int wave = threadIdx.x >> 5;
    const int lane = threadIdx.x & 31;
    const int l    = lane & 15;
    const int h    = lane >> 4;

    fp32x8 acc[WM][2];
    #pragma unroll
    for (int wm = 0; wm < WM; ++wm) {
        acc[wm][0] = {0.f,0.f,0.f,0.f,0.f,0.f,0.f,0.f};
        acc[wm][1] = {0.f,0.f,0.f,0.f,0.f,0.f,0.f,0.f};
    }

    const int col = Gate ? (nb&1)*16+l : lane;
    const int tile_n = Gate ? (nb/2+h*(N/32)) : nb;
    const Q4KTile* tile_base = W + int64_t(tile_n)*nb_k;

    for (int kb = wave; kb < nb_k; kb += WAVES_K) {
        const Q4KTile* tile = tile_base + kb;

        uint4 data[8];
        if constexpr(preload) {
            #pragma unroll
            for (int g=0; g<8; ++g)
                __builtin_memcpy(&data[g],tile->q[g][col],sizeof(uint4));
        }
        fp16x2 dm = __builtin_bit_cast(fp16x2, tile->dm[col]);
        float d = float(dm[0]), dmin = float(dm[1]);
        uint32_t sm0 = tile->sm[0][col], sm1 = tile->sm[1][col], sm2 = tile->sm[2][col];

        #pragma unroll
        for (int g = 0; g < 8; ++g) {
            uint32_t f = extract_sm12_dyn(g, sm0, sm1, sm2);
            fp16x2 dh, bh;
            if constexpr(BM==32 || Full) {
                // Scale and minimum are unsigned six-bit integers. At
                // 1024 a binary16 mantissa step is exactly one. Unpack
                // both fields and scale them with one vector multiply.
                uint32_t bits=0x64006400u|(f&63u)|((f&0xfc0u)<<10);
                fp16x2 sm=__builtin_bit_cast(fp16x2,bits)-fp16x2{1024,1024};
                if constexpr(Gate || (Full ? BM==16 : WAVES_K==2)) {
                    fp16x2 s=sm*dm;
                    dh=fp16x2{s[0],s[0]};
                    bh=fp16x2{-s[1],-s[1]};
                } else {
                    _Float16 x=sm[0]*dm[0], y=sm[1]*-dm[1];
                    dh=fp16x2{x,x};
                    bh=fp16x2{y,y};
                }
            } else {
                _Float16 x=(_Float16)(d*float(f&63u)), y=(_Float16)(-dmin*float(f>>6));
                dh=fp16x2{x,x};
                bh=fp16x2{y,y};
            }

            // k_half = 0 (elements 0..15 of group g)
            {
                fp16x16 b_lo, b_hi;
                broadcast_wmma_channels(dequant_q4k_16_fast<Gate>((preload ? data[g].x : tile->q[g][col][0]), (preload ? data[g].y : tile->q[g][col][1]), dh, bh), b_lo, b_hi);

                #pragma unroll
                for (int wm = 0; wm < WM; ++wm) {
                    int gm = bm0 + wm * 16 + l;
                    if constexpr (!Full) if (gm >= M) gm = M - 1;
                    const uint4* au = reinterpret_cast<const uint4*>(A + (Gate ? gm*K : int64_t(gm)*K) + kb * 256 + g * 32);
                    fp16x8 h0 = __builtin_bit_cast(fp16x8, au[0]);
                    fp16x8 h1 = __builtin_bit_cast(fp16x8, au[1]);
                    fp16x16 av;
                    #pragma unroll
                    for (int i = 0; i < 8; ++i) { av[i] = h0[i]; av[i + 8] = h1[i]; }
                    acc[wm][0] = __builtin_amdgcn_wmma_f32_16x16x16_f16_w32(av, b_lo, acc[wm][0]);
                    acc[wm][1] = __builtin_amdgcn_wmma_f32_16x16x16_f16_w32(av, b_hi, acc[wm][1]);
                }
            }
            // k_half = 1 (elements 16..31 of group g)
            {
                fp16x16 b_lo, b_hi;
                broadcast_wmma_channels(dequant_q4k_16_fast<Gate>((preload ? data[g].z : tile->q[g][col][2]), (preload ? data[g].w : tile->q[g][col][3]), dh, bh), b_lo, b_hi);

                #pragma unroll
                for (int wm = 0; wm < WM; ++wm) {
                    int gm = bm0 + wm * 16 + l;
                    if constexpr (!Full) if (gm >= M) gm = M - 1;
                    const uint4* au = reinterpret_cast<const uint4*>(A + (Gate ? gm*K : int64_t(gm)*K) + kb * 256 + g * 32 + 16);
                    fp16x8 h0 = __builtin_bit_cast(fp16x8, au[0]);
                    fp16x8 h1 = __builtin_bit_cast(fp16x8, au[1]);
                    fp16x16 av;
                    #pragma unroll
                    for (int i = 0; i < 8; ++i) { av[i] = h0[i]; av[i + 8] = h1[i]; }
                    acc[wm][0] = __builtin_amdgcn_wmma_f32_16x16x16_f16_w32(av, b_lo, acc[wm][0]);
                    acc[wm][1] = __builtin_amdgcn_wmma_f32_16x16x16_f16_w32(av, b_hi, acc[wm][1]);
                }
            }
        }
    }

    // Keep consecutive lanes consecutive in shared memory. Each wave
    // reduces a disjoint slice in the same FP32 order as the fallback.
    // Reducing each gate and up stripe in the same wave eliminates
    // the intervening 2*M*N FP16 tensor and its extra memory pass.
    if constexpr (Gate) {
        using V=float __attribute__((ext_vector_type(4)));
        if constexpr(BM==32) {
            __shared__ V sm[WAVES_K][WM][2][2][32];
            #pragma unroll
            for(int u=0;u<WM;++u) {
                #pragma unroll
                for(int k=0;k<2;++k) {
                    #pragma unroll
                    for(int j=0;j<2;++j) {
                        V x;
                        #pragma unroll
                        for(int b=0;b<4;++b)x[b]=acc[u][k][j*4+b];
                        sm[wave][u][k][j][lane]=x;
                    }
                }
            }
            __syncthreads();
            #pragma unroll
            for(int i=0;i<WM*2/WAVES_K;++i) {
                int f=i*WAVES_K+wave;
                int t=f%2;
                V s=sm[0][f/2][0][t][lane],v=sm[0][f/2][1][t][lane];
                #pragma unroll
                for(int w=1;w<WAVES_K;++w){
                    s+=sm[w][f/2][0][t][lane];v+=sm[w][f/2][1][t][lane];
                }
                #pragma unroll
                for(int b=0;b<4;++b) {
                    int r=bm0+(f/2)*16+8*t+2*b+h;
                    const float gate=__half2float(__float2half(s[b]));
                    const float up=__half2float(__float2half(v[b]));
                    C[r*N+nb*16+l]=OutT(gate/(1.f+expf(-gate))*up);
                }
            }
        } else {
            __shared__ float sm[WAVES_K][WM][2][8][32];
            #pragma unroll
            for(int u=0;u<WM;++u){
                #pragma unroll
                for(int j=0;j<16;++j)sm[wave][u][j/8][j%8][lane]=acc[u][j/8][j%8];
            }
            __syncthreads();
            #pragma unroll
            for(int i=0;i<WM*8/WAVES_K;++i) {
                int f=i*WAVES_K+wave;
                int t=f%8;
                float s=sm[0][f/8][0][t][lane], v=sm[0][f/8][1][t][lane];
                #pragma unroll
                for(int w=1;w<WAVES_K;++w){
                    s+=sm[w][f/8][0][t][lane];v+=sm[w][f/8][1][t][lane];
                }
                int r=bm0+(f/8)*16+2*t+h;
                const float gate=__half2float(__float2half(s));
                const float up=__half2float(__float2half(v));
                C[r*N+nb*16+l]=OutT(gate/(1.f+expf(-gate))*up);
            }
        }
    } else if constexpr (Full && BM==16) {
        __shared__ float sm[WAVES_K][WM][16][32];
        #pragma unroll
        for(int u=0;u<WM;++u) {
            #pragma unroll
            for(int j=0;j<16;++j) sm[wave][u][j][lane]=acc[u][j/8][j%8];
        }
        __syncthreads();
        #pragma unroll
        for(int i=0;i<WM*16/WAVES_K;++i) {
            int f=i*WAVES_K+wave;
            int t=f%16;
            float s=sm[0][f/16][t][lane];
            #pragma unroll
            for(int w=1;w<WAVES_K;++w) s+=sm[w][f/16][t][lane];
            int r=bm0+(f/16)*16+2*(t%8)+h;
            int c=nb*32+16*(t/8)+l;
            C[size_t(r)*N+c]=OutT(s);
        }
    } else if constexpr(Full && BM==32) {
        using V=float __attribute__((ext_vector_type(4)));
        __shared__ V sm[WAVES_K][WM][4][32];
        #pragma unroll
        for(int u=0;u<WM;++u) {
            #pragma unroll
            for(int j=0;j<4;++j) {
                V x;
                #pragma unroll
                for(int b=0;b<4;++b) x[b]=acc[u][j/2][(j%2)*4+b];
                sm[wave][u][j][lane]=x;
            }
        }
        __syncthreads();
        #pragma unroll
        for(int i=0;i<WM*4/WAVES_K;++i) {
            int f=i*WAVES_K+wave;
            int t=f%4;
            V s=sm[0][f/4][t][lane];
            #pragma unroll
            for(int w=1;w<WAVES_K;++w) s+=sm[w][f/4][t][lane];
            #pragma unroll
            for(int b=0;b<4;++b) {
                int r=bm0+(f/4)*16+8*(t%2)+2*b+h;
                int c=nb*32+16*(t/2)+l;
                C[size_t(r)*N+c]=OutT(s[b]);
            }
        }
    } else if constexpr (WAVES_K == 1) {
        #pragma unroll
        for (int wm = 0; wm < WM; ++wm) {
            #pragma unroll
            for (int nh = 0; nh < 2; ++nh) {
                int gcol = nb * 32 + nh * 16 + l;
                if (gcol < N) {
                    #pragma unroll
                    for (int i = 0; i < 8; ++i) {
                        int grow = bm0 + wm * 16 + 2 * i + h;
                        if (grow < M) {
                            if constexpr (sizeof(OutT) == 2) C[(int64_t)grow * N + gcol] = __float2half(acc[wm][nh][i]);
                            else                             C[(int64_t)grow * N + gcol] = acc[wm][nh][i];
                        }
                    }
                }
            }
        }
    } else {
        __shared__ float s_out[WAVES_K][BM][32];
        #pragma unroll
        for (int wm = 0; wm < WM; ++wm) {
            #pragma unroll
            for (int i = 0; i < 8; ++i) {
                int r = wm * 16 + 2 * i + h;
                s_out[wave][r][l]      = acc[wm][0][i];
                s_out[wave][r][l + 16] = acc[wm][1][i];
            }
        }
        __syncthreads();
        int total = BM * 32;
        for (int idx = threadIdx.x; idx < total; idx += WAVES_K * 32) {
            int r = idx >> 5;
            int c = idx & 31;
            int grow = bm0 + r;
            int gcol = nb * 32 + c;
            if (grow < M && gcol < N) {
                float sum = s_out[0][r][c];
                #pragma unroll
                for (int w = 1; w < WAVES_K; ++w) sum += s_out[w][r][c];
                if constexpr (sizeof(OutT) == 2) C[(int64_t)grow * N + gcol] = __float2half(sum);
                else                             C[(int64_t)grow * N + gcol] = sum;
            }
        }
    }
}

// ============================================================================
// 6. High-TFLOPS Vectorized-LDS (ds_load_b128!) Cooperative WMMA Prefill Kernel!
//    - Stages BOTH A (BM x 32 FP16) and cooperatively-dequantized B (BN x 32 FP16)
//      into double-buffered uint4-swizzled LDS (col_u4 = k_u4 ^ (r & 3)) ->
//      ONLY 2 `ds_load_b128` instructions per 16x16 fragment, ZERO bank conflicts!
//    - Processes k_half = 0 THEN k_half = 1 sequentially -> HALF the VGPR pressure, ZERO spills!
//    - Target: 90-105+ effective TFLOPS on RX 7900 XTX!
// ============================================================================
template <int WG_WM, int WG_WN, int WARP_M, int WARP_N, typename OutT>
__global__ __launch_bounds__(WG_WM * WG_WN * 32)
void kernel_q4k_wmma_lds_vec(
    const Q4KTile* __restrict__ W,
    const __half*  __restrict__ A,
    OutT*          __restrict__ C,
    int M, int N, int K) {
    constexpr int BM = WG_WM * WARP_M * 16;
    constexpr int BN = WG_WN * WARP_N * 16;
    constexpr int N_WAVES   = WG_WM * WG_WN;
    constexpr int N_THREADS = N_WAVES * 32;
    constexpr int N_BTILES  = BN / 32;

    const int nb_k    = K / 256;
    const int block_m = blockIdx.y * BM;
    const int block_n = blockIdx.x * BN;
    const int nb_base = block_n >> 5;

    const int tid    = threadIdx.x;
    const int wave   = tid >> 5;
    const int lane   = tid & 31;
    const int l      = lane & 15;
    const int h      = lane >> 4;
    const int wave_m = wave / WG_WN;
    const int wave_n = wave % WG_WN;

    // Double-buffered uint4-swizzled LDS (each row has 4 uint4 = 32 FP16):
    //   For 64x128x32: sA = 2 * 64 * 4 * 16B = 8,192 B
    //                  sB = 2 * 128 * 4 * 16B = 16,384 B
    //                  Total = 24,576 B -> 2 WGs/WGP!
    // Swizzle: idx_u4 = (r * 4) + (k_u4 ^ (r & 3)) -> 100% bank-conflict-free ds_load_b128!
    __shared__ uint4 sA[2][BM * 4];
    __shared__ uint4 sB[2][BN * 4];

    fp32x8 acc[WARP_M][WARP_N];
    #pragma unroll
    for (int wm = 0; wm < WARP_M; ++wm)
        #pragma unroll
        for (int wn = 0; wn < WARP_N; ++wn)
            acc[wm][wn] = {0.f,0.f,0.f,0.f,0.f,0.f,0.f,0.f};

    auto stage_A = [&](int buf, int k_base) {
        constexpr int TOTAL_U4 = BM * 4;
        #pragma unroll
        for (int idx = tid; idx < TOTAL_U4; idx += N_THREADS) {
            int r    = idx >> 2;
            int k_u4 = idx & 3;
            int gm   = block_m + r;
            uint4 v = make_uint4(0, 0, 0, 0);
            if (gm < M) {
                v = *reinterpret_cast<const uint4*>(A + (int64_t)gm * K + k_base + k_u4 * 8);
            }
            sA[buf][r * 4 + (k_u4 ^ (r & 3))] = v;
        }
    };

    // Cooperative B dequantization into sB[buf] using 128-bit `ds_store_b128`!
    // Each wave in `N_WAVES` handles 1/WAVES_PER_BTILE of a 32-row Q4KTile.
    constexpr int WAVES_PER_BTILE = N_WAVES / N_BTILES; // 2 for 64x64 and 64x128; 1 for 64x256
    const int my_btile = wave / WAVES_PER_BTILE;
    const int my_sub   = wave % WAVES_PER_BTILE;
    const int my_nb    = nb_base + my_btile;
    const int my_b_r   = my_btile * 32 + lane;

    float cur_d = 0.f, cur_dmin = 0.f;
    uint32_t cur_sm0 = 0, cur_sm1 = 0, cur_sm2 = 0;

    auto load_B_meta = [&](int kb) {
        if (my_nb * 32 + lane < N) {
            const Q4KTile* tile = W + (int64_t)my_nb * nb_k + kb;
            fp16x2 dm_h2 = __builtin_bit_cast(fp16x2, tile->dm[lane]);
            cur_d    = float(dm_h2[0]);
            cur_dmin = float(dm_h2[1]);
            cur_sm0  = tile->sm[0][lane];
            cur_sm1  = tile->sm[1][lane];
            cur_sm2  = tile->sm[2][lane];
        } else {
            cur_d = 0.f; cur_dmin = 0.f; cur_sm0 = cur_sm1 = cur_sm2 = 0;
        }
    };

    auto stage_B = [&](int buf, int kb, int g) {
        const Q4KTile* tile = W + (int64_t)my_nb * nb_k + kb;
        uint32_t f12 = extract_sm12_dyn(g, cur_sm0, cur_sm1, cur_sm2);
        float dg = cur_d    * float(f12 & 63u);
        float mg = cur_dmin * float(f12 >> 6);
        fp16x2 dh = {(_Float16)dg, (_Float16)dg};
        fp16x2 bh = {(_Float16)(-mg), (_Float16)(-mg)};

        constexpr int DWORDS_PER_WAVE = 4 / WAVES_PER_BTILE;
        #pragma unroll
        for (int jj = 0; jj < DWORDS_PER_WAVE; ++jj) {
            int j = my_sub * DWORDS_PER_WAVE + jj;
            uint32_t qw = (my_nb * 32 + lane < N) ? tile->q[g][lane][j] : 0u;
            fp16x8 v8 = dequant_dword_f16x8(qw, dh, bh);
            sB[buf][my_b_r * 4 + (j ^ (my_b_r & 3))] = __builtin_bit_cast(uint4, v8);
        }
    };

    auto load_frag_vec = [](const uint4* s_buf, int r, int k_half) -> fp16x16 {
        int u0 = k_half * 2 + 0;
        int u1 = k_half * 2 + 1;
        fp16x8 h0 = __builtin_bit_cast(fp16x8, s_buf[r * 4 + (u0 ^ (r & 3))]);
        fp16x8 h1 = __builtin_bit_cast(fp16x8, s_buf[r * 4 + (u1 ^ (r & 3))]);
        fp16x16 out;
        #pragma unroll
        for (int i = 0; i < 8; ++i) { out[i] = h0[i]; out[i + 8] = h1[i]; }
        return out;
    };

    // Prologue
    load_B_meta(0);
    stage_A(0, 0);
    stage_B(0, 0, 0);
    __syncthreads();

    int buf = 0;
    for (int kb = 0; kb < nb_k; ++kb) {
        #pragma unroll
        for (int g = 0; g < 8; ++g) {
            int next_g = g + 1, next_kb = kb;
            if (next_g == 8) { next_g = 0; next_kb = kb + 1; }
            int next_buf = buf ^ 1;

            // Step 0: k_half = 0 (only 1 set of A, B live in registers!)
            {
                fp16x16 a_f[WARP_M], b_f[WARP_N];
                #pragma unroll
                for (int wm = 0; wm < WARP_M; ++wm)
                    a_f[wm] = load_frag_vec(sA[buf], (wave_m * WARP_M + wm) * 16 + l, 0);
                #pragma unroll
                for (int wn = 0; wn < WARP_N; ++wn)
                    b_f[wn] = load_frag_vec(sB[buf], (wave_n * WARP_N + wn) * 16 + l, 0);

                // Overlap prefetch of next sub-block into next_buf!
                if (next_kb < nb_k) {
                    if (next_g == 0) load_B_meta(next_kb);
                    stage_A(next_buf, next_kb * 256 + next_g * 32);
                }

                #pragma unroll
                for (int wm = 0; wm < WARP_M; ++wm)
                    #pragma unroll
                    for (int wn = 0; wn < WARP_N; ++wn)
                        acc[wm][wn] = __builtin_amdgcn_wmma_f32_16x16x16_f16_w32(a_f[wm], b_f[wn], acc[wm][wn]);
            }

            // Step 1: k_half = 1
            {
                fp16x16 a_f[WARP_M], b_f[WARP_N];
                #pragma unroll
                for (int wm = 0; wm < WARP_M; ++wm)
                    a_f[wm] = load_frag_vec(sA[buf], (wave_m * WARP_M + wm) * 16 + l, 1);
                #pragma unroll
                for (int wn = 0; wn < WARP_N; ++wn)
                    b_f[wn] = load_frag_vec(sB[buf], (wave_n * WARP_N + wn) * 16 + l, 1);

                if (next_kb < nb_k) {
                    stage_B(next_buf, next_kb, next_g);
                }

                #pragma unroll
                for (int wm = 0; wm < WARP_M; ++wm)
                    #pragma unroll
                    for (int wn = 0; wn < WARP_N; ++wn)
                        acc[wm][wn] = __builtin_amdgcn_wmma_f32_16x16x16_f16_w32(a_f[wm], b_f[wn], acc[wm][wn]);
            }

            if (next_kb < nb_k) {
                __syncthreads();
                buf = next_buf;
            }
        }
    }

    // Coalesced output store
    #pragma unroll
    for (int wm = 0; wm < WARP_M; ++wm) {
        int m_base = block_m + (wave_m * WARP_M + wm) * 16;
        #pragma unroll
        for (int wn = 0; wn < WARP_N; ++wn) {
            int gcol = block_n + (wave_n * WARP_N + wn) * 16 + l;
            if (gcol < N) {
                #pragma unroll
                for (int i = 0; i < 8; ++i) {
                    int grow = m_base + 2 * i + h;
                    if (grow < M) {
                        float v = acc[wm][wn][i];
                        if constexpr (sizeof(OutT) == 2) C[(int64_t)grow * N + gcol] = __float2half(v);
                        else                             C[(int64_t)grow * N + gcol] = v;
                    }
                }
            }
        }
    }
}

// ============================================================================
// 7. Register-B + Vectorized-LDS-A Prefill Kernel (Zero B LDS, Direct L1 half-wave loads!)
// ============================================================================
template <int WG_WM, int WG_WN, int WARP_M, typename OutT, bool M_INNER = false, bool Complete = false, bool Gate = false>
__global__ __launch_bounds__(WG_WM * WG_WN * 32)
void kernel_q4k_wmma_regB_ldsA_vec(
    const Q4KTile* __restrict__ W,
    const __half*  __restrict__ A,
    OutT*          __restrict__ C,
    int M, int N, int K) {
    static_assert(!Gate || (Complete && sizeof(OutT)==2));
    constexpr int BM = WG_WM * WARP_M * 16;
    constexpr int N_THREADS = WG_WM * WG_WN * 32;

    const int nb_k    = K / 256;
    const int block_m = (M_INNER ? blockIdx.x : blockIdx.y) * BM;
    const int nb      = (M_INNER ? blockIdx.y : blockIdx.x) * WG_WN + ((threadIdx.x >> 5) % WG_WN);

    const int tid    = threadIdx.x;
    const int wave   = tid >> 5;
    const int lane   = tid & 31;
    const int l      = lane & 15;
    const int h      = lane >> 4;
    const int wave_m = wave / WG_WN;

    __shared__ uint4 sA[2][BM * 4];

    fp32x8 acc[WARP_M][2];
    #pragma unroll
    for (int wm = 0; wm < WARP_M; ++wm) {
        acc[wm][0] = {0.f,0.f,0.f,0.f,0.f,0.f,0.f,0.f};
        acc[wm][1] = {0.f,0.f,0.f,0.f,0.f,0.f,0.f,0.f};
    }

    // Transpose each 64 x 4 activation tile in LDS so the 16 rows
    // consumed by each WMMA operand are consecutive. Stagger each
    // 16-byte part by two rows to spread the staging writes.
    auto slot=[] __device__ (int r,int u) { return u*BM+(r^(u<<1)); };
    auto stage_A = [&](int buf, int k_base) {
        constexpr int TOTAL_U4 = BM * 4;
        #pragma unroll
        for (int idx = tid; idx < TOTAL_U4; idx += N_THREADS) {
            int r    = idx >> 2;
            int k_u4 = idx & 3;
            int gm   = block_m + r;
            uint4 v = make_uint4(0, 0, 0, 0);
            // Keep the predicated, coalesced load. On gfx1100 removing
            // the predicate here can triple the fused gate runtime.
            if (gm < M) {
                if constexpr (Gate) v = *reinterpret_cast<const uint4*>(A + gm*K + k_base + k_u4*8);
                else v = *reinterpret_cast<const uint4*>(A + (int64_t)gm*K + k_base + k_u4*8);
            }
            sA[buf][slot(r,k_u4)] = v;
        }
    };

    auto load_a = [&](const uint4* s_buf, int r, int k_half) -> fp16x16 {
        int u0 = k_half * 2 + 0, u1 = k_half * 2 + 1;
        fp16x8 h0 = __builtin_bit_cast(fp16x8, s_buf[slot(r,u0)]);
        fp16x8 h1 = __builtin_bit_cast(fp16x8, s_buf[slot(r,u1)]);
        fp16x16 out;
        #pragma unroll
        for (int i = 0; i < 8; ++i) { out[i] = h0[i]; out[i + 8] = h1[i]; }
        return out;
    };

    stage_A(0, 0);
    __syncthreads();
    int buf = 0;

    // With Gate, each wave handles 16 aligned channels from two
    // projections. Round both through the normal half-precision storage
    // type before applying SiLU. All tiles in this mode are complete.
    const Q4KTile* tile_base = W + (Gate ? (nb>>1)*nb_k : (int64_t)nb*nb_k);
    const int col_lo = Gate ? l+16*(nb&1) : l;
    const int col_hi = Gate ? col_lo : l+16;
    for (int kb = 0; kb < nb_k; ++kb) {
        const Q4KTile* tile = tile_base + kb;
        const Q4KTile* other = Gate ? tile+(N/32)*nb_k : tile;
        fp16x2 dm_lo = __builtin_bit_cast(fp16x2, tile->dm[col_lo]);
        fp16x2 dm_hi = __builtin_bit_cast(fp16x2, other->dm[col_hi]);
        float d_lo = float(dm_lo[0]), dmin_lo = float(dm_lo[1]);
        float d_hi = float(dm_hi[0]), dmin_hi = float(dm_hi[1]);
        uint32_t sm0_lo = tile->sm[0][col_lo],      sm1_lo = tile->sm[1][col_lo],      sm2_lo = tile->sm[2][col_lo];
        uint32_t sm0_hi = other->sm[0][col_hi], sm1_hi = other->sm[1][col_hi], sm2_hi = other->sm[2][col_hi];

        #pragma unroll
        for (int g = 0; g < 8; ++g) {
            int next_g = g + 1, next_kb = kb;
            if (next_g == 8) { next_g = 0; next_kb = kb + 1; }
            int next_buf = buf ^ 1;

            // The two six-bit integers fit exactly into the low mantissa
            // bits at 1024. Convert and scale both halves in one packed op.
            auto params=[] __device__ (uint32_t f,fp16x2 scales) {
                const auto bits=0x64006400u|(f&63u)|((f>>6)<<16);
                return (__builtin_bit_cast(fp16x2,bits)-fp16x2{1024,1024})*scales;
            };
            fp16x2 dh_lo,bh_lo,dh_hi,bh_hi;
            if constexpr(Complete || (WG_WN==8 && !M_INNER)) {
                auto lo=params(extract_sm12_dyn(g,sm0_lo,sm1_lo,sm2_lo),dm_lo);
                auto hi=params(extract_sm12_dyn(g,sm0_hi,sm1_hi,sm2_hi),dm_hi);
                dh_lo={lo[0],lo[0]}; bh_lo={-lo[1],-lo[1]};
                dh_hi={hi[0],hi[0]}; bh_hi={-hi[1],-hi[1]};
            } else {
                uint32_t f_lo = extract_sm12_dyn(g, sm0_lo, sm1_lo, sm2_lo);
                float dg_lo = d_lo * float(f_lo & 63u), mg_lo = dmin_lo * float(f_lo >> 6);
                dh_lo = {(_Float16)dg_lo, (_Float16)dg_lo};
                bh_lo = {(_Float16)(-mg_lo), (_Float16)(-mg_lo)};

                uint32_t f_hi = extract_sm12_dyn(g, sm0_hi, sm1_hi, sm2_hi);
                float dg_hi = d_hi * float(f_hi & 63u), mg_hi = dmin_hi * float(f_hi >> 6);
                dh_hi = {(_Float16)dg_hi, (_Float16)dg_hi};
                bh_hi = {(_Float16)(-mg_hi), (_Float16)(-mg_hi)};
            }

            // k_half = 0
            {
                fp16x16 a_f[WARP_M];
                #pragma unroll
                for (int wm = 0; wm < WARP_M; ++wm)
                    a_f[wm] = load_a(sA[buf], (wave_m * WARP_M + wm) * 16 + l, 0);

                if (next_kb < nb_k) stage_A(next_buf, next_kb * 256 + next_g * 32);

                fp16x16 b_lo = dequant_q4k_16_fast<Complete>(tile->q[g][col_lo][0], tile->q[g][col_lo][1], dh_lo, bh_lo);
                #pragma unroll
                for (int wm = 0; wm < WARP_M; ++wm)
                    acc[wm][0] = __builtin_amdgcn_wmma_f32_16x16x16_f16_w32(a_f[wm], b_lo, acc[wm][0]);

                fp16x16 b_hi = dequant_q4k_16_fast<Complete>(other->q[g][col_hi][0], other->q[g][col_hi][1], dh_hi, bh_hi);
                #pragma unroll
                for (int wm = 0; wm < WARP_M; ++wm)
                    acc[wm][1] = __builtin_amdgcn_wmma_f32_16x16x16_f16_w32(a_f[wm], b_hi, acc[wm][1]);
            }
            // k_half = 1
            {
                fp16x16 a_f[WARP_M];
                #pragma unroll
                for (int wm = 0; wm < WARP_M; ++wm)
                    a_f[wm] = load_a(sA[buf], (wave_m * WARP_M + wm) * 16 + l, 1);

                fp16x16 b_lo = dequant_q4k_16_fast<Complete>(tile->q[g][col_lo][2], tile->q[g][col_lo][3], dh_lo, bh_lo);
                #pragma unroll
                for (int wm = 0; wm < WARP_M; ++wm)
                    acc[wm][0] = __builtin_amdgcn_wmma_f32_16x16x16_f16_w32(a_f[wm], b_lo, acc[wm][0]);

                fp16x16 b_hi = dequant_q4k_16_fast<Complete>(other->q[g][col_hi][2], other->q[g][col_hi][3], dh_hi, bh_hi);
                #pragma unroll
                for (int wm = 0; wm < WARP_M; ++wm)
                    acc[wm][1] = __builtin_amdgcn_wmma_f32_16x16x16_f16_w32(a_f[wm], b_hi, acc[wm][1]);
            }

            if (next_kb < nb_k) {
                __syncthreads();
                buf = next_buf;
            }
        }
    }

    if constexpr (Gate) {
        #pragma unroll
        for (int wm = 0; wm < WARP_M; ++wm) {
            int m_base = block_m + (wave_m * WARP_M + wm) * 16;
            #pragma unroll
            for (int i=0;i<8;++i) {
                const int grow=m_base+2*i+h;
                const float gate=__half2float(__float2half(acc[wm][0][i]));
                const float up=__half2float(__float2half(acc[wm][1][i]));
                C[grow*N+nb*16+l]=__float2half(gate/(1.f+expf(-gate))*up);
            }
        }
    } else {
        #pragma unroll
        for (int wm = 0; wm < WARP_M; ++wm) {
            int m_base = block_m + (wave_m * WARP_M + wm) * 16;
            #pragma unroll
            for (int nh = 0; nh < 2; ++nh) {
                int gcol = nb * 32 + nh * 16 + l;
                if (Complete || gcol < N) {
                    #pragma unroll
                    for (int i = 0; i < 8; ++i) {
                        int grow = m_base + 2 * i + h;
                        if (Complete || grow < M) {
                            if constexpr (sizeof(OutT) == 2) C[(Complete ? grow*N : (int64_t)grow*N) + gcol] = __float2half(acc[wm][nh][i]);
                            else                             C[(Complete ? grow*N : (int64_t)grow*N) + gcol] = acc[wm][nh][i];
                        }
                    }
                }
            }
        }
    }
}

// Caller chooses the same K partition count as the separate projection.
// Only the short verifier tiles are supported. The 17-32 row expansion
// of a small queue keeps four partitions and takes the ordinary path.
inline bool launch_q4k_split_gate(
    const Q4KTile* W, const __half* X, __half* Y, int M, int N, int K,
    hipStream_t stream, bool compact=false, bool narrow_order=false) {
    if (K!=6656 || N!=19968) return false;
    if (M==16 && !compact) {
        kernel_q4k_wmma_regB_splitk<16,4,__half,true,true>
            <<<dim3(N/16),128,0,stream>>>(W,X,Y,M,N,K);
    } else if (M>=32 && M<=256 && M%32==0 && !(M==32 && narrow_order)) {
        kernel_q4k_wmma_regB_splitk<32,2,__half,true,true>
            <<<dim3(M/32,N/16),64,0,stream>>>(W,X,Y,M,N,K);
    } else return false;
    return true;
}

// ============================================================================
// 8. Canonical Astra 6.3 Unified Dispatcher
// ============================================================================
template <typename OutT>
inline void launch_q4k_linear(
    const Q4KTile* d_W,
    const __half*  d_X,
    OutT*          d_Y,
    int M, int N, int K,
    const float*   d_xsum = nullptr,
    float*         d_partials = nullptr,
    hipStream_t    stream = 0, bool compact=false, bool split_wide=false, bool narrow_order=false) {
    const int nb_k = K / 256;
    if (M == 1) {
        // Measured cold GDDR6 winners on RX 7900 XTX:
        //   - QKVG (N=8704, K=6656): intra-2w hits 784.0 GB/s (exact 26/2 = 13 tiles/wave!)
        //   - LM Head (N=202048, K=6656): intra-2w hits 902.2 GB/s (94% of 960 GB/s GDDR6!)
        //   - Attn O (675 GB/s), FFN Down (820 GB/s): intra-4w!
        dim3 grid((N + 31) / 32);
        if ((N == 8704 || N >= 65536) && K == 6656) {
            if (d_xsum) kernel_q4k_gemv_n32_intra_splitk<2, true, OutT><<<grid, 64, 0, stream>>>(d_W, d_X, d_xsum, d_Y, N, nb_k);
            else        kernel_q4k_gemv_n32_intra_splitk<2, false, OutT><<<grid, 64, 0, stream>>>(d_W, d_X, nullptr, d_Y, N, nb_k);
        } else {
            if (d_xsum) kernel_q4k_gemv_n32_intra_splitk<4, true, OutT><<<grid, 128, 0, stream>>>(d_W, d_X, d_xsum, d_Y, N, nb_k);
            else        kernel_q4k_gemv_n32_intra_splitk<4, false, OutT><<<grid, 128, 0, stream>>>(d_W, d_X, nullptr, d_Y, N, nb_k);
        }
        // The scalar multirow path scales with row count. On gfx1100 even
        // two rows are cheaper as a single masked 16-row matrix operation.
    } else if (M <= 16) {
        dim3 grid((N + 31) / 32, 1);
        if(M==16 && N==39936 && K==6656 && !compact)
            kernel_q4k_wmma_regB_splitk<16,4,OutT,true><<<grid,128,0,stream>>>(d_W,d_X,d_Y,M,N,K);
        else if(compact && K==6656)
            kernel_q4k_wmma_regB_splitk<16, 2, OutT><<<grid, 64, 0, stream>>>(d_W, d_X, d_Y, M, N, K);
        else
            kernel_q4k_wmma_regB_splitk<16, 4, OutT><<<grid, 128, 0, stream>>>(d_W, d_X, d_Y, M, N, K);
    } else if (M <= 64 || (split_wide && M<=256) || N % 128 != 0) {
        // Short matrices need K-parallelism. Partial N tiles (the LM head)
        // must also use a kernel that never reads a tile past the last row.
        dim3 grid((N + 31) / 32, (M + 31) / 32);
        // Small request queues normally use the same four K partitions
        // as the 16-row path. Adding speculative rows must not change
        // the reduction tree for any live target prediction.
        if (narrow_order && M<=32 && K==6656)
            kernel_q4k_wmma_regB_splitk<32,4,OutT><<<grid,128,0,stream>>>(d_W,d_X,d_Y,M,N,K);
        else if (M%32==0 && N%32==0 && M>=64 && K==6656)
            kernel_q4k_wmma_regB_splitk<32,2,OutT,true><<<dim3(M/32,N/32),64,0,stream>>>(d_W,d_X,d_Y,M,N,K);
        else if (M%32==0 && N%32==0 && M>=64 && (K==4096 || K==19968))
            kernel_q4k_wmma_regB_splitk<32,4,OutT,true><<<grid,128,0,stream>>>(d_W,d_X,d_Y,M,N,K);
        else if (K == 6656)
            kernel_q4k_wmma_regB_splitk<32, 2, OutT><<<grid, 64, 0, stream>>>(d_W, d_X, d_Y, M, N, K);
        else
            kernel_q4k_wmma_regB_splitk<32, 4, OutT><<<grid, 128, 0, stream>>>(d_W, d_X, d_Y, M, N, K);
    } else {
        // Full 256-column bands let eight waves share the same 64
        // activation rows. Keep the narrower grid for the last chunk.
        if (M >= 512 && M%64 == 0 && N%256 == 0 && int64_t(M)*N<=INT32_MAX) {
            // Increase parallelism for the smaller grid on the output
            // and down projections at 512 rows.
            if (N==6656 && M==512) {
                kernel_q4k_wmma_regB_ldsA_vec<1,4,4,OutT,false,true><<<dim3(N/128,M/64),128,0,stream>>>(d_W,d_X,d_Y,M,N,K);
            } else {
                kernel_q4k_wmma_regB_ldsA_vec<1,8,4,OutT,false,true><<<dim3(N/256,M/64),256,0,stream>>>(d_W,d_X,d_Y,M,N,K);
            }
        } else if (M >= 128 && K <= 6656) {
            dim3 grid((M + 63) / 64, (N + 127) / 128);
            kernel_q4k_wmma_regB_ldsA_vec<1, 4, 4, OutT, true><<<grid, 128, 0, stream>>>(d_W, d_X, d_Y, M, N, K);
        } else {
            dim3 grid((N + 127) / 128, (M + 63) / 64);
            kernel_q4k_wmma_regB_ldsA_vec<1, 4, 4, OutT, false><<<grid, 128, 0, stream>>>(d_W, d_X, d_Y, M, N, K);
        }
    }
}

} // namespace perigee
