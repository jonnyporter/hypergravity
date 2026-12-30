#pragma once
#include <type_traits>
// Perigee-HIP: Muse-Glimmer 1.5 & DFlash-2 GPU Kernels for RX 7900 XTX (gfx1100, Wave32)
// Implements:
//  - Fused post_norm + residual_add + pre_norm (_ADD_AND_NORM) with fused x_sum[K/32]
//  - Standalone RMSNorm (weighted or parameter-free) with fused x_sum[K/32]
//  - Fused QK-RMSNorm + RoPE (NORM / NEOX / NoPE) + KV-cache write (SWA ring + uncommitted tail)
//  - Wave32 Multi-Row Split-K Flash Attention (16:1 & 4:1 GQA, causal & non-causal, SWA & full)
//  - RDNA3 WMMA Tiled Causal Flash Attention for Prefill (head_dim=128)
//  - Fused Sigmoid-Gate * AttnOut and SiLU(gate) * up (with fused x_sum[K/32])
//  - Final Logit Transform (logit_scale + tanh softcap) + 2-Stage GPU Top-K & Sampler
//  - DFlash-2 BF16 Linear, Grouped Dynamic 2-Tap Causal Conv, and Astra Fused Rank-256 Bigram _walk

#include <hip/hip_runtime.h>
#include <hip/hip_fp16.h>
#include <cstdint>
#include <cmath>
#include "draft_tree.hpp"
#include "batch.hpp"

namespace perigee {

using fp16x2  = _Float16 __attribute__((ext_vector_type(2)));
using fp16x4  = _Float16 __attribute__((ext_vector_type(4)));
using fp16x8  = _Float16 __attribute__((ext_vector_type(8)));
using fp16x16 = _Float16 __attribute__((ext_vector_type(16)));
using fp32x8  = float    __attribute__((ext_vector_type(8)));

extern "C" __device__ float __ocml_native_exp2_f32(float);

// Single-cycle RDNA3 hardware exp2 instruction!
__device__ __forceinline__ float fast_exp2(float x) {
    return __ocml_native_exp2_f32(x);
}
__device__ __forceinline__ float fast_exp(float x) {
    return __ocml_native_exp2_f32(x * 1.4426950408889634f);
}

struct StepMeta {
    int32_t  start_pos;
    int32_t  committed_len;
    int32_t  total_keys;
    float    p_min;
    uint64_t rng_step;
    TreeLayout tree{};
    int32_t attention_floor=0; // page-local attention during independent document ingestion
};

// All layers use a single read-only prefix. Only a request's own
// suffix is addressable, even when a shorter job reuses its lane.
__device__ __forceinline__ int batch_slot(const BatchStep* step, int m, int p, int ring) {
    if (p<step->prefix) return ring ? p%ring : p;
    const int seen=p-step->prefix;
    const auto& lane=step->lane[m];
    if (lane.full<0) {
        constexpr int n=BatchStep::page_rows;
        const int page=step->page[-1-lane.full+seen/n];
        return (ring ? lane.local : step->prefix+step->padding)+page*n+seen%n;
    }
    return ring ? step->lane[m].local+(seen<BatchPlan::window ? seen : seen%step->ring)
                : step->lane[m].full+seen;
}

// BF16 -> FP32 helper
__device__ __forceinline__ float bf16_to_f32(uint16_t b) {
    uint32_t u = (uint32_t)b << 16;
    return __builtin_bit_cast(float, u);
}

// ============================================================================
// 1. Standalone RMSNorm (FP32 or FP16 input -> FP16 output + optional x_sum[M, K/32])
//    Grid: (M), Block: 256 (8 waves). Each wave owns groups g = wave, wave+8, ...
//    Lane l (0..31) owns element g*32 + l -> 100% coalesced + free wave32 x_sum!
// ============================================================================
template <typename InT>
__global__ __launch_bounds__(256)
void kernel_rms_norm(
    const InT*   __restrict__ X,
    const float* __restrict__ W,      // nullable for parameter-free RMSNorm
    __half*      __restrict__ Y,
    float*       __restrict__ x_sum,  // nullable; [M, K/32]
    int K, float eps) {
    const int row  = blockIdx.x;
    const int tid  = threadIdx.x;
    const int wave = tid >> 5;
    const int lane = tid & 31;
    const int n_groups = K >> 5;

    const InT* x_row = X + (int64_t)row * K;
    __half*    y_row = Y + (int64_t)row * K;

    float vals[32]; // supports K up to 8192 (26 groups/wave for K=6656)
    float local_sq = 0.0f;
    int cnt = 0;
    for (int g = wave; g < n_groups; g += 8) {
        int idx = g * 32 + lane;
        float v;
        if constexpr (sizeof(InT) == 2) v = __half2float(x_row[idx]);
        else                            v = x_row[idx];
        vals[cnt++] = v;
        local_sq += v * v;
    }

    // Wave32 reduce
    for (int off = 16; off > 0; off >>= 1) local_sq += __shfl_xor(local_sq, off);
    __shared__ float s_wave[8];
    if (lane == 0) s_wave[wave] = local_sq;
    __syncthreads();

    float total_sq = 0.0f;
    #pragma unroll
    for (int w = 0; w < 8; ++w) total_sq += s_wave[w];
    float inv_rms = rsqrtf(total_sq / float(K) + eps);

    cnt = 0;
    for (int g = wave; g < n_groups; g += 8) {
        int idx = g * 32 + lane;
        float out_f = vals[cnt++] * inv_rms;
        if (W != nullptr) out_f *= W[idx];
        __half out_h = __float2half(out_f);
        y_row[idx] = out_h;
        if (x_sum != nullptr) {
            float gsum = __half2float(out_h);
            for (int off = 16; off > 0; off >>= 1) gsum += __shfl_xor(gsum, off);
            if (lane == 0) x_sum[(int64_t)row * n_groups + g] = gsum;
        }
    }
}

// ============================================================================
// 2. Fused `_ADD_AND_NORM`:
//      hidden_out = before + RMSNorm(found, w_post, eps_post=1e-8)
//      next_out   = RMSNorm(hidden_out, w_next, eps_next=1e-5)  (as FP16)
//      x_sum      = optional group-32 sums of next_out (fused for zero overhead!)
//    Grid: (M), Block: 256 (8 waves).
// ============================================================================
template <typename FoundT, int N_WAVES = 8>
__global__ __launch_bounds__(N_WAVES * 32)
void kernel_add_and_norm(
    const float*  __restrict__ before,     // [M, K] FP32 residual stream
    const FoundT* __restrict__ found,      // [M, K] FP16 or FP32 sublayer output
    const float*  __restrict__ w_post,     // [K] FP32 post-norm weight
    const float*  __restrict__ w_next,     // [K] FP32 next pre-norm weight (may be nullptr if skip_next)
    float*        __restrict__ hidden_out, // [M, K] FP32 updated residual (may alias `before`)
    __half*       __restrict__ next_out,   // [M, K] FP16 normed input for next linear (may be nullptr)
    float*        __restrict__ x_sum,      // nullable [M, K/32]
    int K, float eps_post, float eps_next) {
    const int row  = blockIdx.x;
    const int tid  = threadIdx.x;
    const int wave = tid >> 5;
    const int lane = tid & 31;
    const int n_groups = K >> 5;

    const float*  b_row = before     + (int64_t)row * K;
    const FoundT* f_row = found      + (int64_t)row * K;
    float*        h_row = hidden_out + (int64_t)row * K;
    __half*       n_row = next_out ? (next_out + (int64_t)row * K) : nullptr;

    __shared__ float s_wave[N_WAVES];

    // Pass 1: RMS of `found`
    constexpr int MAX_ITERS = (N_WAVES >= 16) ? 16 : 32;
    float fvals[MAX_ITERS];
    float sq1 = 0.0f;
    int cnt = 0;
    for (int g = wave; g < n_groups; g += N_WAVES) {
        int idx = g * 32 + lane;
        float fv;
        if constexpr (sizeof(FoundT) == 2) fv = __half2float(f_row[idx]);
        else                               fv = f_row[idx];
        fvals[cnt++] = fv;
        sq1 += fv * fv;
    }
    for (int off = 16; off > 0; off >>= 1) sq1 += __shfl_xor(sq1, off);
    if (lane == 0) s_wave[wave] = sq1;
    __syncthreads();
    float tot1 = 0.0f;
    #pragma unroll
    for (int w = 0; w < N_WAVES; ++w) tot1 += s_wave[w];
    float inv_rms_post = rsqrtf(tot1 / float(K) + eps_post);
    __syncthreads();

    // Pass 2: hidden = before + post_norm(found), compute RMS of hidden
    float sq2 = 0.0f;
    cnt = 0;
    for (int g = wave; g < n_groups; g += N_WAVES) {
        int idx = g * 32 + lane;
        float h = b_row[idx] + (fvals[cnt] * inv_rms_post) * w_post[idx];
        h_row[idx] = h;
        fvals[cnt++] = h;
        sq2 += h * h;
    }

    if (n_row == nullptr) return;

    for (int off = 16; off > 0; off >>= 1) sq2 += __shfl_xor(sq2, off);
    if (lane == 0) s_wave[wave] = sq2;
    __syncthreads();
    float tot2 = 0.0f;
    #pragma unroll
    for (int w = 0; w < N_WAVES; ++w) tot2 += s_wave[w];
    float inv_rms_next = rsqrtf(tot2 / float(K) + eps_next);

    // Pass 3: next_out = next_norm(hidden) + fused x_sum[g]
    cnt = 0;
    for (int g = wave; g < n_groups; g += N_WAVES) {
        int idx = g * 32 + lane;
        float v = fvals[cnt++] * inv_rms_next;
        if (w_next != nullptr) v *= w_next[idx];
        __half vh = __float2half(v);
        n_row[idx] = vh;
        if (x_sum != nullptr) {
            float gsum = __half2float(vh);
            for (int off = 16; off > 0; off >>= 1) gsum += __shfl_xor(gsum, off);
            if (lane == 0) x_sum[(int64_t)row * n_groups + g] = gsum;
        }
    }
}

// Ultra-fast Vectorized float4 1024-thread M=1 `_ADD_AND_NORM` (32 waves = 100% of a WGP, 2 float4s/thread!)
// Drops 104x M=1 AddNorm from ~30 us -> ~8 us per call (-2.2 ms/tok -> 51-53+ tok/s Base Decode!)
__global__ __launch_bounds__(1024)
void kernel_add_and_norm_m1_vec(
    const float*  __restrict__ before,     // [K] FP32 residual (16B aligned)
    const __half* __restrict__ found,      // [K] FP16 sublayer output (8B aligned)
    const float*  __restrict__ w_post,     // [K] FP32 post-norm weight
    const float*  __restrict__ w_next,     // [K] FP32 next pre-norm weight (nullable)
    float*        __restrict__ hidden_out, // [K] FP32 updated residual (may alias `before`)
    __half*       __restrict__ next_out,   // [K] FP16 normed input for next linear
    float*        __restrict__ x_sum,      // [K/32] fused group-32 sums
    int K, float eps_post, float eps_next) {
    const int tid  = threadIdx.x; // 0..1023
    const int wave = tid >> 5;    // 0..31
    const int lane = tid & 31;    // 0..31
    const int n_vec = K >> 2;     // 6656 / 4 = 1664 float4s (<= 2 per thread!)

    const float4* b4  = reinterpret_cast<const float4*>(before);
    const uint2*  f4  = reinterpret_cast<const uint2*>(found);
    const float4* wp4 = reinterpret_cast<const float4*>(w_post);
    const float4* wn4 = w_next ? reinterpret_cast<const float4*>(w_next) : nullptr;
    float4*       h4  = reinterpret_cast<float4*>(hidden_out);
    uint2*        n4  = reinterpret_cast<uint2*>(next_out);

    __shared__ float s_wave[32];

    float4 fv[2];
    float sq1 = 0.0f;
    #pragma unroll
    for (int it = 0; it < 2; ++it) {
        int i = tid + it * 1024;
        if (i < n_vec) {
            fp16x4 fh = __builtin_bit_cast(fp16x4, f4[i]);
            fv[it] = make_float4(float(fh[0]), float(fh[1]), float(fh[2]), float(fh[3]));
            sq1 += fv[it].x * fv[it].x + fv[it].y * fv[it].y + fv[it].z * fv[it].z + fv[it].w * fv[it].w;
        }
    }
    for (int off = 16; off > 0; off >>= 1) sq1 += __shfl_xor(sq1, off);
    if (lane == 0) s_wave[wave] = sq1;
    __syncthreads();
    float tot1 = 0.0f;
    #pragma unroll
    for (int w = 0; w < 32; ++w) tot1 += s_wave[w];
    const float inv_rms_post = rsqrtf(tot1 / float(K) + eps_post);
    __syncthreads();

    float sq2 = 0.0f;
    #pragma unroll
    for (int it = 0; it < 2; ++it) {
        int i = tid + it * 1024;
        if (i < n_vec) {
            float4 b  = b4[i];
            float4 wp = wp4[i];
            float4 h;
            h.x = b.x + (fv[it].x * inv_rms_post) * wp.x;
            h.y = b.y + (fv[it].y * inv_rms_post) * wp.y;
            h.z = b.z + (fv[it].z * inv_rms_post) * wp.z;
            h.w = b.w + (fv[it].w * inv_rms_post) * wp.w;
            h4[i] = h;
            fv[it] = h;
            sq2 += h.x * h.x + h.y * h.y + h.z * h.z + h.w * h.w;
        }
    }
    for (int off = 16; off > 0; off >>= 1) sq2 += __shfl_xor(sq2, off);
    if (lane == 0) s_wave[wave] = sq2;
    __syncthreads();
    float tot2 = 0.0f;
    #pragma unroll
    for (int w = 0; w < 32; ++w) tot2 += s_wave[w];
    const float inv_rms_next = rsqrtf(tot2 / float(K) + eps_next);

    // Pass 3: next_out + fused group-32 x_sum (each group of 32 floats = 8 consecutive lanes -> 3 shfl_xors!)
    #pragma unroll
    for (int it = 0; it < 2; ++it) {
        int i = tid + it * 1024;
        float gs = 0.0f;
        if (i < n_vec) {
            float4 h = fv[it];
            float4 wn = wn4 ? wn4[i] : make_float4(1.f, 1.f, 1.f, 1.f);
            fp16x4 oh;
            oh[0] = (_Float16)(h.x * inv_rms_next * wn.x);
            oh[1] = (_Float16)(h.y * inv_rms_next * wn.y);
            oh[2] = (_Float16)(h.z * inv_rms_next * wn.z);
            oh[3] = (_Float16)(h.w * inv_rms_next * wn.w);
            n4[i] = __builtin_bit_cast(uint2, oh);
            gs = float(oh[0]) + float(oh[1]) + float(oh[2]) + float(oh[3]);
        }
        if (x_sum != nullptr) {
            gs += __shfl_xor(gs, 4);
            gs += __shfl_xor(gs, 2);
            gs += __shfl_xor(gs, 1);
            if ((i & 7) == 0 && i < n_vec) x_sum[i >> 3] = gs;
        }
    }
}

// ============================================================================
// 3. Fused QK-RMSNorm + RoPE (NORM / NEOX / NoPE) + KV-Cache Write
//    Handles BOTH:
//      - Muse-Glimmer (fused QKVG buffer [M, 8704], n_q=32, n_kv=2, hd=128, NORM on SWA, NoPE on Full)
//      - DFlash-2     (fused QKV  buffer [M, 6144], n_q=32, n_kv=8, hd=128, NEOX on all layers)
//    KV cache layout (Astra 6.3 Section 1.5):
//      K_cache[kv_head][slot][128] FP16, V_cache[kv_head][slot][128] FP16
//      where slot_stride = kv_cap (e.g. 2304 + 32 = 2336 for SWA, max_ctx for Full).
//      If `use_tail == true`: writes K, V into slots `ring_cap + m` (uncommitted verification/draft tail!).
//      Else if `ring_cap > 0`: writes K, V into slots `(start_pos + m) % ring_cap`.
//      Else (full layer): writes K, V into slots `start_pos + m`.
//
//    Grid: (n_q + n_kv, M), Block: 32 (1 wave32 per head, 4 dims per lane -> 128 dims!).
// ============================================================================
enum RopeMode : int {
    ROPE_NONE = 0, // NoPE (Muse full attention layers: il % 4 == 3)
    ROPE_NORM = 1, // Interleaved pairs (2i, 2i+1) - GGML rope_type = 0 (Muse SWA layers)
    ROPE_NEOX = 2, // Split-half (i, i + 64)       - GGML rope_type = 2 (DFlash-2 layers)
};

__global__ __launch_bounds__(32)
void kernel_qk_norm_rope_kv_write(
    const __half* __restrict__ qkvg,        // [M, row_stride] FP16
    const float*  __restrict__ q_norm_w,    // [128] FP32
    const float*  __restrict__ k_norm_w,    // [128] FP32
    __half*       __restrict__ q_out,       // [M, n_q, 128] FP16
    __half*       __restrict__ k_cache,     // [n_kv, cache_stride, 128] FP16
    __half*       __restrict__ v_cache,     // [n_kv, cache_stride, 128] FP16
    int M, int row_stride, int n_q, int n_kv,
    int start_pos, int cache_stride, int ring_cap, bool use_tail,
    int rope_mode, float rope_theta, float eps, int rope_origin=0) {
    const int head_idx = blockIdx.x; // 0 .. n_q + n_kv - 1
    const int m        = blockIdx.y; // 0 .. M - 1
    const int lane     = threadIdx.x; // 0..31

    const __half* row_ptr = qkvg + (int64_t)m * row_stride;
    const int pos = start_pos + m;

    const bool is_q = (head_idx < n_q);
    const int  h    = is_q ? head_idx : (head_idx - n_q);

    const __half* src = is_q
        ? (row_ptr + h * 128)
        : (row_ptr + n_q * 128 + h * 128);
    const float* nw = is_q ? q_norm_w : k_norm_w;

    // Load 4 elements per lane so both NORM (2 pairs) and NEOX (2 split-half pairs) need ZERO cross-lane shuffle!
    //   For ROPE_NORM: lane l owns pairs (2*l, 2*l+1) AND (64 + 2*l, 64 + 2*l + 1) -> pair indices p0 = l, p1 = l + 32!
    //   For ROPE_NEOX: lane l owns split pairs (l, l + 64) AND (l + 32, l + 96)     -> pair indices p0 = l, p1 = l + 32!
    //   For ROPE_NONE: same indexing as NEOX!
    int i0, i1, i2, i3;
    if (rope_mode == ROPE_NORM) {
        i0 = 2 * lane;      i1 = 2 * lane + 1;
        i2 = 64 + 2 * lane; i3 = 64 + 2 * lane + 1;
    } else {
        i0 = lane;          i1 = lane + 64;
        i2 = lane + 32;     i3 = lane + 96;
    }

    float v0 = __half2float(src[i0]);
    float v1 = __half2float(src[i1]);
    float v2 = __half2float(src[i2]);
    float v3 = __half2float(src[i3]);

    // Head RMSNorm across all 128 dims (wave32 reduce)
    float sq = v0 * v0 + v1 * v1 + v2 * v2 + v3 * v3;
    for (int off = 16; off > 0; off >>= 1) sq += __shfl_xor(sq, off);
    float inv_rms = rsqrtf(sq * (1.0f / 128.0f) + eps);

    v0 = v0 * inv_rms * nw[i0];
    v1 = v1 * inv_rms * nw[i1];
    v2 = v2 * inv_rms * nw[i2];
    v3 = v3 * inv_rms * nw[i3];

    if (rope_mode != ROPE_NONE) {
        // Pair 0: freq index p0 = lane (0..31)
        float freq0 = powf(rope_theta, -2.0f * float(lane) / 128.0f);
        float ang0  = float(pos-rope_origin) * freq0;
        float c0, s0;
        sincosf(ang0, &s0, &c0);
        float r0 = v0 * c0 - v1 * s0;
        float r1 = v0 * s0 + v1 * c0;
        v0 = r0; v1 = r1;

        // Pair 1: freq index p1 = lane + 32 (32..63)
        float freq1 = powf(rope_theta, -2.0f * float(lane + 32) / 128.0f);
        float ang1  = float(pos-rope_origin) * freq1;
        float c1, s1;
        sincosf(ang1, &s1, &c1);
        float r2 = v2 * c1 - v3 * s1;
        float r3 = v2 * s1 + v3 * c1;
        v2 = r2; v3 = r3;
    }

    if (is_q) {
        __half* dst = q_out + ((int64_t)m * n_q + h) * 128;
        dst[i0] = __float2half(v0);
        dst[i1] = __float2half(v1);
        dst[i2] = __float2half(v2);
        dst[i3] = __float2half(v3);
    } else {
        int slot = use_tail ? (ring_cap + m) : (ring_cap > 0 ? (pos % ring_cap) : pos);
        int64_t kv_off = ((int64_t)h * cache_stride + slot) * 128;
        __half* kd = k_cache + kv_off;
        kd[i0] = __float2half(v0);
        kd[i1] = __float2half(v1);
        kd[i2] = __float2half(v2);
        kd[i3] = __float2half(v3);

        // Also copy V[m, h, 0..127] directly into v_cache!
        const __half* vs = row_ptr + (n_q + n_kv) * 128 + h * 128;
        __half* vd = v_cache + kv_off;
        vd[i0] = vs[i0];
        vd[i1] = vs[i1];
        vd[i2] = vs[i2];
        vd[i3] = vs[i3];
    }
}

// DFlash-2 Context KV-only injection kernel (projects K+V from fused KV [M, 2*n_kv*128], applies k_norm + NEOX RoPE, writes ring!)
template<bool PACKED=false>
__global__ __launch_bounds__(32)
void kernel_dflash_kv_inject_write(
    const __half* __restrict__ kv_buf,      // [M, 2 * n_kv * 128] FP16 (K then V)
    const float*  __restrict__ k_norm_w,    // [128] FP32
    __half*       __restrict__ k_cache,     // [n_kv, cache_stride, 128] FP16
    __half*       __restrict__ v_cache,     // [n_kv, cache_stride, 128] FP16
    int M, int n_kv, int start_pos, int cache_stride, int ring_cap,
    float rope_theta, float eps, const BatchStep* batch=nullptr) {
    const int h    = blockIdx.x; // 0 .. n_kv - 1
    const int m    = blockIdx.y; // 0 .. M - 1
    const int lane = threadIdx.x;
    const int pos  = PACKED ? batch->prefix+batch->lane[m].seen : start_pos+m;

    const __half* row_ptr = kv_buf + (int64_t)m * (2 * n_kv * 128);
    const __half* ks = row_ptr + h * 128;
    const __half* vs = row_ptr + n_kv * 128 + h * 128;

    int i0 = lane, i1 = lane + 64, i2 = lane + 32, i3 = lane + 96;
    float v0 = __half2float(ks[i0]);
    float v1 = __half2float(ks[i1]);
    float v2 = __half2float(ks[i2]);
    float v3 = __half2float(ks[i3]);

    float sq = v0 * v0 + v1 * v1 + v2 * v2 + v3 * v3;
    for (int off = 16; off > 0; off >>= 1) sq += __shfl_xor(sq, off);
    float inv_rms = rsqrtf(sq * (1.0f / 128.0f) + eps);

    v0 = v0 * inv_rms * k_norm_w[i0];
    v1 = v1 * inv_rms * k_norm_w[i1];
    v2 = v2 * inv_rms * k_norm_w[i2];
    v3 = v3 * inv_rms * k_norm_w[i3];

    float freq0 = powf(rope_theta, -2.0f * float(lane) / 128.0f);
    float c0, s0; sincosf(float(pos) * freq0, &s0, &c0);
    float r0 = v0 * c0 - v1 * s0, r1 = v0 * s0 + v1 * c0;

    float freq1 = powf(rope_theta, -2.0f * float(lane + 32) / 128.0f);
    float c1, s1; sincosf(float(pos) * freq1, &s1, &c1);
    float r2 = v2 * c1 - v3 * s1, r3 = v2 * s1 + v3 * c1;

    int slot = PACKED ? batch_slot(batch,m,pos,ring_cap) : (ring_cap > 0) ? (pos % ring_cap) : pos;
    int64_t kv_off = ((int64_t)h * cache_stride + slot) * 128;
    __half* kd = k_cache + kv_off;
    __half* vd = v_cache + kv_off;
    kd[i0] = __float2half(r0); kd[i1] = __float2half(r1);
    kd[i2] = __float2half(r2); kd[i3] = __float2half(r3);
    vd[i0] = vs[i0]; vd[i1] = vs[i1]; vd[i2] = vs[i2]; vd[i3] = vs[i3];
}

// Commit `n_accept` accepted tokens from SWA uncommitted tail [ring_cap .. ring_cap + n_accept - 1]
// into ring slots `(commit_pos + i) % ring_cap` across all SWA layers in ONE tiny launch!
__global__ void kernel_commit_swa_tail(
    __half** __restrict__ k_caches, // array of `n_swa_layers` device pointers
    __half** __restrict__ v_caches,
    int n_swa_layers, int n_kv, int cache_stride, int ring_cap,
    int commit_pos, int n_accept) {
    int layer_idx = blockIdx.x;
    int kv_h      = blockIdx.y;
    int idx       = threadIdx.x; // 0..127
    if (layer_idx >= n_swa_layers || kv_h >= n_kv) return;

    __half* kc = k_caches[layer_idx] + (int64_t)kv_h * cache_stride * 128;
    __half* vc = v_caches[layer_idx] + (int64_t)kv_h * cache_stride * 128;
    for (int i = 0; i < n_accept; ++i) {
        int dst_slot = (commit_pos + i) % ring_cap;
        int src_slot = ring_cap + i;
        kc[dst_slot * 128 + idx] = kc[src_slot * 128 + idx];
        vc[dst_slot * 128 + idx] = vc[src_slot * 128 + idx];
    }
}

// ============================================================================
// 4. Astra 6.3 Wave32 Multi-Row Split-K Flash Attention (head_dim=128)
//    - 4 wave32s / WG = 128 threads, sharing 1 KV head (4 Q heads per WG!).
//    - Each wave owns 1 Q head and QR adjacent query rows (QR = 1, 2, or 4).
//    - Cooperatively stages 32-key K/V tiles (16,384 B) in LDS -> 4 Q heads x QR rows
//      reuse EVERY K/V vector loaded from VRAM (up to 16x reuse per WG!).
//    - Supports:
//      * Causal (Muse) & Non-Causal (DFlash-2)
//      * Sliding Window (`window > 0`) & Full Attention (`window == 0`)
//      * Ring buffer + Uncommitted Tail (`pos < committed_len ? pos % ring_cap : ring_cap + (pos - committed_len)`)
//    - Grid: (ceil(M / QR), n_q / 4, splits)
//    - Partial buffers:
//      * part_m[splits, M, n_q] FP32
//      * part_l[splits, M, n_q] FP32
//      * part_O[splits, M, n_q, 128] FP32
// ============================================================================
template <int QR>
__global__ __launch_bounds__(128)
void kernel_flash_attn_splitk(
    const __half* __restrict__ Q,       // [M, n_q, 128] FP16
    const __half* __restrict__ K_cache, // [n_kv, cache_stride, 128] FP16
    const __half* __restrict__ V_cache, // [n_kv, cache_stride, 128] FP16
    float*        __restrict__ part_m,  // [splits, M, n_q]
    float*        __restrict__ part_l,  // [splits, M, n_q]
    float*        __restrict__ part_O,  // [splits, M, n_q, 128]
    int M, int n_q, int n_kv, int cache_stride, int ring_cap,
    int committed_len, int q_start_pos, int total_keys,
    int window, bool causal, bool use_tail, float scale, int splits) {
    constexpr int KV_TILE = 32;
    const int tid    = threadIdx.x; // 0..127
    const int wave   = tid >> 5;    // 0..3
    const int lane   = tid & 31;    // 0..31 (owns dims lane*4 .. lane*4+3)

    const int r_base = blockIdx.x * QR;
    const int q_grp  = blockIdx.y;  // 0 .. n_q/4 - 1
    const int split  = blockIdx.z;  // 0 .. splits - 1

    const int qh     = q_grp * 4 + wave;
    const int gqa    = n_q / n_kv;
    const int kvh    = qh / gqa;

    // Determine visible key range union for this WG's [r_base .. r_base + QR - 1]
    const int r_last = min(M - 1, r_base + QR - 1);
    const int max_pos = q_start_pos + r_last;
    const int min_pos = q_start_pos + r_base;

    int key_lo = (window > 0) ? max(0, min_pos - (window - 1)) : 0;
    int key_hi = causal ? min(total_keys, max_pos + 1) : total_keys;
    if (window > 0 && !causal) {
        // Non-causal SWA (DFlash-2): sees cached prefix [max(0, committed_len - (window - 1)), committed_len) + entire block!
        key_lo = max(0, committed_len - (window - 1));
        key_hi = total_keys;
    }

    const int vis_len = max(0, key_hi - key_lo);
    const int s_beg   = key_lo + (vis_len * split) / splits;
    const int s_end   = key_lo + (vis_len * (split + 1)) / splits;

    // Load Q[r_base + r, qh, lane*4..+3] into registers (scaled!)
    float q_reg[QR][4];
    #pragma unroll
    for (int r = 0; r < QR; ++r) {
        int gr = r_base + r;
        if (gr < M && qh < n_q) {
            const __half* qp = Q + ((int64_t)gr * n_q + qh) * 128 + lane * 4;
            fp16x4 qh4 = __builtin_bit_cast(fp16x4, *reinterpret_cast<const uint2*>(qp));
            q_reg[r][0] = float(qh4[0]) * scale;
            q_reg[r][1] = float(qh4[1]) * scale;
            q_reg[r][2] = float(qh4[2]) * scale;
            q_reg[r][3] = float(qh4[3]) * scale;
        } else {
            q_reg[r][0] = q_reg[r][1] = q_reg[r][2] = q_reg[r][3] = 0.0f;
        }
    }

    float m_run[QR], l_run[QR], o_reg[QR][4];
    #pragma unroll
    for (int r = 0; r < QR; ++r) {
        m_run[r] = -1e30f;
        l_run[r] = 0.0f;
        o_reg[r][0] = o_reg[r][1] = o_reg[r][2] = o_reg[r][3] = 0.0f;
    }

    // Shared memory staging for 32 keys of K and V (32 x 128 FP16 each = 16,384 B total)
    __shared__ __half sK[KV_TILE][128];
    __shared__ __half sV[KV_TILE][128];

    const __half* k_head = K_cache + (int64_t)kvh * cache_stride * 128;
    const __half* v_head = V_cache + (int64_t)kvh * cache_stride * 128;

    for (int kt = s_beg; kt < s_end; kt += KV_TILE) {
        const int n_tile = min(KV_TILE, s_end - kt);

        // Cooperatively load n_tile K and V vectors (each thread loads 1 uint4 = 8 FP16 -> 16 threads/vec -> 8 vecs/iter)
        for (int idx = tid; idx < n_tile * 16; idx += 128) {
            int j   = idx >> 4;        // 0 .. n_tile - 1
            int d8  = (idx & 15) << 3; // 0, 8, ..., 120
            int pos = kt + j;
            int slot;
            if (use_tail && pos >= committed_len) {
                slot = ring_cap + (pos - committed_len);
            } else {
                slot = (ring_cap > 0) ? (pos % ring_cap) : pos;
            }
            *reinterpret_cast<uint4*>(&sK[j][d8]) = *reinterpret_cast<const uint4*>(k_head + (int64_t)slot * 128 + d8);
            *reinterpret_cast<uint4*>(&sV[j][d8]) = *reinterpret_cast<const uint4*>(v_head + (int64_t)slot * 128 + d8);
        }
        __syncthreads();

        // Compute QK scores + online softmax + PV accumulate for each key j in 0..n_tile-1
        for (int j = 0; j < n_tile; ++j) {
            int k_pos = kt + j;
            fp16x4 kh4 = __builtin_bit_cast(fp16x4, *reinterpret_cast<const uint2*>(&sK[j][lane * 4]));
            fp16x4 vh4 = __builtin_bit_cast(fp16x4, *reinterpret_cast<const uint2*>(&sV[j][lane * 4]));
            float k0 = float(kh4[0]), k1 = float(kh4[1]), k2 = float(kh4[2]), k3 = float(kh4[3]);
            float v0 = float(vh4[0]), v1 = float(vh4[1]), v2 = float(vh4[2]), v3 = float(vh4[3]);

            #pragma unroll
            for (int r = 0; r < QR; ++r) {
                int gr = r_base + r;
                if (gr >= M) continue;
                int q_pos = q_start_pos + gr;
                bool valid = true;
                if (causal) {
                    if (k_pos > q_pos) valid = false;
                    if (window > 0 && k_pos < q_pos - (window - 1)) valid = false;
                }
                if (!valid) continue;

                float dot = q_reg[r][0] * k0 + q_reg[r][1] * k1 + q_reg[r][2] * k2 + q_reg[r][3] * k3;
                // Wave32 sum
                dot += __shfl_xor(dot, 16);
                dot += __shfl_xor(dot, 8);
                dot += __shfl_xor(dot, 4);
                dot += __shfl_xor(dot, 2);
                dot += __shfl_xor(dot, 1);

                float m_new = fmaxf(m_run[r], dot);
                float exp_old = (m_run[r] <= -1e29f) ? 0.0f : fast_exp(m_run[r] - m_new);
                float p       = fast_exp(dot - m_new);
                l_run[r]      = l_run[r] * exp_old + p;
                o_reg[r][0]   = o_reg[r][0] * exp_old + p * v0;
                o_reg[r][1]   = o_reg[r][1] * exp_old + p * v1;
                o_reg[r][2]   = o_reg[r][2] * exp_old + p * v2;
                o_reg[r][3]   = o_reg[r][3] * exp_old + p * v3;
                m_run[r]      = m_new;
            }
        }
        __syncthreads();
    }

    // Store partials for (split, gr, qh)
    #pragma unroll
    for (int r = 0; r < QR; ++r) {
        int gr = r_base + r;
        if (gr < M && qh < n_q) {
            int64_t idx_sm = ((int64_t)split * M + gr) * n_q + qh;
            if (lane == 0) {
                part_m[idx_sm] = m_run[r];
                part_l[idx_sm] = l_run[r];
            }
            float* po = part_O + idx_sm * 128 + lane * 4;
            po[0] = o_reg[r][0];
            po[1] = o_reg[r][1];
            po[2] = o_reg[r][2];
            po[3] = o_reg[r][3];
        }
    }
}

// One work group per query and head. Share the split statistics instead
// of reloading all of them for each of 128 output channels. Preserve the
// ascending split order for both weighted sums. An empty split can contain
// uninitialized data in its output buffer, so skip the read entirely.
constexpr int max_attention_splits = 256;
__global__ __launch_bounds__(128)
void kernel_flash_attn_merge(
    const float* __restrict__ maxima, const float* __restrict__ sums,
    const float* __restrict__ partial, __half* __restrict__ out,
    int M, int n_q, int splits, const __half* __restrict__ gates=nullptr,
    float* __restrict__ xsum=nullptr, int pitch=0, int offset=0) {
    const int d=threadIdx.x, lane=d&31;
    const int qh=blockIdx.x, m=blockIdx.y;
    const int index=m*n_q+qh, stride=M*n_q;
    __shared__ float weights[max_attention_splits], den[max_attention_splits], wave[4];
    float local_max=-1e30f;
    float h[max_attention_splits/128], s[max_attention_splits/128];
    #pragma unroll
    for(int j=0; j<max_attention_splits; j+=128) {
        const int i=j+d;
        const int pos=index+i*stride;
        h[j/128]=i<splits ? maxima[pos] : -1e30f;
        s[j/128]=i<splits ? sums[pos] : 0.f;
        local_max=fmaxf(local_max,h[j/128]);
    }
    #pragma unroll
    for(int i=16; i; i>>=1) local_max=fmaxf(local_max,__shfl_xor(local_max,i));
    if(!lane) wave[d>>5]=local_max;
    __syncthreads();
    const float high=fmaxf(fmaxf(wave[0],wave[1]),fmaxf(wave[2],wave[3]));
    #pragma unroll
    for(int j=0; j<max_attention_splits; j+=128) {
        weights[j+d]=h[j/128]>-1e29f ? fast_exp(h[j/128]-high) : 0.f;
        den[j+d]=s[j/128];
    }
    __syncthreads();
    float denom=0, acc=0;
    for(int i=0; i<splits; i+=8) {
        #pragma unroll
        for(int j=0; j<8; ++j) {
            if(i+j<splits) {
                const float w=weights[i+j];
                denom+=w*den[i+j];
                if(w!=0) acc+=w*partial[(index+(i+j)*stride)*128+d];
            }
        }
    }
    const int flat=qh*128+d;
    float z=denom>0 ? acc/denom : 0.f;
    if(gates) z*=1.f/(1.f+fast_exp(-__half2float(gates[m*pitch+offset+flat])));
    const __half result=__float2half(z);
    out[index*128+d]=result;
    if(xsum) {
        float a=__half2float(result);
        #pragma unroll
        for(int i=16; i; i>>=1) a+=__shfl_xor(a,i);
        if(!lane) xsum[index*4+(d>>5)]=a;
    }
}

// ============================================================================
// 5. High-Speed Bank-Conflict-Free KV_TILE=32 4-Q-Head GQA WMMA Prefill Flash Attention!
//    - Q kept in registers `q_frags[8]` (zero sQ LDS overhead!)
//    - sK[32][136] (+8 halfs padding = 272B stride -> eliminates 16-way LDS bank conflicts!)
//    - sVT[128][40] (+8 halfs padding = 80B stride -> minimum 2-way ds_load_b128!)
//    - Hardware single-cycle v_exp_f32 (`fast_exp2` with `scale * log2(e)`)!
// ============================================================================
__global__ __launch_bounds__(128)
void kernel_flash_attn_prefill_wmma(
    const __half* __restrict__ Q,
    const __half* __restrict__ K_cache,
    const __half* __restrict__ V_cache,
    __half*       __restrict__ out,
    int M, int n_q, int n_kv, int cache_stride, int ring_cap,
    int q_start_pos, int total_keys, int window, float scale,
    const __half* __restrict__ qkvg = nullptr, int qkvg_stride = 8704, int gate_offset = 4608) {
    constexpr int Q_TILE  = 16;
    constexpr int KV_TILE = 32;

    const int tid  = threadIdx.x;
    const int wave = tid >> 5;
    const int lane = tid & 31;
    const int l    = lane & 15;
    const int h    = lane >> 4;

    const int q_blk = blockIdx.x * Q_TILE;
    if (q_blk >= M) return;
    const int qh  = blockIdx.y * 4 + wave;
    const int kvh = qh / (n_q / n_kv);

    // Preload Q[q_blk + l, qh, 0..127] scaled by (scale * log2(e)) directly into registers!
    const float scale_log2 = scale * 1.4426950408889634f;
    fp16x16 q_frags[8];
    {
        int gm = min(M - 1, q_blk + l);
        const __half* qp = Q + ((int64_t)gm * n_q + qh) * 128;
        const _Float16 sc_h = (_Float16)scale_log2;
        #pragma unroll
        for (int kt = 0; kt < 8; ++kt) {
            fp16x8 h0, h1;
            __builtin_memcpy(&h0, qp + kt * 16 + 0, 16);
            __builtin_memcpy(&h1, qp + kt * 16 + 8, 16);
            #pragma unroll
            for (int d = 0; d < 8; ++d) {
                q_frags[kt][d]     = h0[d] * sc_h;
                q_frags[kt][d + 8] = h1[d] * sc_h;
            }
        }
    }

    float m_run[8], l_run[8];
    fp32x8 o_acc[8];
    #pragma unroll
    for (int i = 0; i < 8; ++i) {
        m_run[i] = -1e30f;
        l_run[i] = 0.0f;
        o_acc[i] = {0.f,0.f,0.f,0.f,0.f,0.f,0.f,0.f};
    }

    // Bank-conflict-free 16-byte aligned LDS (Total = 8,704 + 10,240 + 3,072 = 22,016 B -> 2-3 WGs/WGP!)
    alignas(16) __shared__ __half sK[KV_TILE][136];
    alignas(16) __shared__ __half sVT[128][40];
    alignas(16) __shared__ __half sP[4][16][24];

    const int blk_first_pos = q_start_pos + q_blk;
    const int blk_last_pos  = q_start_pos + min(M - 1, q_blk + Q_TILE - 1);
    const int key_lo = (window > 0) ? max(0, blk_first_pos - (window - 1)) : 0;
    const int key_hi = min(total_keys, blk_last_pos + 1);

    const __half* k_head = K_cache + (int64_t)kvh * cache_stride * 128;
    const __half* v_head = V_cache + (int64_t)kvh * cache_stride * 128;

    for (int k0 = key_lo; k0 < key_hi; k0 += KV_TILE) {
        const int n_kv_cur = min(KV_TILE, key_hi - k0);

        for (int idx = tid; idx < KV_TILE * 16; idx += 128) {
            int j  = idx >> 4;
            int d8 = (idx & 15) << 3;
            __half kh[8] = {}, vh[8] = {};
            if (j < n_kv_cur) {
                int k_pos = k0 + j;
                int slot = (ring_cap > 0) ? (k_pos % ring_cap) : k_pos;
                __builtin_memcpy(kh, k_head + (int64_t)slot * 128 + d8, 16);
                __builtin_memcpy(vh, v_head + (int64_t)slot * 128 + d8, 16);
            }
            __builtin_memcpy(&sK[j][d8], kh, 16);
            #pragma unroll
            for (int u = 0; u < 8; ++u) sVT[d8 + u][j] = vh[u];
        }
        __syncthreads();

        // Check if ALL 32 keys are strictly inside the causal+SWA window (fast unmasked path!)
        const bool all_valid_tile = (n_kv_cur == KV_TILE) &&
                                    (k0 + KV_TILE - 1 <= blk_first_pos) &&
                                    (window == 0 || k0 >= blk_last_pos - (window - 1));

        #pragma unroll
        for (int sub = 0; sub < 2; ++sub) {
            int k_sub0 = k0 + sub * 16;
            if (k_sub0 >= key_hi) break;
            int n_sub = min(16, key_hi - k_sub0);

            fp32x8 s_acc = {0.f,0.f,0.f,0.f,0.f,0.f,0.f,0.f};
            const __half* sk_row = &sK[sub * 16 + l][0];
            #pragma unroll
            for (int kt = 0; kt < 8; ++kt) {
                fp16x8 k0h, k1h;
                __builtin_memcpy(&k0h, sk_row + kt * 16 + 0, 16);
                __builtin_memcpy(&k1h, sk_row + kt * 16 + 8, 16);
                fp16x16 k_frag;
                #pragma unroll
                for (int d = 0; d < 8; ++d) { k_frag[d] = k0h[d]; k_frag[d + 8] = k1h[d]; }
                s_acc = __builtin_amdgcn_wmma_f32_16x16x16_f16_w32(q_frags[kt], k_frag, s_acc);
            }

            const int k_pos = k_sub0 + l;
            #pragma unroll
            for (int i = 0; i < 8; ++i) {
                int local_r = 2 * i + h;
                int gr      = q_blk + local_r;
                float s_val = s_acc[i];
                bool valid = true;
                if (!all_valid_tile) {
                    int q_pos = q_start_pos + gr;
                    valid = (gr < M) && (l < n_sub) && (k_pos <= q_pos) &&
                            (window == 0 || k_pos >= q_pos - (window - 1));
                    if (!valid) s_val = -1e30f;
                }

                float rmax = s_val;
                rmax = fmaxf(rmax, __shfl_xor(rmax, 8));
                rmax = fmaxf(rmax, __shfl_xor(rmax, 4));
                rmax = fmaxf(rmax, __shfl_xor(rmax, 2));
                rmax = fmaxf(rmax, __shfl_xor(rmax, 1));

                float m_new   = fmaxf(m_run[i], rmax);
                float exp_old = (m_run[i] <= -1e29f || m_new <= -1e29f) ? 0.0f : fast_exp2(m_run[i] - m_new);
                float p_val   = (valid && m_new > -1e29f) ? fast_exp2(s_val - m_new) : 0.0f;

                float psum = p_val;
                psum += __shfl_xor(psum, 8);
                psum += __shfl_xor(psum, 4);
                psum += __shfl_xor(psum, 2);
                psum += __shfl_xor(psum, 1);

                l_run[i] = l_run[i] * exp_old + psum;
                m_run[i] = m_new;

                #pragma unroll
                for (int dt = 0; dt < 8; ++dt) o_acc[dt][i] *= exp_old;

                sP[wave][local_r][l] = __float2half(p_val);
            }
            __syncthreads();

            fp16x8 p0h, p1h;
            __builtin_memcpy(&p0h, &sP[wave][l][0], 16);
            __builtin_memcpy(&p1h, &sP[wave][l][8], 16);
            fp16x16 p_frag;
            #pragma unroll
            for (int k = 0; k < 8; ++k) { p_frag[k] = p0h[k]; p_frag[k + 8] = p1h[k]; }

            #pragma unroll
            for (int dt = 0; dt < 8; ++dt) {
                int dim_col = dt * 16 + l;
                fp16x8 v0h, v1h;
                __builtin_memcpy(&v0h, &sVT[dim_col][sub * 16 + 0], 16);
                __builtin_memcpy(&v1h, &sVT[dim_col][sub * 16 + 8], 16);
                fp16x16 v_frag;
                #pragma unroll
                for (int k = 0; k < 8; ++k) { v_frag[k] = v0h[k]; v_frag[k + 8] = v1h[k]; }
                o_acc[dt] = __builtin_amdgcn_wmma_f32_16x16x16_f16_w32(p_frag, v_frag, o_acc[dt]);
            }
            __syncthreads();
        }
    }

    #pragma unroll
    for (int i = 0; i < 8; ++i) {
        int gr = q_blk + 2 * i + h;
        if (gr < M) {
            float inv_l = (l_run[i] > 0.0f) ? (1.0f / l_run[i]) : 0.0f;
            __half* dst = out + ((int64_t)gr * n_q + qh) * 128;
            const __half* gate_row = qkvg ? (qkvg + (int64_t)gr * qkvg_stride + gate_offset + qh * 128) : nullptr;
            #pragma unroll
            for (int dt = 0; dt < 8; ++dt) {
                int d = dt * 16 + l;
                float val = o_acc[dt][i] * inv_l;
                if (gate_row != nullptr) {
                    float gv = __half2float(gate_row[d]);
                    val *= 1.0f / (1.0f + fast_exp(-gv));
                }
                dst[d] = __float2half(val);
            }
        }
    }
}

// ============================================================================
// 5b. All-in-One Single-Kernel M=1 QK-Norm + RoPE + KV-Cache Write +
//     8-Wave Split-K Flash Attention + Fused Sigmoid Gate + x_sum!
//     Eliminates ALL 52 QK-RoPE launches + ALL 52 merge/gate launches + 100% of d_q_rot_ traffic!
//     Zero race: only WG qh == kvh * gqa writes K_cache[kvh][slot], while every WG attends
//     to pos == q_pos directly from its own LDS copy (sK_cur, sV_cur)!
//     Grid: (n_q), Block: 256 (8 waves).
// ============================================================================
__global__ __launch_bounds__(256)
void kernel_m1_qk_rope_kv_attn_gated_g(
    const __half*   __restrict__ qkvg,       // [1, 8704]
    const float*    __restrict__ q_norm_w,   // [128]
    const float*    __restrict__ k_norm_w,   // [128]
    __half*         __restrict__ K_cache,    // [n_kv, cache_stride, 128]
    __half*         __restrict__ V_cache,    // [n_kv, cache_stride, 128]
    __half*         __restrict__ gated_out,  // [1, 4096]
    float*          __restrict__ x_sum,      // [128] (4096 / 32)
    const StepMeta* __restrict__ meta,
    int n_q, int n_kv, int cache_stride, int ring_cap, int window,
    int rope_mode, float rope_theta, float eps, float scale) {
    constexpr int N_WAVES = 8;
    const int qh   = blockIdx.x;
    const int gqa  = n_q / n_kv;
    const int kvh  = qh / gqa;
    const int tid  = threadIdx.x;
    const int wave = tid >> 5;
    const int lane = tid & 31;

    const int q_pos      = meta->start_pos;
    const int total_keys = meta->total_keys;

    __shared__ __half sQ[128];
    __shared__ __half sK_cur[128];
    __shared__ __half sV_cur[128];
    __shared__ float  s_m[N_WAVES];
    __shared__ float  s_l[N_WAVES];
    __shared__ float  s_o[N_WAVES][128];

    // Wave 0 computes Q-norm + RoPE -> sQ[128]
    // Wave 1 computes K-norm + RoPE -> sK_cur[128], V -> sV_cur[128], and stores KV cache if first Q head in GQA group!
    if (wave < 2) {
        int i0, i1, i2, i3;
        if (rope_mode == ROPE_NORM) {
            i0 = 2 * lane;      i1 = 2 * lane + 1;
            i2 = 64 + 2 * lane; i3 = 64 + 2 * lane + 1;
        } else {
            i0 = lane;          i1 = lane + 64;
            i2 = lane + 32;     i3 = lane + 96;
        }
        const __half* src = (wave == 0) ? (qkvg + qh * 128) : (qkvg + n_q * 128 + kvh * 128);
        const float*  nw  = (wave == 0) ? q_norm_w : k_norm_w;

        float v0 = __half2float(src[i0]);
        float v1 = __half2float(src[i1]);
        float v2 = __half2float(src[i2]);
        float v3 = __half2float(src[i3]);

        float sq = v0 * v0 + v1 * v1 + v2 * v2 + v3 * v3;
        for (int off = 16; off > 0; off >>= 1) sq += __shfl_xor(sq, off);
        float inv_rms = rsqrtf(sq * (1.0f / 128.0f) + eps);

        v0 = v0 * inv_rms * nw[i0];
        v1 = v1 * inv_rms * nw[i1];
        v2 = v2 * inv_rms * nw[i2];
        v3 = v3 * inv_rms * nw[i3];

        if (rope_mode != ROPE_NONE) {
            float freq0 = powf(rope_theta, -2.0f * float(lane) / 128.0f);
            float c0, s0;
            sincosf(float(q_pos) * freq0, &s0, &c0);
            float r0 = v0 * c0 - v1 * s0;
            float r1 = v0 * s0 + v1 * c0;
            v0 = r0; v1 = r1;

            float freq1 = powf(rope_theta, -2.0f * float(lane + 32) / 128.0f);
            float c1, s1;
            sincosf(float(q_pos) * freq1, &s1, &c1);
            float r2 = v2 * c1 - v3 * s1;
            float r3 = v2 * s1 + v3 * c1;
            v2 = r2; v3 = r3;
        }

        __half h0 = __float2half(v0), h1 = __float2half(v1);
        __half h2 = __float2half(v2), h3 = __float2half(v3);

        if (wave == 0) {
            sQ[i0] = h0; sQ[i1] = h1; sQ[i2] = h2; sQ[i3] = h3;
        } else {
            sK_cur[i0] = h0; sK_cur[i1] = h1; sK_cur[i2] = h2; sK_cur[i3] = h3;
            const __half* vs = qkvg + (n_q + n_kv) * 128 + kvh * 128;
            fp16x4 vh4;
            __builtin_memcpy(&vh4, vs + lane * 4, 8);
            __builtin_memcpy(&sV_cur[lane * 4], &vh4, 8);

            if (qh == kvh * gqa) {
                int slot = (ring_cap > 0) ? (q_pos % ring_cap) : q_pos;
                int64_t kv_off = ((int64_t)kvh * cache_stride + slot) * 128;
                __half* kd = K_cache + kv_off;
                kd[i0] = h0; kd[i1] = h1; kd[i2] = h2; kd[i3] = h3;
                __builtin_memcpy(V_cache + kv_off + lane * 4, &vh4, 8);
            }
        }
    }
    __syncthreads();

    const int key_lo  = (window > 0) ? max(0, q_pos - (window - 1)) : 0;
    const int key_hi  = min(total_keys, q_pos + 1);
    const int vis_len = max(0, key_hi - key_lo);
    const int s_beg   = key_lo + (vis_len * wave) / N_WAVES;
    const int s_end   = key_lo + (vis_len * (wave + 1)) / N_WAVES;

    const float sc_log2 = scale * 1.4426950408889634f;
    fp16x4 qh4;
    __builtin_memcpy(&qh4, &sQ[lane * 4], 8);
    float q0 = float(qh4[0]) * sc_log2, q1 = float(qh4[1]) * sc_log2;
    float q2 = float(qh4[2]) * sc_log2, q3 = float(qh4[3]) * sc_log2;

    float m_run = -1e30f, l_run = 0.0f;
    float o0 = 0.f, o1 = 0.f, o2 = 0.f, o3 = 0.f;

    const __half* k_head = K_cache + (int64_t)kvh * cache_stride * 128;
    const __half* v_head = V_cache + (int64_t)kvh * cache_stride * 128;

    for (int pos = s_beg; pos < s_end; ++pos) {
        fp16x4 kh4, vh4;
        if (pos == q_pos) {
            __builtin_memcpy(&kh4, &sK_cur[lane * 4], 8);
            __builtin_memcpy(&vh4, &sV_cur[lane * 4], 8);
        } else {
            int slot = (ring_cap > 0) ? (pos % ring_cap) : pos;
            __builtin_memcpy(&kh4, k_head + (int64_t)slot * 128 + lane * 4, 8);
            __builtin_memcpy(&vh4, v_head + (int64_t)slot * 128 + lane * 4, 8);
        }

        float dot = q0 * float(kh4[0]) + q1 * float(kh4[1]) + q2 * float(kh4[2]) + q3 * float(kh4[3]);
        dot += __shfl_xor(dot, 16);
        dot += __shfl_xor(dot, 8);
        dot += __shfl_xor(dot, 4);
        dot += __shfl_xor(dot, 2);
        dot += __shfl_xor(dot, 1);

        float m_new   = fmaxf(m_run, dot);
        float exp_old = (m_run <= -1e29f) ? 0.0f : fast_exp2(m_run - m_new);
        float p       = fast_exp2(dot - m_new);
        l_run = l_run * exp_old + p;
        o0    = o0 * exp_old + p * float(vh4[0]);
        o1    = o1 * exp_old + p * float(vh4[1]);
        o2    = o2 * exp_old + p * float(vh4[2]);
        o3    = o3 * exp_old + p * float(vh4[3]);
        m_run = m_new;
    }

    if (lane == 0) { s_m[wave] = m_run; s_l[wave] = l_run; }
    s_o[wave][lane * 4 + 0] = o0;
    s_o[wave][lane * 4 + 1] = o1;
    s_o[wave][lane * 4 + 2] = o2;
    s_o[wave][lane * 4 + 3] = o3;
    __syncthreads();

    if (tid < 128) {
        float m_max = -1e30f;
        #pragma unroll
        for (int w = 0; w < N_WAVES; ++w) m_max = fmaxf(m_max, s_m[w]);
        float l_sum = 0.0f, o_sum = 0.0f;
        if (m_max > -1e29f) {
            #pragma unroll
            for (int w = 0; w < N_WAVES; ++w) {
                if (s_m[w] > -1e29f) {
                    float fac = fast_exp2(s_m[w] - m_max);
                    l_sum += fac * s_l[w];
                    o_sum += fac * s_o[w][tid];
                }
            }
        }
        float res = (l_sum > 0.0f) ? (o_sum / l_sum) : 0.0f;
        int flat_d = qh * 128 + tid;
        float gv = __half2float(qkvg[4608 + flat_d]);
        res *= 1.0f / (1.0f + fast_exp(-gv));
        __half out_h = __float2half(res);
        gated_out[flat_d] = out_h;

        if (x_sum != nullptr) {
            float gs = __half2float(out_h);
            for (int off = 16; off > 0; off >>= 1) gs += __shfl_xor(gs, off);
            if ((tid & 31) == 0) x_sum[qh * 4 + (tid >> 5)] = gs;
        }
    }
}

// Legacy wrapper retained for non-fused paths if needed
__global__ __launch_bounds__(256)
void kernel_flash_attn_m1_fused_gated_g(
    const __half*   __restrict__ Q,
    const __half*   __restrict__ K_cache,
    const __half*   __restrict__ V_cache,
    const __half*   __restrict__ qkvg,       // [1, 8704] (gate at offset 4608)
    __half*         __restrict__ gated_out,  // [1, 4096]
    float*          __restrict__ x_sum,      // [128] (4096 / 32)
    const StepMeta* __restrict__ meta,
    int n_q, int n_kv, int cache_stride, int ring_cap, int window, float scale) {
    constexpr int N_WAVES = 8;
    const int qh   = blockIdx.x;
    const int kvh  = qh / (n_q / n_kv);
    const int tid  = threadIdx.x;
    const int wave = tid >> 5;
    const int lane = tid & 31;

    const int q_pos      = meta->start_pos;
    const int total_keys = meta->total_keys;
    const int key_lo     = (window > 0) ? max(0, q_pos - (window - 1)) : 0;
    const int key_hi     = min(total_keys, q_pos + 1);
    const int vis_len    = max(0, key_hi - key_lo);
    const int s_beg      = key_lo + (vis_len * wave) / N_WAVES;
    const int s_end      = key_lo + (vis_len * (wave + 1)) / N_WAVES;

    // Load Q[qh, lane*4 .. lane*4+3] scaled by scale*log2(e)
    const float sc_log2 = scale * 1.4426950408889634f;
    fp16x4 qh4;
    __builtin_memcpy(&qh4, Q + qh * 128 + lane * 4, 8);
    float q0 = float(qh4[0]) * sc_log2, q1 = float(qh4[1]) * sc_log2;
    float q2 = float(qh4[2]) * sc_log2, q3 = float(qh4[3]) * sc_log2;

    float m_run = -1e30f, l_run = 0.0f;
    float o0 = 0.f, o1 = 0.f, o2 = 0.f, o3 = 0.f;

    const __half* k_head = K_cache + (int64_t)kvh * cache_stride * 128;
    const __half* v_head = V_cache + (int64_t)kvh * cache_stride * 128;

    for (int pos = s_beg; pos < s_end; ++pos) {
        int slot = (ring_cap > 0) ? (pos % ring_cap) : pos;
        fp16x4 kh4, vh4;
        __builtin_memcpy(&kh4, k_head + (int64_t)slot * 128 + lane * 4, 8);
        __builtin_memcpy(&vh4, v_head + (int64_t)slot * 128 + lane * 4, 8);

        float dot = q0 * float(kh4[0]) + q1 * float(kh4[1]) + q2 * float(kh4[2]) + q3 * float(kh4[3]);
        dot += __shfl_xor(dot, 16);
        dot += __shfl_xor(dot, 8);
        dot += __shfl_xor(dot, 4);
        dot += __shfl_xor(dot, 2);
        dot += __shfl_xor(dot, 1);

        float m_new   = fmaxf(m_run, dot);
        float exp_old = (m_run <= -1e29f) ? 0.0f : fast_exp2(m_run - m_new);
        float p       = fast_exp2(dot - m_new);
        l_run = l_run * exp_old + p;
        o0    = o0 * exp_old + p * float(vh4[0]);
        o1    = o1 * exp_old + p * float(vh4[1]);
        o2    = o2 * exp_old + p * float(vh4[2]);
        o3    = o3 * exp_old + p * float(vh4[3]);
        m_run = m_new;
    }

    // Intra-WG reduction across the 8 waves in LDS (only 4.2 KB!)
    __shared__ float s_m[N_WAVES];
    __shared__ float s_l[N_WAVES];
    __shared__ float s_o[N_WAVES][128];

    if (lane == 0) { s_m[wave] = m_run; s_l[wave] = l_run; }
    s_o[wave][lane * 4 + 0] = o0;
    s_o[wave][lane * 4 + 1] = o1;
    s_o[wave][lane * 4 + 2] = o2;
    s_o[wave][lane * 4 + 3] = o3;
    __syncthreads();

    // First 128 threads (4 waves) reduce the 8 splits, apply sigmoid(gate), write gated_out & x_sum!
    if (tid < 128) {
        float m_max = -1e30f;
        #pragma unroll
        for (int w = 0; w < N_WAVES; ++w) m_max = fmaxf(m_max, s_m[w]);
        float l_sum = 0.0f, o_sum = 0.0f;
        if (m_max > -1e29f) {
            #pragma unroll
            for (int w = 0; w < N_WAVES; ++w) {
                if (s_m[w] > -1e29f) {
                    float fac = fast_exp2(s_m[w] - m_max);
                    l_sum += fac * s_l[w];
                    o_sum += fac * s_o[w][tid];
                }
            }
        }
        float res = (l_sum > 0.0f) ? (o_sum / l_sum) : 0.0f;
        int flat_d = qh * 128 + tid;
        float gv = __half2float(qkvg[4608 + flat_d]);
        res *= 1.0f / (1.0f + fast_exp(-gv));
        __half out_h = __float2half(res);
        gated_out[flat_d] = out_h;

        if (x_sum != nullptr) {
            float gs = __half2float(out_h);
            for (int off = 16; off > 0; off >>= 1) gs += __shfl_xor(gs, off);
            if ((tid & 31) == 0) x_sum[qh * 4 + (tid >> 5)] = gs;
        }
    }
}

// ============================================================================
// 5c. Compressed full-attention KV. The 16-byte alignment of a row
// previously left eight bytes unused. Spend them on four more scales
// and reduce the quantization group to sixteen channels.
struct alignas(16) KvQ8Slot {
    __half scale[8];
    int8_t q[128];
};
static_assert(sizeof(KvQ8Slot) == 144);

__device__ __forceinline__ void quant_store_wave32(
    KvQ8Slot* dst, float v0, float v1, float v2, float v3, int lane) {
    auto store = [&](int group, float x) {
        float a = fabsf(x);
        #pragma unroll
        for (int d=8; d; d>>=1) a=fmaxf(a,__shfl_xor(a,d));
        if (!(lane&15)) dst->scale[2*group+(lane>>4)]=__float2half(a*(1.f/127.f));
        const int q=__float2int_rn(x*(a>1e-12f ? 127.f/a : 0.f));
        dst->q[group*32+lane]=max(-127,min(127,q));
    };
    store(0,v0);
    store(1,v2);
    store(2,v1);
    store(3,v3);
}

// Four-bit full attention for the largest contexts. Metadata stays at
// two bytes per group of 32. Half a byte per channel holds the codes.
struct alignas(8) KvQ4Slot {
    uint16_t scale_bias[4];
    uint8_t lo[2][32];
};
static_assert(sizeof(KvQ4Slot)==72);

// A fixed, signed, normalized Walsh-Hadamard transform. Spread channel
// outliers before rounding K. Applying the same orthogonal
// transform to Q and K preserves their inner product in exact arithmetic.
// V stays in the original basis, including the output gate.
__device__ __forceinline__ float mix_qk_channels(float x, unsigned signs, int lane) {
    if ((signs>>lane)&1) x=-x;
    #pragma unroll
    for(int step=1; step<32; step*=2) {
        const float other=__shfl_xor(x,step);
        x=other + ((lane&step) ? -x : x);
    }
    return x*0.1767766952966369f;
}

// Each candidate is evaluated against the actual rounded scale. Start
// close to the observed range and also test clipped and symmetric grids.
// Alternate between fitting the scale and fitting the affine line through
// the current integer codes. The best observed candidate always survives.
__device__ __forceinline__ void quant_store_wave32(
    KvQ4Slot* dst,float v0,float v1,float v2,float v3,int lane) {
    auto affine = [&](float x,int grp) {
        // Reserve the sign and the low five significand bits of
        // the positive FP16 scale for a quarter-step zero point.
        constexpr unsigned grid=4, mask=31;
        float high=fmaxf(x,0.f),low=fminf(x,0.f);
        #pragma unroll
        for(int d=16;d;d>>=1) {
            high=fmaxf(high,__shfl_xor(high,d));
            low=fminf(low,__shfl_xor(low,d));
        }
        auto reduce=[](float x){
            #pragma unroll
            for(int d=16;d;d>>=1)x+=__shfl_xor(x,d);
            return x;
        };
        float best=1e30f;
        int code=0;
        unsigned meta=0;
        const float start=fmaxf((high-low)/15.f,1e-9f);
        float center=-low/start;
        auto fit=[&](float sc,float midpoint) {
            int z=max(0,min((int)(15*grid),__float2int_rn(midpoint*grid)));
            float bias=float(z)/grid;
            if (!(sc>0.f)) return;
            unsigned bits=__builtin_bit_cast(uint16_t,__float2half(sc));
            bits=min(0x7be0u,(bits+16u)&~mask);
            float scale=__half2float(__builtin_bit_cast(__half,(uint16_t)bits));
            if(scale<=0.f)return;
            int q=max(0,min(15,__float2int_rn(x/scale+bias)));
            float recon=float(q)-bias;
            float d=x-scale*recon;
            float mse=reduce(d*d);
            if (mse<best) {
                best=mse; code=q;
                meta=bits|(z&mask)|((z>mask)?0x8000u:0u);
            }
        };
        const float extreme=fmaxf(high,-low);
        #pragma unroll 1
        for(int i=-2;i<=2;++i) {
            float off=0.25f*i;
            fit(start*(1+0.02f*i),center);
            fit(start,center+off);
            fit(start*.955f,center+off);
            fit(start*.91f,center+off);
            fit(extreme/(8.f+off),high>-low?7:8);
            fit(extreme/(7.f+off),high>-low?7:8);
        }
        #pragma unroll 1
        for(int i=0;i<3;++i) {
            float z=float((meta&mask)+((meta>>15)*(mask+1u)))/grid;
            float c=code-z;
            float den=reduce(c*c),num=reduce(c*x);
            float sc=den>0.f ? num/den : start;
            float u=reduce(x)*(1.f/32.f), v=reduce((float)code)*(1.f/32.f);
            float mu=reduce((x-u)*(float(code)-v)), dv=reduce((float(code)-v)*(float(code)-v));
            float af=dv>0?mu/dv:start;
            fit(sc,z);
            if(af>0.f)fit(af,v-u/af);
            if(sc>0.f)fit(sc,v-u/sc);
        }
        if (!lane) dst->scale_bias[grp]=(uint16_t)meta;
        return code;
    };
    int a=affine(v0,0),b=affine(v2,1),c=affine(v1,2),d=affine(v3,3);
    dst->lo[0][lane]=a|(b<<4);
    dst->lo[1][lane]=c|(d<<4);
}

// Signed-scale Q6, four independently scaled 32-channel groups. Each wave
// writes one row. A lane owns the same channel within all four groups,
// so no atomics or cross-lane byte packing are needed.
struct alignas(8) KvQ6Slot {
    __half scale[4];
    uint8_t lo[2][32];
    uint8_t hi[32];
};
static_assert(sizeof(KvQ6Slot)==104);

__device__ __forceinline__ void quant_store_wave32(
    KvQ6Slot* dst,float v0,float v1,float v2,float v3,int lane) {
    auto code = [&](int group,float x) {
        float high=x, low=x;
        #pragma unroll
        for(int d=16; d; d>>=1) {
            high=fmaxf(high,__shfl_xor(high,d));
            low=fminf(low,__shfl_xor(low,d));
        }
        const float extreme=high>-low ? high : low;
        // Use the extra positive code when it fits. Compare errors with
        // the *stored* half scales, particularly near a rounding boundary.
        int best_q=0;
        float best_scale=0, best=1e35f;
        auto fit = [&](float scale) {
            const float s=__half2float(__float2half(scale));
            int q=max(-31,min(32,__float2int_rn(fabsf(s)>1e-12f ? x/s : 0.f)));
            float err=s*q-x;
            err*=err;
            #pragma unroll
            for(int d=16; d; d>>=1) err+=__shfl_xor(err,d);
            if (err < best) {
                best_q=q;
                best=err;
                best_scale=s;
            }
        };
        fit(extreme/32.f);
        fit(-extreme/31.f);
        fit(extreme/31.f);
        fit(extreme/32.3f);
        fit(-extreme/32.f);
        fit(extreme/33.f);
        fit(extreme/30.5f);
        #pragma unroll
        for(int k=0; k<2; ++k) {
            float dot=best_q*x, sum=best_q*best_q;
            #pragma unroll
            for(int d=16; d; d>>=1) {
                dot+=__shfl_xor(dot,d);
                sum+=__shfl_xor(sum,d);
            }
            fit(sum>0 ? dot/sum : 0.f);
        }
        if(!lane) dst->scale[group]=__float2half(best_scale);
        return best_q+31;
    };
    const int a=code(0,v0),b=code(1,v2),c=code(2,v1),d=code(3,v3);
    dst->lo[0][lane]=(a&15)|(b<<4);
    dst->lo[1][lane]=(c&15)|(d<<4);
    dst->hi[lane]=(a>>4)|((b>>4)<<2)|((c>>4)<<4)|((d>>4)<<6);
}

template<bool BATCH=false, class Cache>
__global__ __launch_bounds__(32)
void kernel_qk_norm_kv_write_quantized(
    const __half*   __restrict__ qkvg,
    const float*    __restrict__ q_norm_w,
    const float*    __restrict__ k_norm_w,
    __half*         __restrict__ q_out,
    Cache*          __restrict__ k_cache,
    Cache*          __restrict__ v_cache,
    const StepMeta* __restrict__ meta,
    int M, int row_stride, int n_q, int n_kv,
    int cache_stride, float eps, const BatchStep* batch = nullptr) {
    const int head_idx = blockIdx.x;
    const int m        = blockIdx.y;
    const int lane     = threadIdx.x;
    const __half* row_ptr = qkvg + (int64_t)m * row_stride;
    const int pos = BATCH ? batch_slot(batch,m,batch->prefix+batch->lane[m].seen,0) : meta->start_pos+m;
    const bool is_q = (head_idx < n_q);
    const int  h    = is_q ? head_idx : (head_idx - n_q);

    const __half* src = is_q ? (row_ptr + h * 128) : (row_ptr + n_q * 128 + h * 128);
    const float*  nw  = is_q ? q_norm_w : k_norm_w;

    int i0 = lane, i1 = lane + 64, i2 = lane + 32, i3 = lane + 96;
    float v0 = __half2float(src[i0]), v1 = __half2float(src[i1]);
    float v2 = __half2float(src[i2]), v3 = __half2float(src[i3]);

    float sq = v0 * v0 + v1 * v1 + v2 * v2 + v3 * v3;
    for (int off = 16; off > 0; off >>= 1) sq += __shfl_xor(sq, off);
    float inv_rms = rsqrtf(sq * (1.0f / 128.0f) + eps);

    v0 = v0 * inv_rms * nw[i0];
    v1 = v1 * inv_rms * nw[i1];
    v2 = v2 * inv_rms * nw[i2];
    v3 = v3 * inv_rms * nw[i3];

    {
        v0=mix_qk_channels(v0,0x8579acf5u,lane);
        v1=mix_qk_channels(v1,0x7d493107u,lane);
        v2=mix_qk_channels(v2,0xa814b621u,lane);
        v3=mix_qk_channels(v3,0x9c5dca21u,lane);
    }
    if (is_q) {
        __half* dst = q_out + ((int64_t)m * n_q + h) * 128;
        dst[i0] = __float2half(v0); dst[i1] = __float2half(v1);
        dst[i2] = __float2half(v2); dst[i3] = __float2half(v3);
    } else {
        int64_t off = (int64_t)h * cache_stride + pos;
        quant_store_wave32(k_cache + off, v0, v1, v2, v3, lane);
        const __half* vs = row_ptr + (n_q + n_kv) * 128 + h * 128;
        quant_store_wave32(v_cache + off,
            __half2float(vs[i0]), __half2float(vs[i1]),
            __half2float(vs[i2]), __half2float(vs[i3]), lane);
    }
}

// ============================================================================
// 6. Fused Sigmoid-Gate * AttnOut (with optional fused x_sum[4096/32] for attn_o GEMV!)
//    Grid: (ceil(4096 / 256), M), Block: 256 (8 waves x 32 elems = exact group-32 alignment!)
// ============================================================================
__global__ __launch_bounds__(256)
void kernel_attn_sigmoid_gate(
    const __half* __restrict__ attn_out,   // [M, 4096]
    const __half* __restrict__ qkvg,       // [M, 8704] (gate starts at offset 4608)
    __half*       __restrict__ gated_out,  // [M, 4096]
    float*        __restrict__ x_sum,      // nullable [M, 128]
    int M, int dim, int qkvg_stride, int gate_offset) {
    const int tid  = threadIdx.x;
    const int wave = tid >> 5;
    const int lane = tid & 31;
    const int g    = blockIdx.x * 8 + wave; // group-32 index
    const int idx  = g * 32 + lane;
    const int m    = blockIdx.y;
    if (idx >= dim) return;

    float a = __half2float(attn_out[(int64_t)m * dim + idx]);
    float gv = __half2float(qkvg[(int64_t)m * qkvg_stride + gate_offset + idx]);
    float sig = 1.0f / (1.0f + expf(-gv));
    __half res = __float2half(a * sig);
    gated_out[(int64_t)m * dim + idx] = res;

    if (x_sum != nullptr) {
        float gs = __half2float(res);
        for (int off = 16; off > 0; off >>= 1) gs += __shfl_xor(gs, off);
        if (lane == 0) x_sum[(int64_t)m * (dim >> 5) + g] = gs;
    }
}

// ============================================================================
// 7. Fused SwiGLU: SiLU(gate) * up (supports fused row-interleaved [M, 2*n_ff] OR split [M, n_ff] + [M, n_ff]!)
// ============================================================================
__global__ __launch_bounds__(256)
void kernel_swiglu_fused(
    const __half* __restrict__ gate_ptr,
    const __half* __restrict__ up_ptr,
    __half*       __restrict__ out,
    float*        __restrict__ x_sum,
    int M, int n_ff, int row_stride) {
    const int tid  = threadIdx.x;
    const int wave = tid >> 5;
    const int lane = tid & 31;
    const int g    = blockIdx.x * 8 + wave;
    const int idx  = g * 32 + lane;
    const int m    = blockIdx.y;
    if (idx >= n_ff) return;

    float gv = __half2float(gate_ptr[(int64_t)m * row_stride + idx]);
    float uv = __half2float(up_ptr[(int64_t)m * row_stride + idx]);
    float silu = gv / (1.0f + expf(-gv));
    __half res = __float2half(silu * uv);
    out[(int64_t)m * n_ff + idx] = res;

    if (x_sum != nullptr) {
        float gs = __half2float(res);
        for (int off = 16; off > 0; off >>= 1) gs += __shfl_xor(gs, off);
        if (lane == 0) x_sum[(int64_t)m * (n_ff >> 5) + g] = gs;
    }
}

// ============================================================================
// 8. Final Logit Transform (logit_scale + tanh softcap) & 2-Stage GPU Top-K + Sampler
//    Zero PCIe logit transfer! Supports:
//      - Greedy argmax (K=1)
//      - Top-16 candidate extraction for DFlash-2 selector (stable tie-break: lower id wins!)
//      - Top-64 + Top-P + Temperature deterministic GPU sampling!
// ============================================================================
struct TopKPair {
    float   val;
    int32_t id;
};


// Exact wave32 sorting network. The low half breaks ties in favor of the
// lower token id. The high half is an order-preserving encoding of FP32.
constexpr int top_partition_size = 2048;
constexpr int top_partitions(int vocab) { return (vocab+top_partition_size-1)/top_partition_size; }
using TopKey = unsigned long long;
__device__ __forceinline__ TopKey top_key(float value,int id) {
    if (id<0 || isnan(value)) return 0;
    unsigned bits=__builtin_bit_cast(unsigned,value);
    if ((bits<<1)==0) bits=0;
    unsigned high=bits ^ ((bits>>31)?0xffffffffu:0x80000000u);
    return (TopKey(high)<<32) | ~unsigned(id);
}
__device__ __forceinline__ TopKPair top_pair(TopKey key) {
    if (!key) return {-INFINITY,-1};
    unsigned high=key>>32;
    unsigned bits=high ^ ((high>>31)?0x80000000u:0xffffffffu);
    return {__builtin_bit_cast(float,bits),int(~unsigned(key))};
}
__device__ __forceinline__ TopKey greater_key(TopKey a, TopKey b){return a>b?a:b;}
__device__ __forceinline__ TopKey lesser_key(TopKey a, TopKey b){return a<b?a:b;}

// Finish a bitonic sequence of 32 elements in descending order.
__device__ __forceinline__ TopKey bitonic32(TopKey x, int lane) {
    #pragma unroll
    for(int step=16; step; step>>=1) {
        auto other=__shfl_xor(x,step);
        x=(lane&step)?lesser_key(x,other):greater_key(x,other);
    }
    return x;
}
__device__ __forceinline__ TopKey sort32(TopKey x, int lane) {
    #pragma unroll
    for(int size=2; size<=32; size*=2){
        #pragma unroll
        for(int step=size/2;step;step>>=1) {
            auto other=__shfl_xor(x,step);
            bool high=bool(lane&size)==bool(lane&step);
            x=high?greater_key(x,other):lesser_key(x,other);
        }
    }
    return x;
}
template<int K>
struct WaveTop {
    // A wave keeps either 32 or 64 ordered elements in registers. Flipping
    // the other list gives a bitonic sequence. The lower half can be
    // discarded before the remaining compare/exchange operations.
    TopKey a=0, b=0;
    __device__ __forceinline__ void merge(TopKey x, TopKey y, int lane) {
        if constexpr(K==64) {
            auto l=greater_key(a,__shfl_xor(y,31));
            auto r=greater_key(b,__shfl_xor(x,31));
            a=bitonic32(greater_key(l,r),lane);
            b=bitonic32(lesser_key(l,r),lane);
        } else {
            a=bitonic32(greater_key(a,__shfl_xor(x,31)),lane);
        }
    }
    __device__ __forceinline__ void reduce(TopKey* lds,int wave,int lane) {
        #pragma unroll
        for(int delta=4;delta;delta>>=1){
            if(wave>=delta && wave<2*delta) {
                lds[(wave-delta)*32+lane]=a;
                if constexpr(K==64)lds[(wave-delta+4)*32+lane]=b;
            }
            __syncthreads();
            if(wave<delta) {
                auto x=lds[wave*32+lane];
                TopKey y=0;
                if constexpr(K==64)y=lds[(wave+4)*32+lane];
                merge(x,y,lane);
            }
            __syncthreads();
        }
    }
};
template<int K>
__global__ __launch_bounds__(256)
void topnet_partition(const float* __restrict__ logits,
        TopKPair* __restrict__ parts,int vocab, float scale, float cap) {
    static_assert(K==16 || K==32 || K==64);
    constexpr int CHUNK=top_partition_size;
    const int tid=threadIdx.x,lane=tid&31,wave=tid>>5;
    const int m=blockIdx.y;
    const auto* row=logits+(size_t)m*vocab;
    const int first=CHUNK*blockIdx.x;
    TopKey cand[8];
    #pragma unroll
    for(int j=0;j<8;++j) {
        const int id=first+tid+j*256;
        cand[j]=0;
        if(id<vocab) {
            float v=row[id];
            if(scale!=0) v*=scale;
            if(cap>0) v=cap*tanhf(v/cap);
            cand[j]=top_key(v,id);
        }
    }
    WaveTop<K> best;
    #pragma unroll
    for(int j=0;j<8;++j)cand[j]=sort32(cand[j],lane);
    #pragma unroll
    for(int j=0;j<8;j+=2){
        auto x=cand[j], y=__shfl_xor(cand[j+1],31);
        TopKey high=bitonic32(greater_key(x,y),lane);
        TopKey low=0;
        if constexpr(K==64)low=bitonic32(lesser_key(x,y),lane);
        if(j==0) {best.a=high;best.b=low;}
        else best.merge(high,low,lane);
    }
    __shared__ TopKey shared[256];
    best.reduce(shared,wave,lane);
    if(!wave){
        auto* out=parts+(m*gridDim.x+blockIdx.x)*K;
        if(lane<K)out[lane]=top_pair(best.a);
        if constexpr (K==64)out[lane+32]=top_pair(best.b);
    }
}
template<int K_TOP>
__global__ __launch_bounds__(256)
void topnet_finish(
    const TopKPair* __restrict__ stage1_in,
    int32_t* __restrict__ out_ids, float* __restrict__ out_vals,int n_blks,
    bool do_sample, float temp, float top_p, uint64_t rng_seed, uint64_t rng_step,
    const StepMeta* meta = nullptr, int top_k=K_TOP, const BatchStep* batch=nullptr, bool gumbel=false) {
    const int tid=threadIdx.x,lane=tid&31,wave=tid>>5,m=blockIdx.x;
    const auto* in=stage1_in+(size_t)m*n_blks*K_TOP;
    __shared__ TopKey shared[256];
    __shared__ float s_top_v[K_TOP];
    __shared__ int32_t s_top_id[K_TOP];
    WaveTop<K_TOP> best;
    // Partitions are already sorted. Merge their leading K entries per
    // wave, then combine all eight waves using shared memory.
    for(int i=wave;i<n_blks;i+=8){
        TopKey a=0,b=0;
        if(lane<K_TOP) {
            auto item=in[i*K_TOP+lane];a=top_key(item.val,item.id);
        }
        if constexpr(K_TOP==64){
            auto item=in[i*K_TOP+lane+32];b=top_key(item.val,item.id);
        }
        if(i<8){best.a=a;best.b=b;}
        else best.merge(a,b,lane);
    }
    best.reduce(shared,wave,lane);
    if(!wave && lane<K_TOP) {
        auto item=top_pair(best.a);
        s_top_v[lane]=item.val;s_top_id[lane]=item.id;
    }
    if constexpr(K_TOP==64){
        if(!wave) {
            auto item=top_pair(best.b);
            s_top_v[lane+32]=item.val;s_top_id[lane+32]=item.id;
        }
    }
    __syncthreads();
    if (tid == 0) {
        if (!do_sample) {
            for (int k = 0; k < K_TOP; ++k) {
                out_ids[(int64_t)m * K_TOP + k] = s_top_id[k];
                if (out_vals) out_vals[(int64_t)m * K_TOP + k] = s_top_v[k];
            }
        } else if (temp <= 0.0f || K_TOP == 1) {
            out_ids[m] = s_top_id[0];
        } else {
            // Softmax + Top-P + Deterministic SplitMix64 sampling!
            int kept = min(K_TOP, max(1,top_k));
            float max_v = s_top_v[0];
            float probs[K_TOP];
            float sum = 0.0f;
            for (int k = 0; k < kept; ++k) {
                probs[k] = expf((s_top_v[k] - max_v) / temp);
                sum += probs[k];
            }
            float inv_sum = 1.0f / sum;
            float cum = 0.0f;
            int cutoff = kept;
            for (int k = 0; k < kept; ++k) {
                probs[k] *= inv_sum;
                cum += probs[k];
                if (cum >= top_p && k + 1 < cutoff) { cutoff = k + 1; break; }
            }
            float renorm = 0.0f;
            for (int k = 0; k < cutoff; ++k) renorm += probs[k];

            // SplitMix64 deterministic RNG
            int offset=0;
            if (batch) {
                rng_seed=batch->lane[m].seed;
                rng_step=batch->lane[m].generated;
            } else {
                if (meta) rng_step=meta->rng_step;
                offset=meta && meta->tree.visible[0] ? meta->tree.depth[m] : m;
            }
            if (gumbel) {
                int chosen=0;
                float high=-INFINITY;
                for (int k=0;k<cutoff;++k) {
                    const float noise=token_gumbel(rng_seed,rng_step+uint64_t(offset),s_top_id[k]);
                    // Avoid overflowing the product at extreme temperatures.
                    const float score=temp>10.f ? s_top_v[k]/temp+noise : s_top_v[k]+temp*noise;
                    if (score>high) { chosen=k; high=score; }
                }
                out_ids[m]=s_top_id[chosen];
                return;
            }
            uint64_t z = rng_seed ^ ((rng_step + (uint64_t)offset) * 0x9E3779B97F4A7C15ULL);
            z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
            z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
            z = z ^ (z >> 31);
            float u = float(z >> 40) * (1.0f / 16777216.0f) * renorm;

            int chosen = cutoff - 1;
            float acc = 0.0f;
            for (int k = 0; k < cutoff; ++k) {
                acc += probs[k];
                if (u < acc) { chosen = k; break; }
            }
            out_ids[m] = s_top_id[chosen];
        }
    }
}


// Greedy decoding needs one winner per row, without a sorting network.
template<bool FINAL>
__global__ __launch_bounds__(256)
void kernel_logit_max(const float* __restrict__ logits, TopKPair* __restrict__ parts,
                      int32_t* __restrict__ ids, int vocab, float scale, float cap) {
    const int tid=threadIdx.x, lane=tid&31;
    const int row=blockIdx.y;
    TopKey best=0;
    if constexpr(FINAL) {
        if(tid<vocab) {
            auto p=parts[row*vocab+tid];
            best=top_key(p.val,p.id);
        }
    } else {
        #pragma unroll
        for (int j=0; j<top_partition_size; j+=256) {
            int id=blockIdx.x*top_partition_size+tid+j;
            if(id<vocab) {
                float v=logits[(size_t)row*vocab+id];
                if(scale!=0) v*=scale;
                if(cap>0) v=cap*tanhf(v/cap);
                best=greater_key(best,top_key(v,id));
            }
        }
    }
    #pragma unroll
    for(int i=16;i;i>>=1) best=greater_key(best,__shfl_xor(best,i));
    __shared__ TopKey shared[8];
    if(!lane) shared[tid>>5]=best;
    __syncthreads();
    if(tid<32) {
        best=tid<8?shared[tid]:0;
        #pragma unroll
        for(int i=4;i;i>>=1) best=greater_key(best,__shfl_xor(best,i));
        if(!lane) {
            if constexpr(FINAL) ids[row]=top_pair(best).id;
            else parts[row*gridDim.x+blockIdx.x]=top_pair(best);
        }
    }
}

// Exact distribution statistics before truncation and temperature.
// Two reductions over the same logits that determined the sampled ID.
// Reuse TopKPair scratch after the sampler completes on this stream.
// Each block returns (max, sum of weights, sum of weight * logit).
namespace token_stats {
struct Mass { float peak,weight,moment; };

template<bool PEAK>
__device__ __forceinline__ float block_reduce(float x,float* scratch) {
    int lane=threadIdx.x&31;
    #pragma unroll
    for(int i=16;i;i>>=1) {
        float other=__shfl_xor(x,i);
        x=PEAK ? fmaxf(x,other) : x+other;
    }
    if(!lane) scratch[threadIdx.x>>5]=x;
    __syncthreads();
    x=lane<8?scratch[lane]:(PEAK ? -INFINITY:0.0f);
    #pragma unroll
    for(int i=4;i;i>>=1) {
        float other=__shfl_xor(x,i);
        x=PEAK ? fmaxf(x,other) : x+other;
    }
    // Only lanes 0..7 see the final 8-way reduction.
    return __shfl(x,0);
}

__device__ __forceinline__ float transform(float x,float scale,float cap) {
    if(scale!=0) x*=scale;
    return cap>0 ? cap*tanhf(x/cap) : x;
}

template<bool FINAL>
__global__ __launch_bounds__(256)
void reduce(const float* __restrict__ logits,const int32_t* __restrict__ selected,
            Mass* __restrict__ parts,TokenSignal* __restrict__ signals,
            int vocab,float scale,float cap,int blocks) {
    const int lane=threadIdx.x,row=blockIdx.y;
    const float* scores=logits+size_t(row)*vocab;
    __shared__ float scratch[3][8];
    float peak=-INFINITY,weight=0,moment=0;
    constexpr int n=top_partition_size/256;
    if constexpr(FINAL) {
        auto part=lane<blocks ? parts[row*blocks+lane] : Mass{-INFINITY,0,0};
        peak=block_reduce<true>(part.peak,scratch[0]);
        float w=expf(part.peak-peak);
        weight=part.weight*w;
        moment=part.moment*w;
    } else {
        float values[n];
        #pragma unroll
        for(int i=0;i<n;++i) {
            int id=blockIdx.x*top_partition_size+lane+i*256;
            values[i]=id<vocab ? transform(scores[id],scale,cap) : -INFINITY;
            peak=fmaxf(peak,values[i]);
        }
        peak=block_reduce<true>(peak,scratch[0]);
        #pragma unroll
        for(int i=0;i<n;++i) {
            if(blockIdx.x*top_partition_size+lane+i*256<vocab) {
                float w=expf(values[i]-peak);
                weight+=w;
                moment+=w*values[i];
            }
        }
    }
    weight=block_reduce<false>(weight,scratch[1]);
    moment=block_reduce<false>(moment,scratch[2]);
    if(lane) return;
    if constexpr(FINAL) {
        float chosen=transform(scores[selected[row]],scale,cap);
        float logw=logf(weight);
        signals[row]={(peak-chosen)+logw,(peak-moment/weight)+logw};
    } else parts[row*blocks+blockIdx.x]={peak,weight,moment};
}

inline void measure(const float* logits,const int32_t* ids,TopKPair* scratch,
                    TokenSignal* out,int rows,int vocab,float scale,float cap,hipStream_t stream) {
    static_assert(top_partition_size%256==0 && top_partitions(202048)<=256);
    static_assert(sizeof(Mass)<=64*sizeof(TopKPair));
    auto parts=reinterpret_cast<Mass*>(scratch);
    int blocks=top_partitions(vocab);
    reduce<false><<<dim3(blocks,rows),256,0,stream>>>(logits,ids,parts,out,vocab,scale,cap,blocks);
    reduce<true><<<dim3(1,rows),256,0,stream>>>(logits,ids,parts,out,vocab,scale,cap,blocks);
}
} // namespace token_stats

template<int K>
inline void select_logits(const float* logits, TopKPair* parts, int32_t* ids, float* vals,
        int rows, int vocab, float scale, float cap, bool sample, float temp, float top_p,
        uint64_t seed, const StepMeta* meta, int top_k, hipStream_t stream = nullptr,
        const BatchStep* batch = nullptr, bool gumbel=false) {
    const int blocks=top_partitions(vocab);
    if constexpr(K==1) {
        static_assert(top_partitions(202048)<=256);
        kernel_logit_max<false><<<dim3(blocks,rows),256,0,stream>>>(logits,parts,nullptr,vocab,scale,cap);
        kernel_logit_max<true><<<dim3(1,rows),256,0,stream>>>(nullptr,parts,ids,blocks,0,0);
    } else {
        topnet_partition<K><<<dim3(blocks,rows),256,0,stream>>>(logits,parts,vocab,scale,cap);
        topnet_finish<K><<<rows,256,0,stream>>>(parts,ids,vals,blocks,sample,temp,top_p,seed,0,meta,top_k,batch,gumbel);
    }
}

// ============================================================================
// 9. DFlash-2 Specialized Kernels
// ============================================================================

// 9a. Multi-Row BF16 Linear: Y[M, N] = X[M, K] * W_bf16[N, K]^T (M <= 16!)
//     Reads W_bf16 ONCE from VRAM across ALL M tokens simultaneously (~11x faster for DFlash-2 conv_proj!).
//     Grid: (N), Block: 128 (4 waves reduce along K, vectorized uint4 BF16 loads!).
__global__ __launch_bounds__(128)
void kernel_bf16_linear(
    const uint16_t* __restrict__ W_bf16, // [N, K] BF16
    const __half*   __restrict__ X,      // [M, K] FP16
    float*          __restrict__ Y,      // [M, N] FP32
    int M, int N, int K) {
    const int n   = blockIdx.x;
    const int tid = threadIdx.x;
    if (n >= N) return;

    const uint4* w_u4 = reinterpret_cast<const uint4*>(W_bf16 + (int64_t)n * K);
    const int n_u4 = K >> 3; // K / 8

    float acc[16];
    #pragma unroll
    for (int m = 0; m < 16; ++m) acc[m] = 0.0f;

    for (int i = tid; i < n_u4; i += 128) {
        uint4 wv = w_u4[i];
        uint16_t wb[8];
        wb[0] = (uint16_t)(wv.x & 0xFFFFu); wb[1] = (uint16_t)(wv.x >> 16);
        wb[2] = (uint16_t)(wv.y & 0xFFFFu); wb[3] = (uint16_t)(wv.y >> 16);
        wb[4] = (uint16_t)(wv.z & 0xFFFFu); wb[5] = (uint16_t)(wv.z >> 16);
        wb[6] = (uint16_t)(wv.w & 0xFFFFu); wb[7] = (uint16_t)(wv.w >> 16);
        float wf[8];
        #pragma unroll
        for (int u = 0; u < 8; ++u) wf[u] = bf16_to_f32(wb[u]);

        for (int m = 0; m < M; ++m) {
            const uint4* x_u4 = reinterpret_cast<const uint4*>(X + (int64_t)m * K);
            fp16x8 xv = __builtin_bit_cast(fp16x8, x_u4[i]);
            float s = acc[m];
            #pragma unroll
            for (int u = 0; u < 8; ++u) s = fmaf(wf[u], float(xv[u]), s);
            acc[m] = s;
        }
    }

    __shared__ float s_w[4][16];
    for (int m = 0; m < M; ++m) {
        float v = acc[m];
        for (int off = 16; off > 0; off >>= 1) v += __shfl_xor(v, off);
        if ((tid & 31) == 0) s_w[tid >> 5][m] = v;
    }
    __syncthreads();
    if (tid < M) {
        Y[(int64_t)tid * N + n] = s_w[0][tid] + s_w[1][tid] + s_w[2][tid] + s_w[3][tid];
    }
}

// Tile two columns so both dot products reuse each input. Match the
// original FMA order, the four-wave reduction and the full BF16 range.
template<int Rows>
__global__ __launch_bounds__(128)
void kernel_bf16_pair(const uint16_t* __restrict__ w,const __half* __restrict__ x,float* __restrict__ y,int n) {
    constexpr int R=2,length=6656;
    x+=blockIdx.y*Rows*length;
    y+=blockIdx.y*Rows*n;
    const int c0=blockIdx.x*R;
    const int t=threadIdx.x;
    const auto* __restrict__ w4=reinterpret_cast<const uint4*>(w+c0*length);
    const auto* __restrict__ x4=reinterpret_cast<const uint4*>(x);
    float acc[R][Rows]{};
    #pragma unroll 1
    for(int i=t;i<length/8;i+=128) {
        float a[R][8];
        #pragma unroll
        for(int r=0;r<R;r++){
            uint4 u=w4[r*(length/8)+i];
            unsigned short h[8];
            __builtin_memcpy(h,&u,16);
            #pragma unroll
            for(int j=0;j<8;j++)a[r][j]=bf16_to_f32(h[j]);
        }
        #pragma unroll
        for(int j=0;j<Rows;j++){
            const auto v=__builtin_bit_cast(fp16x8,x4[j*(length/8)+i]);
            #pragma unroll
            for(int r=0;r<R;r++){
                float s=acc[r][j];
                #pragma unroll
                for(int u=0;u<8;u++)s=fmaf(a[r][u],float(v[u]),s);
                acc[r][j]=s;
            }
        }
    }
    __shared__ float scratch[4][Rows*R];
    #pragma unroll
    for(int r=0;r<R;r++){
        #pragma unroll
        for(int j=0;j<Rows;j++){
            float s=acc[r][j];
            #pragma unroll
            for(int d=16;d;d>>=1)s+=__shfl_xor(s,d);
            if(!(t&31))scratch[t>>5][j*R+r]=s;
        }
    }
    __syncthreads();
    if(t<Rows*R)
        y[t/R*n+c0+t%R]=scratch[0][t]+scratch[1][t]+scratch[2][t]+scratch[3][t];
}

inline void launch_draft_projection(const uint16_t* w,const __half* x,float* y,
                                    int m,int n,int k,hipStream_t stream) {
    if(k==6656 && !(n&1) && m%16==0)
        kernel_bf16_pair<16><<<dim3(n/2,m/16),128,0,stream>>>(w,x,y,n);
    else if(k==6656 && !(n&1) && m==15)
        kernel_bf16_pair<15><<<n/2,128,0,stream>>>(w,x,y,n);
    else
        kernel_bf16_linear<<<n,128,0,stream>>>(w,x,y,m,n,k);
}

// 9b. DFlash-2 Grouped Dynamic 2-Tap Causal Conv (exact match to dflash2.cpp `build_dflash2_conv`!)
//     - hidden:  [B, hidden_size] FP16 (side=0) or FP32/FP16 (side=1)
//     - dynamic: [B, 2 * 2 * n_groups] FP32 (layout: [token][side][tap][group], n_groups = 6656/16 = 416)
//     - base:    [2, 2, hidden_size] FP32 (layout: [side][tap][channel])
//     - out[t, c] = w(t, 0, c) * hidden[t, c] + (t > 0 ? w(t, 1, c) * hidden[t - 1, c] : 0)
//       where w(t, tap, c) = base[(side*2 + tap) * H + c] + dynamic[t * (4 * n_groups) + (side*2 + tap) * n_groups + (c >> 4)]
//     Grid: (ceil(H / 256), B), Block: 256.
template <typename InT, typename OutT, bool PACKED=false>
__global__ __launch_bounds__(256)
void kernel_dflash2_conv(
    const InT*   __restrict__ hidden,  // [B, H]
    const float* __restrict__ dynamic, // [B, 4 * n_groups]
    const float* __restrict__ base,    // [4, H]
    OutT*        __restrict__ out,     // [B, H]
    int B, int H, int side, const BatchStep* batch=nullptr) {
    const int c = blockIdx.x * 256 + threadIdx.x;
    const int t = blockIdx.y;
    if (c >= H || t >= B) return;

    const int n_groups = H >> 4; // group_size = 16
    const int g = c >> 4;
    const int idx0 = side * 2 + 0;
    const int idx1 = side * 2 + 1;

    float w0 = base[idx0 * H + c] + dynamic[(int64_t)t * (4 * n_groups) + idx0 * n_groups + g];
    float h0;
    if constexpr (sizeof(InT) == 2) h0 = __half2float(hidden[(int64_t)t * H + c]);
    else                            h0 = hidden[(int64_t)t * H + c];
    float res = w0 * h0;

    if (PACKED ? batch->lane[t].generated>0 : t>0) {
        float w1 = base[idx1 * H + c] + dynamic[(int64_t)t * (4 * n_groups) + idx1 * n_groups + g];
        float h1;
        if constexpr (sizeof(InT) == 2) h1 = __half2float(hidden[(int64_t)(t - 1) * H + c]);
        else                            h1 = hidden[(int64_t)(t - 1) * H + c];
        res = fmaf(w1, h1, res);
    }

    if constexpr (sizeof(OutT) == 2) out[(int64_t)t * H + c] = __float2half(res);
    else                             out[(int64_t)t * H + c] = res;
}

// Evaluate all DFlash bigram transitions in parallel. Only depth one
// uses the anchor. Later depths score each predecessor in the previous
// position's top 16, sharing the same candidates and hidden projection.
__global__ __launch_bounds__(256)
void kernel_dflash_tree_scores(const int32_t* __restrict__ words,
        const float* __restrict__ alone, const float* __restrict__ about,
        const uint16_t* __restrict__ prev, const uint16_t* __restrict__ next,
        const int32_t* __restrict__ anchor, DraftScores* __restrict__ result) {
    const int t = blockIdx.y, r = blockIdx.x;
    if (!t && r) return;
    const int c = threadIdx.x >> 4, lane = threadIdx.x & 15;
    const int id = words[16*t + c];
    const int from = t ? words[16*t-16 + r] : anchor[0];
    float dot = 0;
    #pragma unroll
    for (int i = 0; i < 256; i += 16) {
        const int d = lane + i;
        float after = bf16_to_f32(next[id*256+d]) * about[t*256+d];
        dot = fmaf(bf16_to_f32(prev[from*256+d]), after, dot);
    }
    for (int off = 8; off; off >>= 1) dot += __shfl_xor(dot, off);
    if (!lane) {
        if (!r) result->words[t][c] = id;
        result->scores[t][r][c] = alone[t*16+c] + dot;
    }
}

// Only sliding layers can overwrite an unchanged prefix. A single launch
// backs up or restores their active rows, including the drafter's rings.
template<bool RESTORE>
__global__ void kernel_turn_rings(__half* const* rows, uint4* backup, int vectors) {
    const int j = blockIdx.x*blockDim.x + threadIdx.x;
    if (j >= vectors) return;
    auto* ring = reinterpret_cast<uint4*>(rows[blockIdx.y]);
    auto* saved = backup + (size_t)blockIdx.y * vectors;
    if constexpr (RESTORE) ring[j] = saved[j];
    else saved[j] = ring[j];
}

struct CacheRows {
    uint8_t* k;
    uint8_t* v;
    int row_bytes;
    int stride;
    int ring;
};

// A thread owns a fixed channel across all accepted positions. Parents
// precede children, so reading and compacting full-attention KV in place
// in increasing path order cannot overwrite any later source.
__global__ void kernel_commit_tree(const CacheRows* layers, int pos, TreePath path, int count) {
    const auto& layer = layers[blockIdx.x];
    if (threadIdx.x * 4 >= layer.row_bytes) return;
    const int base = blockIdx.y * layer.stride * layer.row_bytes + 4 * threadIdx.x;
    for (int i = 0; i < count; ++i) {
        int src = (layer.ring ? layer.ring : pos) + path.slot[i];
        int dst = layer.ring ? (pos+i) % layer.ring : pos+i;
        if (src != dst) {
            const int a = base + src*layer.row_bytes, b = base + dst*layer.row_bytes;
            __builtin_memcpy(layer.k + b, layer.k + a, 4);
            __builtin_memcpy(layer.v + b, layer.v + a, 4);
        }
    }
}

__global__ void kernel_compact_tree_features(__half* features, int width, TreePath path, int count) {
    int j = blockIdx.x * blockDim.x + threadIdx.x;
    if (j >= width) return;
    for (int i = 1; i < count; ++i)
        if (path.slot[i] != i)
            features[i*width+j] = features[path.slot[i]*width+j];
}

// 9c. Astra 6.3 Fused 256-Thread Rank-256 Bigram `_walk` Selector!
//     16 candidates x 16 sub-lanes = 256 threads (1 workgroup).
//     Walks `places = block_size - 1` positions sequentially starting from `anchor_token`,
//     computing ONLY 16 rank-256 dot products per position (15.53x fewer than dense pair matrix!).
//     Supports optional `p_min` softmax confidence cutoff (exact match to llama.cpp speculative.cpp!)
//     and strict `>` tie-breaking (earliest candidate wins on tie!).
//     Inputs:
//       words[places, 16]      int32_t (top-16 candidate IDs for positions 1 .. block_size-1)
//       alone[places, 16]      float   (top-16 unary logit scores for positions 1 .. block_size-1)
//       about[places, 256]     float   (selector_hidden @ hidden_normed for positions 1 .. block_size-1)
//       predecessor[V, 256]    BF16    (selector_predecessor.weight)
//       successor[V, 256]      BF16    (selector_successor.weight)
//     Outputs:
//       draft_out[places]      int32_t (winning draft token IDs)
//       draft_len_out[1]       int32_t (number of accepted draft tokens before p_min cutoff)
template<bool PACKED=false>
__global__ __launch_bounds__(256)
void kernel_dflash2_bigram_walk(
    const int32_t*  __restrict__ words,
    const float*    __restrict__ alone,
    const float*    __restrict__ about,
    const uint16_t* __restrict__ predecessor,
    const uint16_t* __restrict__ successor,
    const int32_t*  __restrict__ anchor_ptr, // reads anchor_ptr[0] from device memory (HIP Graph friendly!)
    int             places,
    const StepMeta* __restrict__ meta,
    int32_t*        __restrict__ draft_out,
    int32_t*        __restrict__ draft_len_out, const BatchStep* batch=nullptr) {
    // The anchor cell of each interval holds the actual proposal count.
    int32_t* lengths=draft_len_out;
    const int group=blockIdx.x;
    if constexpr (PACKED) {
        if (group>=batch->blocks) return;
        const auto block=batch->block[group];
        const int first=block.begin+1;
        anchor_ptr+=block.begin;
        words+=first*16;
        alone+=first*16;
        about+=first*256;
        places=block.end-first;
        lengths=draft_out+block.begin;
        draft_out+=first;
    }
    const int cand    = threadIdx.x >> 4; // 0..15
    const int subLane = threadIdx.x & 15; // 0..15

    __shared__ float   s_scores[16];
    __shared__ int32_t s_prev;
    __shared__ int32_t s_stopped;

    if (threadIdx.x == 0) {
        s_prev    = anchor_ptr[0];
        s_stopped = 0;
        *lengths = 0;
    }
    __syncthreads();

    for (int t = 0; t < places; ++t) {
        if (s_stopped) break;

        const int32_t prev_tok = s_prev;
        const int32_t word     = words[t * 16 + cand];
        const uint16_t* p_row  = predecessor + (int64_t)prev_tok * 256;
        const uint16_t* s_row  = successor   + (int64_t)word     * 256;
        const float*    a_row  = about       + (int64_t)t        * 256;

        float dot = 0.0f;
        #pragma unroll
        for (int j = 0; j < 16; ++j) {
            int d = subLane + 16 * j;
            float after = bf16_to_f32(s_row[d]) * a_row[d];
            dot = fmaf(bf16_to_f32(p_row[d]), after, dot);
        }

        // Width-16 reduction inside wave32 (each candidate occupies 16 contiguous lanes!)
        dot += __shfl_xor(dot, 8);
        dot += __shfl_xor(dot, 4);
        dot += __shfl_xor(dot, 2);
        dot += __shfl_xor(dot, 1);

        if (subLane == 0) {
            s_scores[cand] = alone[t * 16 + cand] + dot;
        }
        __syncthreads();

        if (threadIdx.x == 0) {
            float most = -INFINITY;
            int now = 0;
            for (int n = 0; n < 16; ++n) {
                if (s_scores[n] > most) { // strict > per Astra 6.3 spec
                    most = s_scores[n];
                    now  = n;
                }
            }
            bool keep = true;
            const float p_min = PACKED ? 0.f : meta->p_min;
            if (p_min > 0.0f) {
                float sum_exp = 0.0f;
                for (int n = 0; n < 16; ++n) sum_exp += expf(s_scores[n] - most);
                if (1.0f / sum_exp < p_min) keep = false;
            }
            if (!keep) {
                s_stopped = 1;
            } else {
                int32_t win_tok = words[t * 16 + now];
                draft_out[t] = win_tok;
                s_prev = win_tok;
                *lengths = t + 1;
            }
        }
        __syncthreads();
    }
}

// Helper: copy residual hidden [M, K] into target feature buffer for DFlash-2 tap slot `tap_idx` (0..4)
// Target feature layout: [M, 5 * K] FP16 (ready for fc Q4_K linear!)
__global__ void kernel_pack_dflash_tap(
    const float* __restrict__ hidden, // [M, K] FP32
    __half*      __restrict__ feat,   // [M, 5 * K] FP16
    int M, int K, int tap_idx) {
    int idx = blockIdx.x * 256 + threadIdx.x;
    int m   = blockIdx.y;
    if (idx >= K || m >= M) return;
    feat[(int64_t)m * (5 * K) + (int64_t)tap_idx * K + idx] = __float2half(hidden[(int64_t)m * K + idx]);
}

// Residual add for DFlash-2 (no post-norm): hidden[M, K] += delta[M, K] (FP32)
template <typename DeltaT>
__global__ void kernel_residual_add(
    float*        __restrict__ hidden,
    const DeltaT* __restrict__ delta,
    int M, int K) {
    int idx = blockIdx.x * 256 + threadIdx.x;
    int m   = blockIdx.y;
    if (idx >= K || m >= M) return;
    float d;
    if constexpr (sizeof(DeltaT) == 2) d = __half2float(delta[(int64_t)m * K + idx]);
    else                               d = delta[(int64_t)m * K + idx];
    hidden[(int64_t)m * K + idx] += d;
}

// ============================================================================
// 10. HIP-Graph-Compatible Device-Side Step Metadata Wrappers!
//     Reading `start_pos`, `committed_len`, `total_keys`, `rng_step` from a tiny
//     device struct allows a SINGLE captured HIP Graph to execute all 52 layers
//     across arbitrary decoding positions with ZERO re-capture and ZERO host launch overhead!
// ============================================================================
// (StepMeta declared near top of file)

template<bool BATCH=false>
__global__ __launch_bounds__(32)
void kernel_qk_norm_rope_kv_write_g(
    const __half*   __restrict__ qkvg,
    const float*    __restrict__ q_norm_w,
    const float*    __restrict__ k_norm_w,
    __half*         __restrict__ q_out,
    __half*         __restrict__ k_cache,
    __half*         __restrict__ v_cache,
    const StepMeta* __restrict__ meta,
    int M, int row_stride, int n_q, int n_kv,
    int cache_stride, int ring_cap, bool use_tail,
    int rope_mode, float rope_theta, float eps, const BatchStep* batch=nullptr) {
    const int head_idx  = blockIdx.x;
    const int m         = blockIdx.y;
    const int lane      = threadIdx.x;
    const int start_pos = BATCH ? batch->prefix : meta->start_pos;
    const int pos       = start_pos + (BATCH ? batch->lane[m].seen :
                                     (meta->tree.visible[0] ? meta->tree.depth[m] : m));

    const __half* row_ptr = qkvg + (int64_t)m * row_stride;
    const bool is_q = (head_idx < n_q);
    const int  h    = is_q ? head_idx : (head_idx - n_q);

    const __half* src = is_q ? (row_ptr + h * 128) : (row_ptr + n_q * 128 + h * 128);
    const float*  nw  = is_q ? q_norm_w : k_norm_w;

    int i0, i1, i2, i3;
    if (rope_mode == ROPE_NORM) {
        i0 = 2 * lane;      i1 = 2 * lane + 1;
        i2 = 64 + 2 * lane; i3 = 64 + 2 * lane + 1;
    } else {
        i0 = lane;          i1 = lane + 64;
        i2 = lane + 32;     i3 = lane + 96;
    }

    float v0 = __half2float(src[i0]);
    float v1 = __half2float(src[i1]);
    float v2 = __half2float(src[i2]);
    float v3 = __half2float(src[i3]);

    float sq = v0 * v0 + v1 * v1 + v2 * v2 + v3 * v3;
    for (int off = 16; off > 0; off >>= 1) sq += __shfl_xor(sq, off);
    float inv_rms = rsqrtf(sq * (1.0f / 128.0f) + eps);

    v0 = v0 * inv_rms * nw[i0];
    v1 = v1 * inv_rms * nw[i1];
    v2 = v2 * inv_rms * nw[i2];
    v3 = v3 * inv_rms * nw[i3];

    if (rope_mode != ROPE_NONE) {
        float freq0 = powf(rope_theta, -2.0f * float(lane) / 128.0f);
        float c0, s0; sincosf(float(pos) * freq0, &s0, &c0);
        float r0 = v0 * c0 - v1 * s0, r1 = v0 * s0 + v1 * c0;
        v0 = r0; v1 = r1;

        float freq1 = powf(rope_theta, -2.0f * float(lane + 32) / 128.0f);
        float c1, s1; sincosf(float(pos) * freq1, &s1, &c1);
        float r2 = v2 * c1 - v3 * s1, r3 = v2 * s1 + v3 * c1;
        v2 = r2; v3 = r3;
    }

    if (is_q) {
        __half* dst = q_out + ((int64_t)m * n_q + h) * 128;
        dst[i0] = __float2half(v0); dst[i1] = __float2half(v1);
        dst[i2] = __float2half(v2); dst[i3] = __float2half(v3);
    } else {
        // Siblings share a RoPE position but must never share a KV slot.
        const int physical = start_pos + m;
        int slot = use_tail ? ring_cap+m : BATCH ? batch_slot(batch,m,pos,ring_cap)
                                                      : (ring_cap ? physical % ring_cap : physical);
        int64_t kv_off = ((int64_t)h * cache_stride + slot) * 128;
        __half* kd = k_cache + kv_off;
        kd[i0] = __float2half(v0); kd[i1] = __float2half(v1);
        kd[i2] = __float2half(v2); kd[i3] = __float2half(v3);

        const __half* vs = row_ptr + (n_q + n_kv) * 128 + h * 128;
        __half* vd = v_cache + kv_off;
        vd[i0] = vs[i0]; vd[i1] = vs[i1]; vd[i2] = vs[i2]; vd[i3] = vs[i3];
    }
}

template <int QR>
__global__ __launch_bounds__(128)
void kernel_flash_attn_splitk_g(
    const __half*   __restrict__ Q,
    const __half*   __restrict__ K_cache,
    const __half*   __restrict__ V_cache,
    float*          __restrict__ part_m,
    float*          __restrict__ part_l,
    float*          __restrict__ part_O,
    const StepMeta* __restrict__ meta,
    int M, int n_q, int n_kv, int cache_stride, int ring_cap,
    int window, bool causal, bool use_tail, float scale, int splits) {
    constexpr int KV_TILE = 32;
    const int tid    = threadIdx.x;
    const int wave   = tid >> 5;
    const int lane   = tid & 31;

    const int r_base = blockIdx.x * QR;
    const int q_grp  = blockIdx.y;
    const int split  = blockIdx.z;

    const int qh     = q_grp * 4 + wave;
    const int gqa    = n_q / n_kv;
    const int kvh    = qh / gqa;

    const int committed_len = meta->committed_len;
    const int q_start_pos   = meta->start_pos;
    const int total_keys    = meta->total_keys;

    const int r_last  = min(M - 1, r_base + QR - 1);
    const int max_pos = q_start_pos + r_last;
    const int min_pos = q_start_pos + r_base;

    int key_lo = (window > 0) ? max(0, min_pos - (window - 1)) : 0;
    int key_hi = causal ? min(total_keys, max_pos + 1) : total_keys;
    if (window > 0 && !causal) {
        key_lo = max(0, committed_len - (window - 1));
        key_hi = total_keys;
    }

    const int vis_len = max(0, key_hi - key_lo);
    const int s_beg   = key_lo + (vis_len * split) / splits;
    const int s_end   = key_lo + (vis_len * (split + 1)) / splits;

    float q_reg[QR][4];
    #pragma unroll
    for (int r = 0; r < QR; ++r) {
        int gr = r_base + r;
        if (gr < M && qh < n_q) {
            const __half* qp = Q + ((int64_t)gr * n_q + qh) * 128 + lane * 4;
            fp16x4 qh4 = __builtin_bit_cast(fp16x4, *reinterpret_cast<const uint2*>(qp));
            q_reg[r][0] = float(qh4[0]) * scale;
            q_reg[r][1] = float(qh4[1]) * scale;
            q_reg[r][2] = float(qh4[2]) * scale;
            q_reg[r][3] = float(qh4[3]) * scale;
        } else {
            q_reg[r][0] = q_reg[r][1] = q_reg[r][2] = q_reg[r][3] = 0.0f;
        }
    }

    float m_run[QR], l_run[QR], o_reg[QR][4];
    #pragma unroll
    for (int r = 0; r < QR; ++r) {
        m_run[r] = -1e30f;
        l_run[r] = 0.0f;
        o_reg[r][0] = o_reg[r][1] = o_reg[r][2] = o_reg[r][3] = 0.0f;
    }

    __shared__ __half sK[KV_TILE][128];
    __shared__ __half sV[KV_TILE][128];

    const __half* k_head = K_cache + (int64_t)kvh * cache_stride * 128;
    const __half* v_head = V_cache + (int64_t)kvh * cache_stride * 128;

    for (int kt = s_beg; kt < s_end; kt += KV_TILE) {
        const int n_tile = min(KV_TILE, s_end - kt);
        for (int idx = tid; idx < n_tile * 16; idx += 128) {
            int j   = idx >> 4;
            int d8  = (idx & 15) << 3;
            int pos = kt + j;
            int slot;
            if (use_tail && pos >= committed_len) slot = ring_cap + (pos - committed_len);
            else                                  slot = (ring_cap > 0) ? (pos % ring_cap) : pos;
            *reinterpret_cast<uint4*>(&sK[j][d8]) = *reinterpret_cast<const uint4*>(k_head + (int64_t)slot * 128 + d8);
            *reinterpret_cast<uint4*>(&sV[j][d8]) = *reinterpret_cast<const uint4*>(v_head + (int64_t)slot * 128 + d8);
        }
        __syncthreads();

        for (int j = 0; j < n_tile; ++j) {
            int k_pos = kt + j;
            fp16x4 kh4 = __builtin_bit_cast(fp16x4, *reinterpret_cast<const uint2*>(&sK[j][lane * 4]));
            fp16x4 vh4 = __builtin_bit_cast(fp16x4, *reinterpret_cast<const uint2*>(&sV[j][lane * 4]));
            float k0 = float(kh4[0]), k1 = float(kh4[1]), k2 = float(kh4[2]), k3 = float(kh4[3]);
            float v0 = float(vh4[0]), v1 = float(vh4[1]), v2 = float(vh4[2]), v3 = float(vh4[3]);

            #pragma unroll
            for (int r = 0; r < QR; ++r) {
                int gr = r_base + r;
                if (gr >= M) continue;
                int q_pos = q_start_pos + gr;
                bool valid = true;
                if (causal) {
                    if (k_pos > q_pos) valid = false;
                    if (window > 0 && k_pos < q_pos - (window - 1)) valid = false;
                }
                if (!valid) continue;

                float dot = q_reg[r][0] * k0 + q_reg[r][1] * k1 + q_reg[r][2] * k2 + q_reg[r][3] * k3;
                dot += __shfl_xor(dot, 16);
                dot += __shfl_xor(dot, 8);
                dot += __shfl_xor(dot, 4);
                dot += __shfl_xor(dot, 2);
                dot += __shfl_xor(dot, 1);

                float m_new = fmaxf(m_run[r], dot);
                float exp_old = (m_run[r] <= -1e29f) ? 0.0f : fast_exp(m_run[r] - m_new);
                float p       = fast_exp(dot - m_new);
                l_run[r]      = l_run[r] * exp_old + p;
                o_reg[r][0]   = o_reg[r][0] * exp_old + p * v0;
                o_reg[r][1]   = o_reg[r][1] * exp_old + p * v1;
                o_reg[r][2]   = o_reg[r][2] * exp_old + p * v2;
                o_reg[r][3]   = o_reg[r][3] * exp_old + p * v3;
                m_run[r]      = m_new;
            }
        }
        __syncthreads();
    }

    #pragma unroll
    for (int r = 0; r < QR; ++r) {
        int gr = r_base + r;
        if (gr < M && qh < n_q) {
            int64_t idx_sm = ((int64_t)split * M + gr) * n_q + qh;
            if (lane == 0) { part_m[idx_sm] = m_run[r]; part_l[idx_sm] = l_run[r]; }
            float* po = part_O + idx_sm * 128 + lane * 4;
            po[0] = o_reg[r][0]; po[1] = o_reg[r][1]; po[2] = o_reg[r][2]; po[3] = o_reg[r][3];
        }
    }
}

} // namespace perigee
