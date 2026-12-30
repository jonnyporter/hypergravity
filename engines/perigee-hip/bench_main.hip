// Perigee-HIP Kernel Correctness Verification & Microbenchmark Suite (Astra 6.3 ABI)
#include <hip/hip_runtime.h>
#include <hip/hip_fp16.h>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <random>
#include <atomic>
#include <thread>
#include <vector>

#include "gguf.hpp"
#include "q4k_kernels.hip"
#include "muse_kernels.hip"
#include "muse_engine.hip"

using namespace perigee;

static int failures = 0;
static const char* verdict(bool ok) {
    if (!ok) ++failures;
    return ok ? "PASS" : "FAIL";
}

// fmaxf normally discards a NaN operand. A NaN must fail a correctness test.
static float checked_max(float a, float b) {
    return std::isfinite(a) && std::isfinite(b) ? std::max(a,b) : INFINITY;
}

#define HIP_CHECK(call) do { \
    hipError_t err = (call); \
    if (err != hipSuccess) { \
        fprintf(stderr, "HIP error %s at %s:%d\n", hipGetErrorString(err), __FILE__, __LINE__); \
        std::exit(1); \
    } \
} while (0)

template<typename Cache>
__global__ void quantize_fixture(const __half* data, Cache* out) {
    const int i=threadIdx.x;
    const auto* p = data + blockIdx.x*128 + i;
    quant_store_wave32(out+blockIdx.x,__half2float(p[0]),__half2float(p[64]),
                       __half2float(p[32]),__half2float(p[96]),i);
}

static float unpack_q4_cache(const KvQ4Slot& row,int col) {
    const int g=col/32;
    const unsigned meta=row.scale_bias[g];
    const int code=(row.lo[g/2][col%32]>>(4*(g%2)))&15;
    const float zero=((meta&31)+32*(meta>>15))/4.f;
    const uint16_t scale=meta&0x7fe0u;
    __half h;
    std::memcpy(&h,&scale,sizeof(h));
    return __half2float(h)*(code-zero);
}

template<typename Cache>
static double pack_fixture(std::vector<__half>& data, std::vector<Cache>& rows) {
    __half* in;
    Cache* out;
    rows.resize(data.size()/128);
    HIP_CHECK(hipMalloc(&in,data.size()*sizeof(__half)));
    HIP_CHECK(hipMalloc(&out,rows.size()*sizeof(Cache)));
    HIP_CHECK(hipMemcpy(in,data.data(),data.size()*sizeof(__half),hipMemcpyHostToDevice));
    quantize_fixture<<<rows.size(),32>>>(in,out);
    HIP_CHECK(hipMemcpy(rows.data(),out,rows.size()*sizeof(Cache),hipMemcpyDeviceToHost));
    HIP_CHECK(hipFree(out));
    HIP_CHECK(hipFree(in));
    // Decode independently on the CPU to catch bugs shared by the GPU
    // quantizer and the corresponding WMMA fragment loads.
    double error=0, energy=0;
    for (size_t i=0; i<data.size(); ++i) {
        const auto& row=rows[i/128];
        const int g=(i%128)/32, j=i%32;
        double x=__half2float(data[i]);
        if constexpr (std::is_same_v<Cache,KvQ8Slot>) {
            data[i]=__float2half(__half2float(row.scale[(i%128)/16])*row.q[i%128]);
        } else if constexpr (std::is_same_v<Cache,KvQ6Slot>) {
            int low=(row.lo[g/2][j]>>(4*(g%2)))&15;
            int code=low+16*((row.hi[j]>>(g*2))&3)-31;
            data[i]=__float2half(__half2float(row.scale[g])*code);
        } else {
            data[i]=__float2half(unpack_q4_cache(row,i%128));
        }
        double delta=__half2float(data[i])-x;
        error+=delta*delta;
        energy+=x*x;
    }
    return std::sqrt(error/energy);
}

static inline float fp16_bits_to_f32(uint16_t h) {
    uint32_t s = (uint32_t)(h & 0x8000u) << 16;
    uint32_t e = (h >> 10) & 0x1Fu;
    uint32_t m = h & 0x03FFu;
    uint32_t f;
    if (e == 0) {
        if (m == 0) f = s;
        else {
            e = 1;
            while ((m & 0x0400u) == 0) { m <<= 1; e--; }
            m &= 0x03FFu;
            f = s | ((e + (127 - 15)) << 23) | (m << 13);
        }
    } else if (e == 31) {
        f = s | 0x7F800000u | (m << 13);
    } else {
        f = s | ((e + (127 - 15)) << 23) | (m << 13);
    }
    float out;
    std::memcpy(&out, &f, sizeof(float));
    return out;
}

static void cpu_dequant_q4k_row(const BlockQ4K* row, float* out, int K) {
    int nb = K / 256;
    for (int i = 0; i < nb; ++i) {
        const uint8_t* q = row[i].qs;
        float d   = fp16_bits_to_f32(row[i].d);
        float min = fp16_bits_to_f32(row[i].dmin);
        int is = 0;
        for (int j = 0; j < 256; j += 64) {
            auto get_sm = [&](int idx, uint8_t& sc, uint8_t& m) {
                if (idx < 4) {
                    sc = row[i].scales[idx] & 63;
                    m  = row[i].scales[idx + 4] & 63;
                } else {
                    sc = (row[i].scales[idx + 4] & 0xF) | ((row[i].scales[idx - 4] >> 6) << 4);
                    m  = (row[i].scales[idx + 4] >> 4)  | ((row[i].scales[idx]     >> 6) << 4);
                }
            };
            uint8_t sc, m;
            get_sm(is + 0, sc, m);
            float d1 = d * sc, m1 = min * m;
            get_sm(is + 1, sc, m);
            float d2 = d * sc, m2 = min * m;
            for (int l = 0; l < 32; ++l) *out++ = d1 * float(q[l] & 0xF) - m1;
            for (int l = 0; l < 32; ++l) *out++ = d2 * float(q[l] >> 4)  - m2;
            q += 32;
            is += 2;
        }
    }
}

// Reconstruct FP32 weights from Q4KTile (Q4K_N32_K256) to verify 100% lossless bit-for-bit repack!
__global__ void kernel_dequant_tile_to_f32(const Q4KTile* tiles, float* out, int N, int nb_k) {
    int nb   = blockIdx.x;
    int kb   = blockIdx.y;
    int lane = threadIdx.x; // 0..31
    int row  = nb * 32 + lane;
    if (row >= N) return;

    const Q4KTile* tile = tiles + (int64_t)nb * nb_k + kb;
    fp16x2 dm_h2 = __builtin_bit_cast(fp16x2, tile->dm[lane]);
    float d    = float(dm_h2[0]);
    float dmin = float(dm_h2[1]);
    uint32_t sm0 = tile->sm[0][lane];
    uint32_t sm1 = tile->sm[1][lane];
    uint32_t sm2 = tile->sm[2][lane];

    float* dst = out + (int64_t)row * (nb_k * 256) + kb * 256;
    for (int g = 0; g < 8; ++g) {
        uint32_t f12 = extract_sm12_dyn(g, sm0, sm1, sm2);
        float d_g = d    * float(f12 & 63u);
        float m_g = dmin * float(f12 >> 6);
        for (int j = 0; j < 4; ++j) {
            uint32_t qw = tile->q[g][lane][j];
            for (int u = 0; u < 8; ++u) {
                uint32_t qv = (qw >> (4 * ((u >> 1) + (u & 1)*4))) & 15u;
                dst[g * 32 + j * 8 + u] = d_g * float(qv) - m_g;
            }
        }
    }
}

// Cross-check all complete-tile paths against the generic split-K
// implementation with real GGUF scales. Also cover the final partial
// block and check that a canary beyond the requested rows is untouched.
static void verify_complete_tiles(const BlockQ4K* source, size_t count) {
    std::mt19937 random(507384);
    std::uniform_real_distribution<float> input(-2.f,2.f);
    auto check=[&]<class T>(int N,int K) {
        const size_t blocks=size_t(N)*(K/256);
        BlockQ4K* raw=nullptr;
        Q4KTile* weights=nullptr;
        size_t bytes=blocks*sizeof(BlockQ4K);
        HIP_CHECK(hipMalloc(&raw,bytes));
        HIP_CHECK(hipMalloc(&weights,bytes));
        size_t valid=std::min(blocks,count);
        HIP_CHECK(hipMemcpy(raw,source,valid*sizeof(BlockQ4K),hipMemcpyHostToDevice));
        while(valid<blocks) {
            const size_t n=std::min(valid,blocks-valid);
            HIP_CHECK(hipMemcpy(raw+valid,raw,n*sizeof(BlockQ4K),hipMemcpyDeviceToDevice));
            valid+=n;
        }
        launch_repack_q4k(raw,weights,N,K);
        HIP_CHECK(hipFree(raw));
        const int rows=N%256 ? 256 : 1024;
        std::vector<__half> a(size_t(rows)*K);
        for (auto& x:a) x=__float2half(input(random));
        __half* X=nullptr;
        T *Y=nullptr,*R=nullptr;
        HIP_CHECK(hipMalloc(&X,a.size()*sizeof(__half)));
        HIP_CHECK(hipMemcpy(X,a.data(),a.size()*sizeof(__half),hipMemcpyHostToDevice));
        HIP_CHECK(hipMalloc(&Y,size_t(rows)*N*sizeof(T)+256));
        HIP_CHECK(hipMalloc(&R,size_t(rows)*N*sizeof(T)));
        auto compare=[&](const char* label,int M,int cols,const T* expected) {
            const size_t size=size_t(M)*cols*sizeof(T);
            std::vector<uint8_t> ref(size),out(size+256);
            HIP_CHECK(hipMemcpy(ref.data(),expected,size,hipMemcpyDeviceToHost));
            HIP_CHECK(hipMemcpy(out.data(),Y,size+256,hipMemcpyDeviceToHost));
            const bool same=std::equal(ref.begin(),ref.end(),out.begin());
            const bool guard=std::all_of(out.begin()+size,out.end(),[](uint8_t x){return x==0xff;});
            printf("  [%s M=%4d N=%5d K=%5d %2d-bit] all outputs and guards %s\n",
                   label,M,cols,K,int(sizeof(T))*8,verdict(same && guard));
        };
        for (int M:{16,64,96,127,128,256}) {
            const size_t size=size_t(M)*N*sizeof(T);
            HIP_CHECK(hipMemset(Y,0xff,size+256));
            HIP_CHECK(hipMemset(R,0,size));
            if (M==16)
                kernel_q4k_wmma_regB_splitk<16,4,T><<<dim3(N/32,1),128>>>(weights,X,R,M,N,K);
            else if (K==6656)
                kernel_q4k_wmma_regB_splitk<32,2,T><<<dim3(N/32,(M+31)/32),64>>>(weights,X,R,M,N,K);
            else
                kernel_q4k_wmma_regB_splitk<32,4,T><<<dim3(N/32,(M+31)/32),128>>>(weights,X,R,M,N,K);
            launch_q4k_linear<T>(weights,X,Y,M,N,K,nullptr,nullptr,nullptr,false,true);
            compare("Split-K",M,N,R);
        }
        // A speculative queue can grow beyond 16 rows. Compare every
        // output with independent 16-row, four-part projections.
        if (K==6656) for (int M:{17,23,31,32}) {
            HIP_CHECK(hipMemset(Y,0xff,size_t(M)*N*sizeof(T)+256));
            kernel_q4k_wmma_regB_splitk<16,4,T><<<dim3(N/32,2),128>>>(weights,X,R,M,N,K);
            launch_q4k_linear<T>(weights,X,Y,M,N,K,nullptr,nullptr,nullptr,false,true,true);
            compare("Small queue",M,N,R);
        }
        // Keep the original, masked decoder as an independent reference.
        if constexpr (std::is_same_v<T,__half>) {
            if (N==39936) {
                const int width=N/2;
                T* split=nullptr;
                HIP_CHECK(hipMalloc(&split,size_t(256)*width*sizeof(T)));
                for (int M:{16,32,64,96,128,160,192,224,256}) {
                    launch_q4k_linear<T>(weights,X,R,M,N,K,nullptr,nullptr,nullptr,false,true);
                    kernel_swiglu_fused<<<dim3(width/256,M),256>>>(R,R+width,split,nullptr,M,width,N);
                    HIP_CHECK(hipMemset(Y,0xff,size_t(M)*width*sizeof(T)+256));
                    if (!launch_q4k_split_gate(weights,X,Y,M,width,K,nullptr))
                        throw std::runtime_error("split gate dispatch");
                    compare("Verifier gate",M,width,split);
                }
                const bool fallback=!launch_q4k_split_gate(weights,X,Y,16,width,K,nullptr,true)
                    && !launch_q4k_split_gate(weights,X,Y,32,width,K,nullptr,false,true)
                    && !launch_q4k_split_gate(weights,X,Y,31,width,K,nullptr);
                printf("  [Verifier alternate reduction] %s\n",verdict(fallback));
                HIP_CHECK(hipFree(split));
            }
            if (N%256==0) for (int M:{512,519,1024}) {
                HIP_CHECK(hipMemset(Y,0xff,size_t(M)*N*sizeof(T)+256));
                kernel_q4k_wmma_regB_ldsA_vec<1,8,4,T>
                    <<<dim3(N/256,(M+63)/64),256>>>(weights,X,R,M,N,K);
                launch_q4k_linear<T>(weights,X,Y,M,N,K);
                compare("Prompt projection",M,N,R);
                if (N==39936 && M%64==0) {
                    const int width=N/2;
                    const size_t bytes=size_t(M)*width*sizeof(T);
                    T* split=nullptr;
                    HIP_CHECK(hipMalloc(&split,bytes));
                    kernel_swiglu_fused<<<dim3(width/256,M),256>>>(R,R+width,split,nullptr,M,width,N);
                    HIP_CHECK(hipMemset(Y,0xff,bytes+256));
                    kernel_q4k_wmma_regB_ldsA_vec<1,8,4,T,true,true,true>
                        <<<dim3(M/64,width/128),256>>>(weights,X,Y,M,width,K);
                    compare("Fused gate",M,width,split);
                    HIP_CHECK(hipFree(split));
                }
            }
        }
        HIP_CHECK(hipFree(Y));
        HIP_CHECK(hipFree(R));
        HIP_CHECK(hipFree(X));
        HIP_CHECK(hipFree(weights));
    };
    check.template operator()<__half>(39936,6656);
    check.template operator()<__half>(8704,6656);
    check.template operator()<__half>(6656,19968);
    check.template operator()<__half>(6656,4096);
    // Like the vocabulary projection, this has a partial 128-column tile.
    check.template operator()<float>(2080,6656);
}

static void verify_q4k_correctness(const BlockQ4K* real_blocks, int N_test, int K_test) {
    printf("=== 1. Astra 6.3 Q4K_N32_K256 Lossless Repack + GEMV + WMMA Correctness (N=%d, K=%d) ===\n",
           N_test, K_test);
    int nb_k = K_test / 256;
    size_t w_bytes = (size_t)N_test * nb_k * sizeof(BlockQ4K);

    std::vector<float> W_ref((size_t)N_test * K_test);
    for (int r = 0; r < N_test; ++r) {
        cpu_dequant_q4k_row(real_blocks + (size_t)r * nb_k, W_ref.data() + (size_t)r * K_test, K_test);
    }

    BlockQ4K* d_raw = nullptr;
    Q4KTile*  d_w   = nullptr;
    float*    d_deq = nullptr;
    float*    d_partials = nullptr;
    float*    d_xsum = nullptr;
    HIP_CHECK(hipMalloc(&d_raw, w_bytes));
    HIP_CHECK(hipMalloc(&d_w, w_bytes));
    HIP_CHECK(hipMalloc(&d_deq, (size_t)N_test * K_test * sizeof(float)));
    HIP_CHECK(hipMalloc(&d_partials, (size_t)8 * N_test * sizeof(float)));
    HIP_CHECK(hipMalloc(&d_xsum, (size_t)(K_test / 32) * sizeof(float)));
    HIP_CHECK(hipMemcpy(d_raw, real_blocks, w_bytes, hipMemcpyHostToDevice));
    launch_repack_q4k(d_raw, d_w, N_test, K_test);

    // 1a. Lossless bit-for-bit dequantization check
    kernel_dequant_tile_to_f32<<<dim3(N_test / 32, nb_k), dim3(32)>>>(d_w, d_deq, N_test, nb_k);
    HIP_CHECK(hipDeviceSynchronize());
    std::vector<float> W_gpu((size_t)N_test * K_test);
    HIP_CHECK(hipMemcpy(W_gpu.data(), d_deq, W_gpu.size() * sizeof(float), hipMemcpyDeviceToHost));
    float max_deq_err = 0.0f;
    for (size_t i = 0; i < W_ref.size(); ++i) {
        max_deq_err = checked_max(max_deq_err, fabsf(W_ref[i] - W_gpu[i]));
    }
    printf("  [Lossless Q4K_N32_K256 vs GGML CPU ref] max_abs_err = %.8e %s\n",
           max_deq_err, (max_deq_err == 0.0f ? "EXACT BIT-FOR-BIT PASS" : verdict(max_deq_err < 1e-6f)));

    // 1b. Embed Q4K check
    std::vector<int32_t> h_ids = {0, 7, 31, N_test - 1};
    int32_t* d_ids = nullptr;
    __half* d_emb = nullptr;
    HIP_CHECK(hipMalloc(&d_ids, h_ids.size() * sizeof(int32_t)));
    HIP_CHECK(hipMalloc(&d_emb, h_ids.size() * K_test * sizeof(__half)));
    HIP_CHECK(hipMemcpy(d_ids, h_ids.data(), h_ids.size() * sizeof(int32_t), hipMemcpyHostToDevice));
    kernel_embed_q4k<false><<<(int)h_ids.size(), 256>>>(d_raw, d_ids, d_emb, K_test, 1e-5f);
    HIP_CHECK(hipDeviceSynchronize());
    std::vector<__half> h_emb(h_ids.size() * K_test);
    HIP_CHECK(hipMemcpy(h_emb.data(), d_emb, h_emb.size() * sizeof(__half), hipMemcpyDeviceToHost));
    float max_emb_err = 0.0f;
    for (size_t t = 0; t < h_ids.size(); ++t) {
        int r = h_ids[t];
        for (int k = 0; k < K_test; ++k) {
            max_emb_err = checked_max(max_emb_err, fabsf(__half2float(h_emb[t * K_test + k]) - W_ref[(size_t)r * K_test + k]));
        }
    }
    printf("  [Embed Q4K raw vs GGML CPU ref]         max_abs_err = %.8e %s\n",
           max_emb_err, verdict(max_emb_err < 1e-3f));

    // 1c. Verify ALL dispatch regimes: M=1 (xsum+splitK), M=4 (multirow), M=11 & M=16 (regB WMMA),
    //     M=24 & M=32 (32x32 regB WMMA), M=48 & M=64 (64x64 LDS WMMA), M=128 & M=192 (64x128 LDS WMMA + regB_ldsA)
    std::mt19937 rng(42);
    std::uniform_real_distribution<float> dist(-1.0f, 1.0f);

    int test_Ms[] = {1, 4, 11, 16, 24, 32, 48, 64, 128, 192};
    for (int M : test_Ms) {
        std::vector<__half> h_X((size_t)M * K_test);
        std::vector<float>  h_Xf((size_t)M * K_test);
        for (size_t i = 0; i < h_X.size(); ++i) {
            h_X[i]  = __float2half(dist(rng));
            h_Xf[i] = __half2float(h_X[i]);
        }
        std::vector<float> Y_ref((size_t)M * N_test, 0.0f);
        for (int m = 0; m < M; ++m) {
            for (int n = 0; n < N_test; ++n) {
                double s = 0.0;
                const float* xr = h_Xf.data() + (size_t)m * K_test;
                const float* wr = W_ref.data() + (size_t)n * K_test;
                for (int k = 0; k < K_test; ++k) s += (double)xr[k] * (double)wr[k];
                Y_ref[(size_t)m * N_test + n] = (float)s;
            }
        }

        __half* d_X = nullptr;
        float*  d_Y = nullptr;
        HIP_CHECK(hipMalloc(&d_X, h_X.size() * sizeof(__half)));
        HIP_CHECK(hipMalloc(&d_Y, Y_ref.size() * sizeof(float)));
        HIP_CHECK(hipMemcpy(d_X, h_X.data(), h_X.size() * sizeof(__half), hipMemcpyHostToDevice));
        HIP_CHECK(hipMemset(d_Y, 0, Y_ref.size() * sizeof(float)));

        if (M == 1) {
            kernel_compute_xsum<<<dim3((K_test / 32 + 255) / 256, 1), dim3(256)>>>(d_X, d_xsum, 1, K_test);
        }
        launch_q4k_linear<float>(d_w, d_X, d_Y, M, N_test, K_test, (M == 1 ? d_xsum : nullptr), d_partials);
        HIP_CHECK(hipDeviceSynchronize());

        std::vector<float> Y_gpu(Y_ref.size());
        HIP_CHECK(hipMemcpy(Y_gpu.data(), d_Y, Y_gpu.size() * sizeof(float), hipMemcpyDeviceToHost));

        float max_abs = 0.0f, max_ref = 0.0f;
        double sum_sq_err = 0.0, sum_sq_ref = 0.0;
        for (size_t i = 0; i < Y_ref.size(); ++i) {
            float err = fabsf(Y_gpu[i] - Y_ref[i]);
            max_abs = checked_max(max_abs, err);
            max_ref = checked_max(max_ref, fabsf(Y_ref[i]));
            sum_sq_err += (double)err * err;
            sum_sq_ref += (double)Y_ref[i] * Y_ref[i];
        }
        double rel_l2 = sqrt(sum_sq_err / (sum_sq_ref + 1e-12));
        printf("  [M=%3d] max_abs=%.5e (max_val=%.3f) rel_L2=%.5e %s\n",
               M, max_abs, max_ref, rel_l2, verdict(rel_l2 < 1e-3));

        // Also check M=1 fused FFN Gate+Up+SwiGLU+x_sum and 3-split intra GEMV!
        if (M == 1) {
            const int half_n = N_test / 2;
            const int nb_k = K_test / 256;
            __half* d_act = nullptr;
            float*  d_xs_out = nullptr;
            HIP_CHECK(hipMalloc(&d_act, half_n * sizeof(__half)));
            HIP_CHECK(hipMalloc(&d_xs_out, (half_n / 32) * sizeof(float)));
            kernel_q4k_m1_ffn_gate_up_swiglu<2, true><<<half_n / 32, 64>>>(
                d_w, d_w + (size_t)(half_n / 32) * nb_k, d_X, d_xsum, d_act, d_xs_out, half_n, nb_k);
            HIP_CHECK(hipDeviceSynchronize());
            std::vector<__half> h_act(half_n);
            std::vector<float>  h_xso(half_n / 32);
            HIP_CHECK(hipMemcpy(h_act.data(), d_act, half_n * sizeof(__half), hipMemcpyDeviceToHost));
            HIP_CHECK(hipMemcpy(h_xso.data(), d_xs_out, (half_n / 32) * sizeof(float), hipMemcpyDeviceToHost));
            float ea = 0.0f, ex = 0.0f;
            for (int g = 0; g < half_n / 32; ++g) {
                float rxs = 0.0f;
                for (int i = 0; i < 32; ++i) {
                    int n = g * 32 + i;
                    float gv = Y_ref[n], uv = Y_ref[half_n + n];
                    __half rh = __float2half((gv / (1.0f + expf(-gv))) * uv);
                    ea = checked_max(ea, fabsf(__half2float(h_act[n]) - __half2float(rh)));
                    rxs += __half2float(rh);
                }
                ex = checked_max(ex, fabsf(h_xso[g] - rxs));
            }
            printf("  [M=  1 Fused Gate+Up+SwiGLU+xsum] err_act=%.3e err_xsum=%.3e %s\n",
                   ea, ex, verdict(ea < 1e-2f && ex < 2e-2f));
            HIP_CHECK(hipFree(d_act));
            HIP_CHECK(hipFree(d_xs_out));

            // Check 3-split intra GEMV + reduce
            HIP_CHECK(hipMemset(d_Y, 0, Y_ref.size() * sizeof(float)));
            kernel_q4k_gemv_n32_split_intra<2, true><<<dim3((N_test + 31) / 32, 3), 64>>>(
                d_w, d_X, d_xsum, d_partials, N_test, nb_k, 3);
            kernel_reduce_splitk<float><<<(N_test + 255) / 256, 256>>>(d_partials, d_Y, N_test, 3);
            HIP_CHECK(hipDeviceSynchronize());
            HIP_CHECK(hipMemcpy(Y_gpu.data(), d_Y, Y_gpu.size() * sizeof(float), hipMemcpyDeviceToHost));
            double sq_e = 0.0;
            for (size_t i = 0; i < Y_ref.size(); ++i) { double e = Y_gpu[i] - Y_ref[i]; sq_e += e * e; }
            double rl2 = sqrt(sq_e / (sum_sq_ref + 1e-12));
            printf("  [M=  1 3-split+intra2w] rel_L2=%.5e %s\n", rl2, verdict(rl2 < 1e-5));
        }

        // Also check regB_ldsA_vec on M=128 (both M_INNER=false and M_INNER=true!)
        if (M == 128) {
            HIP_CHECK(hipMemset(d_Y, 0, Y_ref.size() * sizeof(float)));
            dim3 g((M + 63) / 64, (N_test + 127) / 128);
            kernel_q4k_wmma_regB_ldsA_vec<1, 4, 4, float, true><<<g, 128>>>(d_w, d_X, d_Y, M, N_test, K_test);
            HIP_CHECK(hipDeviceSynchronize());
            HIP_CHECK(hipMemcpy(Y_gpu.data(), d_Y, Y_gpu.size() * sizeof(float), hipMemcpyDeviceToHost));
            double sq_e = 0.0;
            for (size_t i = 0; i < Y_ref.size(); ++i) {
                double e = Y_gpu[i] - Y_ref[i]; sq_e += e * e;
            }
            double rl2 = sqrt(sq_e / (sum_sq_ref + 1e-12));
            printf("  [M=128 regB_ldsA_vec M_INNER] rel_L2=%.5e %s\n", rl2, verdict(rl2 < 1e-3));
        }

        HIP_CHECK(hipFree(d_X));
        HIP_CHECK(hipFree(d_Y));
    }

    HIP_CHECK(hipFree(d_raw));
    HIP_CHECK(hipFree(d_w));
    HIP_CHECK(hipFree(d_deq));
    HIP_CHECK(hipFree(d_partials));
    HIP_CHECK(hipFree(d_xsum));
    HIP_CHECK(hipFree(d_ids));
    HIP_CHECK(hipFree(d_emb));
}

template <typename Fn>
static float time_kernel_ms(Fn&& fn, int warmup = 10, int iters = 50) {
    for (int i = 0; i < warmup; ++i) fn();
    HIP_CHECK(hipDeviceSynchronize());
    auto t0 = std::chrono::steady_clock::now();
    for (int i = 0; i < iters; ++i) fn();
    HIP_CHECK(hipDeviceSynchronize());
    auto t1 = std::chrono::steady_clock::now();
    return (float)(std::chrono::duration<double, std::milli>(t1 - t0).count() / iters);
}

// Isolate the two FFN paths under a small memory budget. Rotate through
// five actual layers. A paired sample uses the same layer order and the
// same input for both implementations. Generate no tokens in this mode.
static int benchmark_gates(const char* file) {
    GgufFile gf;
    if (!gf.open(file,true) || !check_muse_layout(gf,false,8192)) return 2;
    constexpr int K=6656,N=19968,capacity=1024,layers=5;
    constexpr size_t halfTiles=size_t(N/32)*(K/256);
    Q4KTile* weights=nullptr;
    BlockQ4K* raw=nullptr;
    HIP_CHECK(hipMalloc(&weights,2*layers*halfTiles*sizeof(Q4KTile)));
    HIP_CHECK(hipMalloc(&raw,halfTiles*sizeof(Q4KTile)));
    int at=0;
    for (int il:{0,12,25,38,51}) {
        const std::string prefix="blk."+std::to_string(il)+".";
        for (const char* name:{"ffn_gate.weight","ffn_up.weight"}) {
            const auto& t=gf.require_tensor(prefix+name);
            HIP_CHECK(hipMemcpy(raw,gf.tensor_data(t),t.n_bytes(),hipMemcpyHostToDevice));
            launch_repack_q4k(raw,weights+at*halfTiles,N,K);
            ++at;
        }
    }
    HIP_CHECK(hipFree(raw));

    __half *x=nullptr,*both=nullptr,*out=nullptr;
    std::mt19937 rng(701369);
    std::uniform_real_distribution<float> value(-2,2);
    std::vector<__half> input(capacity*K);
    for (auto& a:input) a=__float2half(value(rng));
    HIP_CHECK(hipMalloc(&x,input.size()*sizeof(__half)));
    HIP_CHECK(hipMemcpy(x,input.data(),input.size()*sizeof(__half),hipMemcpyHostToDevice));
    HIP_CHECK(hipMalloc(&both,2*capacity*N*sizeof(__half)));
    HIP_CHECK(hipMalloc(&out,capacity*N*sizeof(__half)));

    puts("rows,pair,first,iterations,channels_checked,split_us,fused_us");
    for (int m:{16,32,64,128,256,512,1024}) {
        auto launch=[&](bool fused,int i) {
            const auto* w=weights+2*halfTiles*(i%layers);
            if (fused) {
                if (m<=256) {
                    if (!launch_q4k_split_gate(w,x,out,m,N,K,nullptr))
                        throw std::runtime_error("unsupported verifier matrix");
                } else {
                    kernel_q4k_wmma_regB_ldsA_vec<1,8,4,__half,true,true,true>
                        <<<dim3(m/64,N/128),256>>>(w,x,out,m,N,K);
                }
            } else {
                if (m<=256) {
                    launch_q4k_linear<__half>(w,x,both,m,2*N,K,nullptr,nullptr,nullptr,false,true);
                    kernel_swiglu_fused<<<dim3(N/256,m),256>>>(both,both+N,out,nullptr,m,N,2*N);
                } else {
                    launch_q4k_linear<__half>(w,x,both,m,N,K);
                    launch_q4k_linear<__half>(w+halfTiles,x,both+m*N,m,N,K);
                    kernel_swiglu_fused<<<dim3(N/256,m),256>>>(both,both+m*N,out,nullptr,m,N,N);
                }
            }
        };
        std::vector<uint16_t> ref(m*N),actual(m*N);
        for (int i=0;i<layers;++i) {
            launch(false,i);
            HIP_CHECK(hipMemcpy(ref.data(),out,ref.size()*2,hipMemcpyDeviceToHost));
            HIP_CHECK(hipMemset(out,0xff,actual.size()*2));
            launch(true,i);
            HIP_CHECK(hipMemcpy(actual.data(),out,actual.size()*2,hipMemcpyDeviceToHost));
            if (ref!=actual) {
                fprintf(stderr,"Gate mismatch at %d rows, layer index %d\n",m,i);
                return 1;
            }
        }
        const int n=m<=32 ? 20 : m<=128 ? 10 : 5;
        auto measure=[&](bool fused) {
            int i=0;
            return 1000.*time_kernel_ms([&]() { launch(fused,i++); },layers,n);
        };
        for (int j=0;j<28;++j) {
            const bool first=j%2==0;
            const auto a=measure(first),b=measure(!first);
            printf("%d,%d,%s,%d,%d,%.4f,%.4f\n",m,j+1,first?"fused":"split",n,
                   layers*m*N,first?b:a,first?a:b);
        }
        fflush(stdout);
    }
    HIP_CHECK(hipFree(x));
    HIP_CHECK(hipFree(both));
    HIP_CHECK(hipFree(out));
    HIP_CHECK(hipFree(weights));
    return 0;
}

// Experimental path for --projections only. This kernel beat the 32-column
// projection in isolation, but 32 paired full requests split 16 to 16.
// Two of the 16-row projections have just 208 output tiles at N=32.
// Split the output stripe in half to keep twice as many groups in
// flight. Within a wave each pair of lanes unpacks the two K fragments
// of one channel. The four K partitions and their sum stay unchanged.
__global__ __launch_bounds__(128)
void kernel_q4k_project_16x16(
    const Q4KTile* __restrict__ weights, const __half* __restrict__ input,
    __half* __restrict__ output, int N, int K) {
    const int part=threadIdx.x>>5, lane=threadIdx.x&31;
    const int l=lane&15, h=lane>>4;
    const int band=blockIdx.x, col=(band&1)*16+l;
    const int tiles=K/256;
    const auto* first=weights+size_t(band/2)*tiles;
    fp32x8 acc{};
    for (int kb=part; kb<tiles; kb+=4) {
        const auto* tile=first+kb;
        uint2 data[8];
        #pragma unroll
        for (int g=0;g<8;++g)
            __builtin_memcpy(&data[g],tile->q[g][col]+h*2,sizeof(uint2));
        const auto dm=__builtin_bit_cast(fp16x2,tile->dm[col]);
        const uint32_t sm0=tile->sm[0][col],sm1=tile->sm[1][col],sm2=tile->sm[2][col];
        #pragma unroll
        for (int g=0;g<8;++g) {
            const uint32_t f=extract_sm12_dyn(g,sm0,sm1,sm2);
            const uint32_t bits=0x64006400u|(f&63u)|((f&0xfc0u)<<10);
            const fp16x2 sm=(__builtin_bit_cast(fp16x2,bits)-fp16x2{1024,1024})*dm;
            const fp16x2 dh{sm[0],sm[0]},bh{-sm[1],-sm[1]};
            fp16x16 b[2];
            broadcast_wmma_channels(dequant_q4k_16_fast<true>(data[g].x,data[g].y,dh,bh),b[0],b[1]);
            #pragma unroll
            for (int i=0;i<2;++i) {
                fp16x16 a;
                __builtin_memcpy(&a,input+l*K+kb*256+32*g+16*i,32);
                acc=__builtin_amdgcn_wmma_f32_16x16x16_f16_w32(a,b[i],acc);
            }
        }
    }
    __shared__ float sums[4][8][32];
    #pragma unroll
    for (int i=0;i<8;++i) sums[part][i][lane]=acc[i];
    __syncthreads();
    #pragma unroll
    for (int i=0;i<2;++i) {
        int j=i*4+part;
        float value=sums[0][j][lane];
        #pragma unroll
        for(int w=1;w<4;++w) value+=sums[w][j][lane];
        output[(2*j+h)*N+band*16+l]=__float2half(value);
    }
}


// Compare complete 16-row output projections with identical inputs,
// repacked Q4_K weights and four-way K reduction. Reserve fewer than
// 900 MiB even when rotating through eleven large down projections.
static bool verify_projections(const GgufFile& gf, bool timing) {
    constexpr int M=16,N=6656;
    const int layers=timing ? 11 : 1;
    bool exact=true;
    if (timing) puts("input,pair,first,iterations,channels_checked,wide_us,narrow_us");
    for (int K : {4096,19968}) {
        const size_t tiles=size_t(N/32)*(K/256);
        const auto bytes=tiles*sizeof(Q4KTile);
        BlockQ4K* raw=nullptr;
        Q4KTile* weights=nullptr;
        HIP_CHECK(hipMalloc(&raw,bytes));
        HIP_CHECK(hipMalloc(&weights,layers*bytes));
        for (int i=0;i<layers;++i) {
            const std::string name="blk."+std::to_string(i*5)+
                (K==4096 ? ".attn_output.weight" : ".ffn_down.weight");
            const auto& t=gf.require_tensor(name);
            if (t.n_bytes()!=bytes || t.ne[0]!=uint64_t(K) || t.ne[1]!=N)
                throw std::runtime_error("unexpected projection shape");
            HIP_CHECK(hipMemcpy(raw,gf.tensor_data(t),bytes,hipMemcpyHostToDevice));
            launch_repack_q4k(raw,weights+i*tiles,N,K);
        }
        HIP_CHECK(hipFree(raw));
        __half *x=nullptr,*out=nullptr;
        HIP_CHECK(hipMalloc(&x,size_t(M)*K*sizeof(__half)));
        HIP_CHECK(hipMalloc(&out,M*N*sizeof(__half)));
        auto launch=[&](bool narrow,int i) {
            const auto* w=weights+(i%layers)*tiles;
            if (narrow) kernel_q4k_project_16x16<<<N/16,128>>>(w,x,out,N,K);
            else kernel_q4k_wmma_regB_splitk<16,4,__half><<<N/32,128>>>(w,x,out,M,N,K);
        };
        std::mt19937 rng(78113);
        std::uniform_real_distribution<float> value(-3,3);
        std::vector<__half> input(size_t(M)*K);
        std::vector<uint16_t> ref(M*N),actual(M*N);
        for (int i=0;i<layers;++i) {
            for(auto& a:input) a=__float2half(value(rng));
            HIP_CHECK(hipMemcpy(x,input.data(),input.size()*sizeof(__half),hipMemcpyHostToDevice));
            launch(false,i);
            HIP_CHECK(hipMemcpy(ref.data(),out,ref.size()*sizeof(uint16_t),hipMemcpyDeviceToHost));
            HIP_CHECK(hipMemset(out,0xff,ref.size()*sizeof(uint16_t)));
            launch(true,i);
            HIP_CHECK(hipMemcpy(actual.data(),out,actual.size()*sizeof(uint16_t),hipMemcpyDeviceToHost));
            if (ref!=actual) {
                fprintf(stderr,"Projection mismatch for K=%d, layer %d\n",K,i*5);
                exact=false;
            }
        }
        if (timing && exact) {
            const int iterations=K==4096 ? layers*8 : layers*2;
            auto measure=[&](bool narrow) {
                int index=0;
                return 1000.*time_kernel_ms([&]() {launch(narrow,index++);},layers,iterations);
            };
            for(int i=0;i<40;++i) {
                const bool first=i%2==0;
                auto a=measure(first),b=measure(!first);
                printf("%d,%d,%s,%d,%d,%.4f,%.4f\n",K,i+1,first?"narrow":"wide",
                       iterations,layers*M*N,first?b:a,first?a:b);
            }
            fflush(stdout);
        }
        HIP_CHECK(hipFree(x));
        HIP_CHECK(hipFree(out));
        HIP_CHECK(hipFree(weights));
    }
    return exact;
}

static void benchmark_q4k_shapes() {
    printf("\n=== 2. RX 7900 XTX Q4K_N32_K256 GEMV & WMMA Microbenchmarks (Muse 30B Shapes) ===\n");
    struct Shape { const char* name; int K; int N; };
    Shape shapes[] = {
        {"Q+K+V+Gate (fused)",  6656,   8704},
        {"Attn O-proj",         4096,   6656},
        {"FFN Gate/Up (1x)",    6656,  19968},
        {"FFN Gate+Up (fused)", 6656,  39936},
        {"FFN Down",           19968,   6656},
        {"LM Head (202K)",      6656, 202048},
    };

    int max_M = 1024;
    int max_K = 19968;
    int max_N = 202048;
    size_t max_w_bytes = (size_t)(max_N / 32) * (6656 / 256) * sizeof(Q4KTile);
    Q4KTile* d_W = nullptr;
    __half* d_X = nullptr;
    __half* d_Y = nullptr;
    float*  d_xsum = nullptr;
    float*  d_partials = nullptr;
    HIP_CHECK(hipMalloc(&d_W, max_w_bytes));
    HIP_CHECK(hipMalloc(&d_X, (size_t)max_M * max_K * sizeof(__half)));
    HIP_CHECK(hipMalloc(&d_Y, (size_t)max_M * max_N * sizeof(__half)));
    HIP_CHECK(hipMalloc(&d_xsum, (size_t)(max_K / 32) * sizeof(float)));
    HIP_CHECK(hipMalloc(&d_partials, (size_t)8 * max_N * sizeof(float)));
    HIP_CHECK(hipMemset(d_W, 0x35, max_w_bytes));
    HIP_CHECK(hipMemset(d_X, 0x3C, (size_t)max_M * max_K * sizeof(__half)));
    HIP_CHECK(hipMemset(d_xsum, 0, (size_t)(max_K / 32) * sizeof(float)));

    printf("\n--- M=1 GEMV Sweep (Useful Packed-Weight Bandwidth GB/s, Target >= 820 GB/s) ---\n");
    printf("%-22s | %7s | %10s | %10s | %10s | %10s | %10s\n",
           "Projection", "W (MB)", "1-split", "2-split", "4-split", "intra-4w", "intra-2w");
    for (auto& s : shapes) {
        double w_gb = (double)s.N * (s.K / 256) * 144.0 / 1e9;
        int nb_k = s.K / 256;

        float t_s1 = time_kernel_ms([&]() {
            kernel_q4k_gemv_n32_k256<true, false, __half><<<dim3((s.N + 127) / 128, 1), 128>>>(
                d_W, d_X, d_xsum, d_Y, nullptr, s.N, nb_k, 1);
        }, 10, 80);
        float t_s2 = time_kernel_ms([&]() {
            kernel_q4k_gemv_n32_k256<true, true, __half><<<dim3((s.N + 127) / 128, 2), 128>>>(
                d_W, d_X, d_xsum, d_Y, d_partials, s.N, nb_k, 2);
            kernel_reduce_splitk<__half><<<(s.N + 255) / 256, 256>>>(d_partials, d_Y, s.N, 2);
        }, 10, 80);
        float t_s4 = time_kernel_ms([&]() {
            kernel_q4k_gemv_n32_k256<true, true, __half><<<dim3((s.N + 127) / 128, 4), 128>>>(
                d_W, d_X, d_xsum, d_Y, d_partials, s.N, nb_k, 4);
            kernel_reduce_splitk<__half><<<(s.N + 255) / 256, 256>>>(d_partials, d_Y, s.N, 4);
        }, 10, 80);
        float t_i4 = time_kernel_ms([&]() {
            kernel_q4k_gemv_n32_intra_splitk<4, true, __half><<<(s.N + 31) / 32, 128>>>(
                d_W, d_X, d_xsum, d_Y, s.N, nb_k);
        }, 10, 80);
        float t_i2 = time_kernel_ms([&]() {
            kernel_q4k_gemv_n32_intra_splitk<2, true, __half><<<(s.N + 31) / 32, 64>>>(
                d_W, d_X, d_xsum, d_Y, s.N, nb_k);
        }, 10, 80);

        printf("%-22s | %7.2f | %7.1f GB | %7.1f GB | %7.1f GB | %7.1f GB | %7.1f GB\n",
               s.name, w_gb * 1e3,
               w_gb / (t_s1 * 1e-3), w_gb / (t_s2 * 1e-3), w_gb / (t_s4 * 1e-3),
               w_gb / (t_i4 * 1e-3), w_gb / (t_i2 * 1e-3));
    }

    printf("\n--- M=1 GEMV with rotating weight buffers ---\n");
    // Rotate through as many disjoint copies as fit. Cache residency can vary.
    printf("%-22s | %7s | %8s | %8s | %8s | %8s | %8s | %8s\n",
           "Projection", "W (MB)", "intra2w", "intra4w", "intra6w", "2sp+i2w", "3sp+i2w", "3sp+i1w");
    for (auto& s : shapes) {
        size_t w_tiles = (size_t)(s.N / 32) * (s.K / 256);
        size_t w_bytes = w_tiles * sizeof(Q4KTile);
        int n_copies = std::max(1, (int)std::min<size_t>(16, max_w_bytes / w_bytes));
        double w_gb = (double)w_bytes / 1e9;
        int nb_k = s.K / 256;

        auto time_cold = [&](auto&& launch_one) {
            int iters = std::max(40, n_copies * 5);
            for (int i = 0; i < n_copies; ++i) launch_one(d_W + (size_t)i * w_tiles);
            HIP_CHECK(hipDeviceSynchronize());
            auto t0 = std::chrono::steady_clock::now();
            for (int i = 0; i < iters; ++i) launch_one(d_W + (size_t)(i % n_copies) * w_tiles);
            HIP_CHECK(hipDeviceSynchronize());
            auto t1 = std::chrono::steady_clock::now();
            return (float)(std::chrono::duration<double, std::milli>(t1 - t0).count() / iters);
        };

        float t_i2 = time_cold([&](const Q4KTile* wp) {
            kernel_q4k_gemv_n32_intra_splitk<2, true, __half><<<(s.N + 31) / 32, 64>>>(wp, d_X, d_xsum, d_Y, s.N, nb_k);
        });
        float t_i4 = time_cold([&](const Q4KTile* wp) {
            kernel_q4k_gemv_n32_intra_splitk<4, true, __half><<<(s.N + 31) / 32, 128>>>(wp, d_X, d_xsum, d_Y, s.N, nb_k);
        });
        float t_i6 = time_cold([&](const Q4KTile* wp) {
            kernel_q4k_gemv_n32_intra_splitk<6, true, __half><<<(s.N + 31) / 32, 192>>>(wp, d_X, d_xsum, d_Y, s.N, nb_k);
        });
        float t_2s2 = time_cold([&](const Q4KTile* wp) {
            kernel_q4k_gemv_n32_split_intra<2, true><<<dim3((s.N + 31) / 32, 2), 64>>>(wp, d_X, d_xsum, d_partials, s.N, nb_k, 2);
            kernel_reduce_splitk<__half><<<(s.N + 255) / 256, 256>>>(d_partials, d_Y, s.N, 2);
        });
        float t_3s2 = time_cold([&](const Q4KTile* wp) {
            kernel_q4k_gemv_n32_split_intra<2, true><<<dim3((s.N + 31) / 32, 3), 64>>>(wp, d_X, d_xsum, d_partials, s.N, nb_k, 3);
            kernel_reduce_splitk<__half><<<(s.N + 255) / 256, 256>>>(d_partials, d_Y, s.N, 3);
        });
        float t_3s1 = time_cold([&](const Q4KTile* wp) {
            kernel_q4k_gemv_n32_split_intra<1, true><<<dim3((s.N + 31) / 32, 3), 32>>>(wp, d_X, d_xsum, d_partials, s.N, nb_k, 3);
            kernel_reduce_splitk<__half><<<(s.N + 255) / 256, 256>>>(d_partials, d_Y, s.N, 3);
        });
        printf("%-22s | %7.2f | %6.1f G | %6.1f G | %6.1f G | %6.1f G | %6.1f G | %6.1f G\n",
               s.name, w_gb * 1e3,
               w_gb / (t_i2 * 1e-3), w_gb / (t_i4 * 1e-3), w_gb / (t_i6 * 1e-3),
               w_gb / (t_2s2 * 1e-3), w_gb / (t_3s2 * 1e-3), w_gb / (t_3s1 * 1e-3));
    }
    // Cold Fused FFN Gate+Up + SwiGLU + x_sum (149.51 MB x 5 copies = 747 MB!)
    {
        const int n_ff = 19968, K = 6656, nb_k = K / 256;
        size_t half_tiles = (size_t)(n_ff / 32) * nb_k;
        size_t full_tiles = half_tiles * 2;
        int n_copies = 5;
        double w_gb = (double)(full_tiles * sizeof(Q4KTile)) / 1e9;
        auto time_fused = [&](int waves) {
            int iters = 40;
            for (int i = 0; i < 5; ++i) {
                const Q4KTile* wp = d_W + (size_t)i * full_tiles;
                if (waves == 2) kernel_q4k_m1_ffn_gate_up_swiglu<2, true><<<n_ff / 32, 64>>>(wp, wp + half_tiles, d_X, d_xsum, d_Y, d_partials, n_ff, nb_k);
                else            kernel_q4k_m1_ffn_gate_up_swiglu<4, true><<<n_ff / 32, 128>>>(wp, wp + half_tiles, d_X, d_xsum, d_Y, d_partials, n_ff, nb_k);
            }
            HIP_CHECK(hipDeviceSynchronize());
            auto t0 = std::chrono::steady_clock::now();
            for (int i = 0; i < iters; ++i) {
                const Q4KTile* wp = d_W + (size_t)(i % n_copies) * full_tiles;
                if (waves == 2) kernel_q4k_m1_ffn_gate_up_swiglu<2, true><<<n_ff / 32, 64>>>(wp, wp + half_tiles, d_X, d_xsum, d_Y, d_partials, n_ff, nb_k);
                else            kernel_q4k_m1_ffn_gate_up_swiglu<4, true><<<n_ff / 32, 128>>>(wp, wp + half_tiles, d_X, d_xsum, d_Y, d_partials, n_ff, nb_k);
            }
            HIP_CHECK(hipDeviceSynchronize());
            auto t1 = std::chrono::steady_clock::now();
            return (float)(std::chrono::duration<double, std::milli>(t1 - t0).count() / iters);
        };
        float tf2 = time_fused(2), tf4 = time_fused(4);
        printf("FUSED Gate+Up+SwiGLU   | %7.2f | 2w=%.1f us (%5.1f GB/s) | 4w=%.1f us (%5.1f GB/s)\n",
               w_gb * 1e3, tf2 * 1000.f, w_gb / (tf2 * 1e-3), tf4 * 1000.f, w_gb / (tf4 * 1e-3));
    }

    printf("\n--- Rotating weights, verification at M=11 and prefill at M=512 ---\n");
    for (auto& s : shapes) {
        if (s.N > 65536) continue;
        size_t w_tiles = (size_t)(s.N / 32) * (s.K / 256);
        int n_copies = std::max(1, (int)std::min<size_t>(16, max_w_bytes / (w_tiles * sizeof(Q4KTile))));
        auto time_cold = [&](auto&& fn) {
            int iters = std::max(24, n_copies * 3);
            for (int i = 0; i < n_copies; ++i) fn(d_W + (size_t)i * w_tiles);
            HIP_CHECK(hipDeviceSynchronize());
            auto t0 = std::chrono::steady_clock::now();
            for (int i = 0; i < iters; ++i) fn(d_W + (size_t)(i % n_copies) * w_tiles);
            HIP_CHECK(hipDeviceSynchronize());
            auto t1 = std::chrono::steady_clock::now();
            return (float)(std::chrono::duration<double, std::milli>(t1 - t0).count() / iters);
        };
        float t11_w4 = time_cold([&](const Q4KTile* wp) {
            kernel_q4k_wmma_regB_splitk<16, 4, __half><<<dim3((s.N + 31) / 32, 1), 128>>>(wp, d_X, d_Y, 11, s.N, s.K);
        }) * 1000.f;
        float t11_w2 = time_cold([&](const Q4KTile* wp) {
            kernel_q4k_wmma_regB_splitk<16, 2, __half><<<dim3((s.N + 31) / 32, 1), 64>>>(wp, d_X, d_Y, 11, s.N, s.K);
        }) * 1000.f;
        float t512_n = time_cold([&](const Q4KTile* wp) {
            kernel_q4k_wmma_regB_ldsA_vec<1, 4, 4, __half, false><<<dim3((s.N + 127) / 128, (512 + 63) / 64), 128>>>(wp, d_X, d_Y, 512, s.N, s.K);
        });
        float t512_m = time_cold([&](const Q4KTile* wp) {
            kernel_q4k_wmma_regB_ldsA_vec<1, 4, 4, __half, true><<<dim3((512 + 63) / 64, (s.N + 127) / 128), 128>>>(wp, d_X, d_Y, 512, s.N, s.K);
        });
        double fl512 = 2.0 * 512.0 * s.N * s.K;
        printf("%-22s | M=11: 4w=%6.1fus 2w=%6.1fus | COLD M=512: N-in=%5.1f TF  M-in=%5.1f TF\n",
               s.name, t11_w4, t11_w2, fl512 / (t512_n * 1e9), fl512 / (t512_m * 1e9));
    }

    printf("\n--- Speculative Verify (M=11, M=16, M=32) Latency & Effective TFLOPS ---\n");
    printf("%-22s | %8s | %16s | %16s | %16s\n",
           "Projection", "M=1 us", "M=11 us (ratio)", "M=16 us (TF/rat)", "M=32 us (TF)");
    for (auto& s : shapes) {
        if (s.N > 65536) continue;
        float t1  = time_kernel_ms([&]() { launch_q4k_linear<__half>(d_W, d_X, d_Y, 1,  s.N, s.K, d_xsum, d_partials); }, 10, 60) * 1000.0f;
        float t11 = time_kernel_ms([&]() { launch_q4k_linear<__half>(d_W, d_X, d_Y, 11, s.N, s.K); }, 10, 60) * 1000.0f;
        float t16 = time_kernel_ms([&]() { launch_q4k_linear<__half>(d_W, d_X, d_Y, 16, s.N, s.K); }, 10, 60) * 1000.0f;
        float t32 = time_kernel_ms([&]() { launch_q4k_linear<__half>(d_W, d_X, d_Y, 32, s.N, s.K); }, 10, 60) * 1000.0f;
        double tf16 = 2.0 * 16.0 * s.N * s.K / (t16 * 1e6);
        double tf32 = 2.0 * 32.0 * s.N * s.K / (t32 * 1e6);
        printf("%-22s | %8.1f | %7.1f (%4.2fx) | %6.1f (%4.1fT/%4.2fx) | %7.1f (%5.1fT)\n",
               s.name, t1, t11, t11 / t1, t16, tf16, t16 / t1, t32, tf32);
    }

    printf("\n--- Prefill WMMA GEMM Sweep (Effective TFLOPS = 2MNK/t) ---\n");
    int prefill_Ms[] = {64, 128, 256, 512, 1024};
    for (auto& s : shapes) {
        if (s.N > 65536) continue;
        printf("  %s [%d x %d]:\n", s.name, s.K, s.N);
        for (int M : prefill_Ms) {
            double flops = 2.0 * (double)M * (double)s.N * (double)s.K;
            float t_lds_64x64 = time_kernel_ms([&]() {
                dim3 g((s.N + 63) / 64, (M + 63) / 64);
                kernel_q4k_wmma_lds_vec<2, 2, 2, 2, __half><<<g, 128>>>(d_W, d_X, d_Y, M, s.N, s.K);
            }, 5, 25);
            float t_regB_4w_64x128 = time_kernel_ms([&]() {
                dim3 g((s.N + 127) / 128, (M + 63) / 64);
                kernel_q4k_wmma_regB_ldsA_vec<1, 4, 4, __half><<<g, 128>>>(d_W, d_X, d_Y, M, s.N, s.K);
            }, 5, 25);
            float t_regB_4w_128x64 = time_kernel_ms([&]() {
                dim3 g((s.N + 63) / 64, (M + 127) / 128);
                kernel_q4k_wmma_regB_ldsA_vec<2, 2, 4, __half><<<g, 128>>>(d_W, d_X, d_Y, M, s.N, s.K);
            }, 5, 25);
            float t_regB_8w_64x128 = time_kernel_ms([&]() {
                dim3 g((s.N + 127) / 128, (M + 63) / 64);
                kernel_q4k_wmma_regB_ldsA_vec<2, 4, 2, __half><<<g, 256>>>(d_W, d_X, d_Y, M, s.N, s.K);
            }, 5, 25);
            float t_regB_4w_64x64 = time_kernel_ms([&]() {
                dim3 g((s.N + 63) / 64, (M + 63) / 64);
                kernel_q4k_wmma_regB_ldsA_vec<2, 2, 2, __half><<<g, 128>>>(d_W, d_X, d_Y, M, s.N, s.K);
            }, 5, 25);
            printf("    M=%4d: LDS-64x64=%5.1f | RegB4w-64x128=%5.1f | RegB4w-128x64=%5.1f | RegB8w-64x128=%5.1f | RegB4w-64x64=%5.1f TF\n",
                   M,
                   flops / (t_lds_64x64 * 1e9), flops / (t_regB_4w_64x128 * 1e9),
                   flops / (t_regB_4w_128x64 * 1e9),
                   flops / (t_regB_8w_64x128 * 1e9), flops / (t_regB_4w_64x64 * 1e9));
        }
    }

    HIP_CHECK(hipFree(d_W));
    HIP_CHECK(hipFree(d_X));
    HIP_CHECK(hipFree(d_Y));
    HIP_CHECK(hipFree(d_xsum));
    HIP_CHECK(hipFree(d_partials));
}

// Exercise the actual Q/K normalization, signed transform and quantized
// writer together. The CPU uses the dense 32x32 Hadamard matrix and an
// independent code unpacker.
template<class Cache>
static void verify_cache_writer(const char* name, double bound) {
    constexpr int count=33, base=7, stride=48, pitch=4*128;
    std::mt19937 rng(4971);
    std::normal_distribution<float> normal;
    std::vector<__half> src(count*pitch), dst(count*128);
    std::vector<float> norms(256);
    for(auto& x:src) x=__float2half(normal(rng));
    for(auto& x:norms) x=0.75f+0.25f*normal(rng);
    std::fill_n(src.begin(),pitch,__float2half(0));
    for(int row=1;row<count;++row)
        src[row*pitch+128+(row%128)]=__float2half(row%2?12.f:-12.f);
    StepMeta sm{},*device_meta;
    sm.start_pos=base;
    __half *x,*q;
    float* w;
    Cache *k,*v;
    std::vector<Cache> kh(stride),vh(stride);
    HIP_CHECK(hipMalloc(&x,src.size()*2));
    HIP_CHECK(hipMalloc(&q,dst.size()*2));
    HIP_CHECK(hipMalloc(&w,norms.size()*4));
    HIP_CHECK(hipMalloc(&k,stride*sizeof(Cache)));
    HIP_CHECK(hipMalloc(&v,stride*sizeof(Cache)));
    HIP_CHECK(hipMalloc(&device_meta,sizeof(sm)));
    HIP_CHECK(hipMemcpy(x,src.data(),src.size()*2,hipMemcpyHostToDevice));
    HIP_CHECK(hipMemcpy(w,norms.data(),norms.size()*4,hipMemcpyHostToDevice));
    HIP_CHECK(hipMemcpy(device_meta,&sm,sizeof(sm),hipMemcpyHostToDevice));
    HIP_CHECK(hipMemset(k,0xa5,stride*sizeof(Cache)));
    HIP_CHECK(hipMemset(v,0xa5,stride*sizeof(Cache)));
    kernel_qk_norm_kv_write_quantized<<<dim3(2,count),32>>>(
        x,w,w+128,q,k,v,device_meta,count,pitch,1,1,stride,1e-5f);
    HIP_CHECK(hipMemcpy(dst.data(),q,dst.size()*2,hipMemcpyDeviceToHost));
    HIP_CHECK(hipMemcpy(kh.data(),k,stride*sizeof(Cache),hipMemcpyDeviceToHost));
    HIP_CHECK(hipMemcpy(vh.data(),v,stride*sizeof(Cache),hipMemcpyDeviceToHost));
    for(void* p:std::vector<void*>{x,q,w,k,v,device_meta}) HIP_CHECK(hipFree(p));

    int errors=0;
    for(int i=0;i<stride;++i) if(i<base || i>=base+count) {
        Cache canary;
        std::memset(&canary,0xa5,sizeof(canary));
        errors+=std::memcmp(&canary,&kh[i],sizeof(canary))!=0;
        errors+=std::memcmp(&canary,&vh[i],sizeof(canary))!=0;
    }
    auto unpack=[](const Cache& row,int col) {
        const int g=col/32;
        if constexpr (std::is_same_v<Cache,KvQ8Slot>)
            return __half2float(row.scale[col/16])*row.q[col];
        else if constexpr (std::is_same_v<Cache,KvQ6Slot>) {
            const int lo=(row.lo[g/2][col%32]>>(4*(g%2)))&15;
            const int code=lo+16*((row.hi[col%32]>>(2*g))&3)-31;
            return __half2float(row.scale[g])*code;
        } else return unpack_q4_cache(row,col);
    };
    double sq[3]{},energy[3]{};
    constexpr unsigned signs[]={0x8579acf5u,0xa814b621u,0x7d493107u,0x9c5dca21u};
    for(int row=0;row<count;++row) {
        const auto* raw=src.data()+row*pitch;
        for(int part=0;part<3;++part) {
            const auto* src_part=raw+part*128;
            double mag=0;
            for(int i=0;i<128;++i) mag+=std::pow(double(__half2float(src_part[i])),2);
            for(int i=0;i<128;++i) {
                double want=__half2float(src_part[i]);
                if(part<2) {
                    double mix=0;
                    for(int j=0;j<32;++j) {
                        const int col=i/32*32+j;
                        const bool flip=((signs[i/32]>>j)&1) ^ (__builtin_popcount(i&j)&1);
                        mix+=(flip?-1.:1.)*__half2float(src_part[col])*norms[part*128+col];
                    }
                    want=mix/std::sqrt(32.*(mag/128.+1e-5));
                }
                const double got=part==0 ? __half2float(dst[row*128+i])
                                : unpack(part==1?kh[base+row]:vh[base+row],i);
                sq[part]+=(want-got)*(want-got);
                energy[part]+=want*want;
            }
        }
    }
    for(int i=0;i<3;++i) sq[i]=std::sqrt(sq[i]/energy[i]);
    printf("  [%s writer / dense transform] rel_RMS Q=%.6f K=%.6f V=%.6f guards=%d %s\n",
           name,sq[0],sq[1],sq[2],errors,verdict(!errors && sq[0]<.0004 && sq[1]<bound && sq[2]<bound));
}

// Compact a non-contiguous accepted path, including a wrap through slot
// zero. Compare every byte, including uncommitted and untouched rows.
static void verify_tree_commit() {
    constexpr int layers=5, heads=2, ring=2560, stride=ring+32, start=ring-2;
    constexpr int count=7, width=5*6656;
    TreePath path{{0,2,4,6,9,14,15}};
    const int bytes[layers]={256,144,104,72,256};
    std::mt19937 rng(273);
    std::vector<CacheRows> host;
    size_t size=0;
    for(int b:bytes) size+=2*heads*stride*b;
    std::vector<uint8_t> original(size),result(size);
    for(auto& x:original) x=uint8_t(rng());
    auto expected=original;
    uint8_t* gpu;
    CacheRows* table;
    HIP_CHECK(hipMalloc(&gpu,size));
    HIP_CHECK(hipMalloc(&table,layers*sizeof(CacheRows)));
    HIP_CHECK(hipMemcpy(gpu,original.data(),size,hipMemcpyHostToDevice));
    size_t off=0;
    for(int layer=0;layer<layers;++layer) {
        int b=bytes[layer], r=layer==0?ring:0;
        host.push_back({gpu+off,gpu+off+heads*stride*b,b,stride,r});
        for(int h=0;h<2*heads;++h) {
            for(int i=0;i<count;++i) {
                int from=(r?r:start)+path.slot[i], to=r?(start+i)%r:start+i;
                std::memcpy(expected.data()+off+to*b,original.data()+off+from*b,b);
            }
            off+=stride*b;
        }
    }
    HIP_CHECK(hipMemcpy(table,host.data(),layers*sizeof(CacheRows),hipMemcpyHostToDevice));
    kernel_commit_tree<<<dim3(layers,heads),64>>>(table,start,path,count);
    HIP_CHECK(hipMemcpy(result.data(),gpu,size,hipMemcpyDeviceToHost));
    HIP_CHECK(hipFree(table));
    HIP_CHECK(hipFree(gpu));
    printf("  [Tree path, 4 cache formats and SWA wrap] %s\n",verdict(expected==result));
    std::vector<uint16_t> features(16*width);
    for(auto& x:features) x=uint16_t(rng());
    auto wanted=features;
    for(int i=0;i<count;++i)
        std::copy_n(features.data()+path.slot[i]*width,width,wanted.data()+i*width);
    __half* taps;
    HIP_CHECK(hipMalloc(&taps,features.size()*2));
    HIP_CHECK(hipMemcpy(taps,features.data(),features.size()*2,hipMemcpyHostToDevice));
    kernel_compact_tree_features<<<(width+255)/256,256>>>(taps,width,path,count);
    HIP_CHECK(hipMemcpy(features.data(),taps,features.size()*2,hipMemcpyDeviceToHost));
    HIP_CHECK(hipFree(taps));
    printf("  [Tree path, 5 DFlash feature taps] %s\n",verdict(wanted==features));
}

static void verify_draft_projection() {
    // Compare against the unrolled reference and a double dot product
    // across both selector and convolution shapes. Check the guard row.
    constexpr int K=6656, MaxN=1664, MaxM=32;
    std::mt19937 rng(789);
    std::uniform_real_distribution<float> d(-1.f,1.f);
    std::vector<__half> x(MaxM*K);
    std::vector<uint16_t> w(MaxN*K);
    for(auto& v:x) v=__float2half(d(rng));
    for(auto& v:w) { float f=d(rng); uint32_t u; memcpy(&u,&f,4); v=uint16_t(u>>16); }
    uint16_t* dw; __half* dx; float* dy;
    HIP_CHECK(hipMalloc(&dw,w.size()*sizeof(uint16_t)));
    HIP_CHECK(hipMalloc(&dx,x.size()*sizeof(__half)));
    HIP_CHECK(hipMalloc(&dy,(MaxM+1)*MaxN*sizeof(float)));
    HIP_CHECK(hipMemcpy(dw,w.data(),w.size()*sizeof(uint16_t),hipMemcpyHostToDevice));
    HIP_CHECK(hipMemcpy(dx,x.data(),x.size()*sizeof(__half),hipMemcpyHostToDevice));
    for(int n:{256,1664}) for(int m:{1,14,15,16,32}) {
        std::vector<float> ref((m+1)*n),out(ref.size());
        const size_t bytes=out.size()*sizeof(float);
        HIP_CHECK(hipMemset(dy,0,bytes));
        for(int r=0;r<m;r+=16)
            kernel_bf16_linear<<<n,128>>>(dw,dx+r*K,dy+r*n,std::min(16,m-r),n,K);
        HIP_CHECK(hipMemcpy(ref.data(),dy,bytes,hipMemcpyDeviceToHost));
        HIP_CHECK(hipMemset(dy,0,bytes));
        launch_draft_projection(dw,dx,dy,m,n,K,nullptr);
        HIP_CHECK(hipMemcpy(out.data(),dy,bytes,hipMemcpyDeviceToHost));
        float worst=0;
        for(int r=0;r<m;r++) for(int c:{0,1,n/2,n-1}) {
            double sum=0;
            for(int k=0;k<K;k++) {
                uint32_t bits=uint32_t(w[c*K+k])<<16;
                float value;
                memcpy(&value,&bits,4);
                sum+=double(value)*__half2float(x[r*K+k]);
            }
            worst=checked_max(worst,float(std::abs(sum-out[r*n+c])));
        }
        printf("  [BF16 projection %d x %d] max_abs_err=%.3g %s\n",m,n,worst,
                verdict(!memcmp(out.data(),ref.data(),bytes) && worst<1e-4f));
    }
    HIP_CHECK(hipFree(dy)); HIP_CHECK(hipFree(dx)); HIP_CHECK(hipFree(dw));
}

static void verify_muse_and_dflash_kernels() {
    verify_draft_projection();
    verify_cache_writer<KvQ4Slot>("Q4",.12);
    verify_cache_writer<KvQ6Slot>("Q6",.03);
    verify_cache_writer<KvQ8Slot>("Q8",.007);
    verify_tree_commit();
    printf("\n=== 3. Muse-Glimmer 1.5 & DFlash-2 Kernel Correctness Tests ===\n");
    std::mt19937 rng(12345);
    std::uniform_real_distribution<float> dist(-1.5f, 1.5f);

    // 3a. Fused _ADD_AND_NORM + x_sum
    {
        const int M = 4, K = 6656;
        std::vector<float> h_bef(M * K), h_wpost(K), h_wnext(K);
        std::vector<__half> h_fnd(M * K);
        for (auto& v : h_bef) v = dist(rng);
        for (auto& v : h_fnd) v = __float2half(dist(rng));
        for (auto& v : h_wpost) v = 0.5f + 0.5f * fabsf(dist(rng));
        for (auto& v : h_wnext) v = 0.5f + 0.5f * fabsf(dist(rng));

        std::vector<float> ref_h(M * K), ref_next(M * K), ref_xs(M * (K / 32));
        for (int m = 0; m < M; ++m) {
            double s1 = 0.0;
            for (int k = 0; k < K; ++k) { double f = __half2float(h_fnd[m * K + k]); s1 += f * f; }
            float ir1 = 1.0f / sqrtf(float(s1 / K) + 1e-8f);
            double s2 = 0.0;
            for (int k = 0; k < K; ++k) {
                float h = h_bef[m * K + k] + (__half2float(h_fnd[m * K + k]) * ir1) * h_wpost[k];
                ref_h[m * K + k] = h;
                s2 += (double)h * h;
            }
            float ir2 = 1.0f / sqrtf(float(s2 / K) + 1e-5f);
            for (int g = 0; g < K / 32; ++g) {
                float gs = 0.0f;
                for (int i = 0; i < 32; ++i) {
                    int k = g * 32 + i;
                    __half nh = __float2half(ref_h[m * K + k] * ir2 * h_wnext[k]);
                    ref_next[m * K + k] = __half2float(nh);
                    gs += __half2float(nh);
                }
                ref_xs[m * (K / 32) + g] = gs;
            }
        }
        float *d_bef, *d_wp, *d_wn, *d_hout, *d_xs;
        __half *d_fnd, *d_nout;
        HIP_CHECK(hipMalloc(&d_bef, M * K * 4)); HIP_CHECK(hipMalloc(&d_fnd, M * K * 2));
        HIP_CHECK(hipMalloc(&d_wp, K * 4));      HIP_CHECK(hipMalloc(&d_wn, K * 4));
        HIP_CHECK(hipMalloc(&d_hout, M * K * 4));HIP_CHECK(hipMalloc(&d_nout, M * K * 2));
        HIP_CHECK(hipMalloc(&d_xs, M * (K / 32) * 4));
        HIP_CHECK(hipMemcpy(d_bef, h_bef.data(), M * K * 4, hipMemcpyHostToDevice));
        HIP_CHECK(hipMemcpy(d_fnd, h_fnd.data(), M * K * 2, hipMemcpyHostToDevice));
        HIP_CHECK(hipMemcpy(d_wp, h_wpost.data(), K * 4, hipMemcpyHostToDevice));
        HIP_CHECK(hipMemcpy(d_wn, h_wnext.data(), K * 4, hipMemcpyHostToDevice));
        kernel_add_and_norm<__half><<<M, 256>>>(d_bef, d_fnd, d_wp, d_wn, d_hout, d_nout, d_xs, K, 1e-8f, 1e-5f);
        HIP_CHECK(hipDeviceSynchronize());
        std::vector<float> g_h(M * K), g_xs(M * (K / 32));
        std::vector<__half> g_n(M * K);
        HIP_CHECK(hipMemcpy(g_h.data(), d_hout, M * K * 4, hipMemcpyDeviceToHost));
        HIP_CHECK(hipMemcpy(g_n.data(), d_nout, M * K * 2, hipMemcpyDeviceToHost));
        HIP_CHECK(hipMemcpy(g_xs.data(), d_xs, M * (K / 32) * 4, hipMemcpyDeviceToHost));
        float eh = 0, en = 0, ex = 0;
        for (int i = 0; i < M * K; ++i) {
            eh = checked_max(eh, fabsf(g_h[i] - ref_h[i]));
            en = checked_max(en, fabsf(__half2float(g_n[i]) - ref_next[i]));
        }
        for (size_t i = 0; i < g_xs.size(); ++i) ex = checked_max(ex, fabsf(g_xs[i] - ref_xs[i]));
        printf("  [_ADD_AND_NORM + x_sum]   err_h=%.2e err_next=%.2e err_xsum=%.2e %s\n",
               eh, en, ex, verdict(eh < 1e-4f && en < 2e-3f && ex < 1e-3f));
        HIP_CHECK(hipFree(d_bef)); HIP_CHECK(hipFree(d_fnd)); HIP_CHECK(hipFree(d_wp));
        HIP_CHECK(hipFree(d_wn));  HIP_CHECK(hipFree(d_hout));HIP_CHECK(hipFree(d_nout)); HIP_CHECK(hipFree(d_xs));
    }

    // Check the same causal, tree and non-causal WMMA paths as the engine.
    auto test_attention = [&](const char* label, int M, int n_q, int n_kv, int committed, int ring_cap,
                              int window, bool causal, bool use_tail, bool tree = false, int bits = 16, bool batch=false,
                              bool packed=false, bool verify=false) {
        StepMeta sm{committed, committed, committed+M, 0, 0};
        if (tree) {
            sm.tree.visible[0] = 1;
            for (int i=1; i<M; ++i) {
                int parent = (i-1)/2;
                sm.tree.visible[i] = sm.tree.visible[parent] | (1u << i);
                sm.tree.depth[i] = sm.tree.depth[parent]+1;
            }
        }
        int cache_stride = ring_cap > 0 ? (ring_cap + std::max(64,M)) : (committed + M + 32);
        BatchStep bs{};
        bs.prefix=committed;
        if (batch) {
            bs.rows=M;
            if (!causal) {
                constexpr int cuts[]={0,2,5,9,16}, seen[]={0,1,2046,2733};
                bs.blocks=4;
                for(int i=0;i<bs.blocks;++i) {
                    bs.block[i]={uint16_t(cuts[i]),uint16_t(cuts[i+1])};
                    for(int r=cuts[i];r<cuts[i+1];++r) {
                        bs.lane[r].local=ring_cap+32+bs.ring*i;
                        bs.lane[r].seen=seen[i]+r-cuts[i];
                    }
                }
                cache_stride=ring_cap+32+bs.ring*bs.blocks;
            } else if (packed) {
                // Multiple consecutive inputs of each private job can
                // occupy one tile. Groups deliberately cross wave and
                // workgroup boundaries and the private sliding ring.
                bs.ring=2560;
                int slot=0, used=0;
                for (int m=0; m<M; ++m) {
                    auto& lane=bs.lane[m];
                    lane.seen=(slot%3==0 ? 2537 : slot%3==1 ? 0 : 2031)+used;
                    lane.full=committed+slot*2688;
                    lane.local=ring_cap+32+slot*bs.ring;
                    if (++used==63+slot%5 || m==M-1) { ++slot; used=0; }
                }
                cache_stride=ring_cap ? ring_cap+32+bs.ring*slot : committed+2688*slot;
                bs.group();
                if (!bs.blocks) throw std::runtime_error("missing batch blocks");
            } else {
                cache_stride=ring_cap ? ring_cap+32+2048*M : committed+2080*M;
                for (int m=0; m<M; ++m) {
                    bs.lane[m].seen=m==0 ? 0 : m==M-1 ? 2079 : (m*37)%538;
                    bs.lane[m].full=committed+m*2080;
                    bs.lane[m].local=ring_cap+32+m*2048;
                }
            }
        }
        int total_keys = committed + M;
        int q_start_pos = committed;
        float scale = 1.0f / sqrtf(128.0f);

        std::vector<__half> h_Q(M * n_q * 128);
        std::vector<__half> h_K(n_kv * cache_stride * 128, __float2half(0.0f));
        std::vector<__half> h_V(n_kv * cache_stride * 128, __float2half(0.0f));
        for (auto& v : h_Q) v = __float2half(dist(rng) * 0.5f);
        for (int h = 0; h < n_kv; ++h) {
            for (int pos = 0; pos < (batch ? cache_stride : total_keys); ++pos) {
                int slot = batch ? pos : (use_tail && pos >= committed) ? (ring_cap + (pos - committed))
                                                          : (ring_cap > 0 ? (pos % ring_cap) : pos);
                for (int d = 0; d < 128; ++d) {
                    h_K[((size_t)h * cache_stride + slot) * 128 + d] = __float2half(dist(rng) * 0.5f);
                    h_V[((size_t)h * cache_stride + slot) * 128 + d] = __float2half(dist(rng) * 0.5f);
                }
            }
        }

        // For a quantized cache, compute the oracle using the actual
        // quantized payload and its stored FP16 group scales.
        std::vector<KvQ8Slot> k8,v8;
        std::vector<KvQ6Slot> k6,v6;
        std::vector<KvQ4Slot> k4,v4;
        auto pack = [&](auto& k, auto& v, double limit) {
            double a=pack_fixture(h_K,k), b=pack_fixture(h_V,v);
            printf("  [Q%d cache encode] relative RMS K=%.5f V=%.5f %s\n",
                   bits,a,b,verdict(a<limit && b<limit));
        };
        if (bits==4) pack(k4,v4,0.13);
        if (bits==6) pack(k6,v6,0.03);
        if (bits==8) pack(k8,v8,0.008);

        // A double precision oracle spanning both halves of the head array.
        int check_heads = 2;
        auto sample_head = [&](int i) { return i ? n_q-1 : 0; };
        std::vector<float> ref_O(M * check_heads * 128, 0.0f);
        int gqa = n_q / n_kv;
        // Convert each operand once. Rows are independent, so the reference
        // can keep its double-precision summation order on several cores.
        auto promote=[](const std::vector<__half>& values) {
            std::vector<float> result(values.size());
            std::transform(values.begin(),values.end(),result.begin(),
                [](__half x){return __half2float(x);});
            return result;
        };
        const auto oq=promote(h_Q), okv=promote(h_K), ov=promote(h_V);
        auto check_row=[&](int m) {
            int q_pos = q_start_pos + (batch ? bs.lane[m].seen : tree ? sm.tree.depth[m] : m);
            int anchor=committed,offset=0,end=total_keys;
            if(batch && !causal) {
                int g=0;
                while(bs.block[g].end<=m) ++g;
                offset=bs.block[g].begin;
                anchor+=bs.lane[offset].seen;
                end=anchor+bs.block[g].end-offset;
            }
            auto address = [&](int kp) {
                if (batch && !causal && kp>=anchor) return ring_cap+offset+(kp-anchor);
                if (batch && kp>=committed)
                    return ring_cap ? bs.lane[m].local+(kp-committed)%bs.ring
                                    : bs.lane[m].full+kp-committed;
                if (use_tail && kp>=committed) return ring_cap+kp-committed;
                return ring_cap ? kp%ring_cap : kp;
            };
            int lo, hi;
            if (causal) {
                lo = window > 0 ? std::max(0, q_pos - (window - 1)) : 0;
                hi = tree ? total_keys : q_pos + 1;
            } else {
                lo = window > 0 ? std::max(0, anchor - (window - 1)) : 0;
                hi = end;
            }
            for (int qh = 0; qh < check_heads; ++qh) {
                int kvh = sample_head(qh) / gqa;
                std::vector<double> scores(hi - lo);
                double mx = -1e30;
                for (int kp = lo; kp < hi; ++kp) {
                    int slot = address(kp);
                    if (tree && kp >= committed && !(sm.tree.visible[m] & (1u << (kp-committed)))) {
                        scores[kp-lo] = -INFINITY;
                        continue;
                    }
                    double dot = 0.0;
                    for (int d = 0; d < 128; ++d) {
                        dot += (double)oq[((size_t)m * n_q + sample_head(qh)) * 128 + d]
                             * (double)okv[((size_t)kvh * cache_stride + slot) * 128 + d];
                    }
                    dot *= scale;
                    scores[kp - lo] = dot;
                    if (dot > mx) mx = dot;
                }
                double lsum = 0.0;
                std::vector<double> acc(128, 0.0);
                for (int kp = lo; kp < hi; ++kp) {
                    int slot = address(kp);
                    double w = exp(scores[kp - lo] - mx);
                    lsum += w;
                    for (int d = 0; d < 128; ++d)
                        acc[d] += w * (double)ov[((size_t)kvh * cache_stride + slot) * 128 + d];
                }
                for (int d = 0; d < 128; ++d)
                    ref_O[((size_t)m * check_heads + qh) * 128 + d] = float(acc[d] / lsum);
            }
        };
        std::atomic<int> next_row{0};
        auto work=[&] {
            for (;;) {
                const int m=next_row.fetch_add(1,std::memory_order_relaxed);
                if (m>=M) break;
                check_row(m);
            }
        };
        {
            const int workers=std::min({int(std::thread::hardware_concurrency()),8,M/8});
            std::vector<std::jthread> pool;
            for(int t=1;t<workers;++t) pool.emplace_back(work);
            work();
        }

        __half *d_Q, *d_K, *d_V, *d_O;
        float *d_pm, *d_pl, *d_pO;
        int splits = !causal ? 12 : batch ? max_partial_rows/M : attention_splits(M,committed,window!=0,verify);
        BatchStep* d_batch=nullptr;
        if (batch) {
            HIP_CHECK(hipMalloc(&d_batch,sizeof(bs)));
            HIP_CHECK(hipMemcpy(d_batch,&bs,sizeof(bs),hipMemcpyHostToDevice));
        }
        StepMeta* meta;
        HIP_CHECK(hipMalloc(&meta,sizeof(sm)));
        HIP_CHECK(hipMemcpy(meta,&sm,sizeof(sm),hipMemcpyHostToDevice));
        HIP_CHECK(hipMalloc(&d_Q, h_Q.size() * 2));
        HIP_CHECK(hipMalloc(&d_K, h_K.size() * 2));
        HIP_CHECK(hipMalloc(&d_V, h_V.size() * 2));
        HIP_CHECK(hipMalloc(&d_O, h_Q.size() * 2));
        HIP_CHECK(hipMalloc(&d_pm, (size_t)splits * M * n_q * 4));
        HIP_CHECK(hipMalloc(&d_pl, (size_t)splits * M * n_q * 4));
        HIP_CHECK(hipMalloc(&d_pO, (size_t)splits * M * n_q * 128 * 4));
        HIP_CHECK(hipMemcpy(d_Q, h_Q.data(), h_Q.size() * 2, hipMemcpyHostToDevice));
        HIP_CHECK(hipMemcpy(d_K, h_K.data(), h_K.size() * 2, hipMemcpyHostToDevice));
        HIP_CHECK(hipMemcpy(d_V, h_V.data(), h_V.size() * 2, hipMemcpyHostToDevice));

        auto launch = [&](const auto* k, const auto* v) {
            if (batch && !causal) {
                kernel_wmma_attention<4,16,true,false,true,__half,true,true><<<dim3(8,n_q/4,splits),128>>>(
                    d_Q,d_K,d_V,nullptr,d_pm,d_pl,d_pO,nullptr,M,n_q,n_kv,cache_stride,ring_cap,
                    0,window,true,scale,nullptr,d_batch);
                kernel_flash_attn_merge<<<dim3(n_q,M),128>>>(d_pm,d_pl,d_pO,d_O,M,n_q,splits);
            } else if (batch) {
                batch_attention(d_Q,k,v,d_O,d_pm,d_pl,d_pO,d_batch,M,cache_stride,ring_cap,window,
                                committed,scale,nullptr,nullptr,nullptr,0,bs.blocks,bs.longest);
            } else if (causal) {
                target_attention(d_Q,k,v,d_O,d_pm,d_pl,d_pO,meta,M,cache_stride,ring_cap,
                                 committed,window,use_tail,scale,nullptr,nullptr,nullptr,nullptr,0,0,verify);
                if (M>=128 && verify && !tree && (window || committed<prepared_verify_limit)) {
                    const size_t count=h_Q.size()*sizeof(__half);
                    const size_t size=size_t(verify_band_tiles(M,cache_stride,window))*
                                      (window ? 3 : 1)*band_tile_bytes;
                    std::vector<__half> original(h_Q.size()),direct(h_Q.size());
                    HIP_CHECK(hipMemcpy(original.data(),d_O,count,hipMemcpyDeviceToHost));
                    uint8_t* buf=nullptr;
                    HIP_CHECK(hipMalloc(&buf,size+256));
                    HIP_CHECK(hipMemset(buf,0xff,size));
                    HIP_CHECK(hipMemset(buf+size,0x87,256));
                    HIP_CHECK(hipMemset(d_O,0xfe,count));
                    HIP_CHECK(hipMemset(d_pO,0xff,size_t(splits)*M*n_q*128*sizeof(float)));
                    bool ok=!prepared_verify(d_Q,k,v,d_pm,d_pl,d_pO,meta,M,committed,cache_stride,
                                          ring_cap,window,use_tail,splits,scale,buf,size-1,nullptr);
                    // Pass a stale host position as in a replayed graph.
                    bool used=prepared_verify(d_Q,k,v,d_pm,d_pl,d_pO,meta,M,0,cache_stride,
                                          ring_cap,window,use_tail,splits,scale,buf,size,nullptr);
                    kernel_flash_attn_merge<<<dim3(n_q,M),128>>>(d_pm,d_pl,d_pO,d_O,M,n_q,splits);
                    HIP_CHECK(hipMemcpy(direct.data(),d_O,count,hipMemcpyDeviceToHost));
                    ok=ok && used && !std::memcmp(original.data(),direct.data(),count);
                    uint8_t pad[256];
                    HIP_CHECK(hipMemcpy(pad,buf+size,sizeof(pad),hipMemcpyDeviceToHost));
                    for (auto byte:pad) ok=ok && byte==0x87;
                    HIP_CHECK(hipFree(buf));
                    printf("  [Verify KV %2d-bit] output bits, boundary and guards %s\n",bits,verdict(ok));
                }
                if (M>=128 && splits==1 && !use_tail && !tree) {
                    const size_t count=h_Q.size()*sizeof(__half);
                    const int origin=window ? std::max(0,committed-window+1) : 0;
                    const size_t size=size_t((committed+M-origin+15)/16)*band_tile_bytes;
                    std::vector<__half> original(h_Q.size()),direct(h_Q.size());
                    HIP_CHECK(hipMemcpy(original.data(),d_O,count,hipMemcpyDeviceToHost));
                    uint8_t* buf=nullptr;
                    HIP_CHECK(hipMalloc(&buf,size+256));
                    HIP_CHECK(hipMemset(buf+size,0x87,256));
                    HIP_CHECK(hipMemset(d_O,0xfe,count));
                    bool ok=!prepared_prompt(d_Q,k,v,d_O,M,committed,cache_stride,ring_cap,
                                             window,scale,nullptr,buf,size-1,nullptr);
                    const bool used=prepared_prompt(d_Q,k,v,d_O,M,committed,cache_stride,ring_cap,
                                                    window,scale,nullptr,buf,size,nullptr);
                    const bool crosses=window && committed<window-1 && committed+M>window;
                    ok=ok && (used!=crosses);
                    if (used) {
                        HIP_CHECK(hipMemcpy(direct.data(),d_O,count,hipMemcpyDeviceToHost));
                        ok=ok && !std::memcmp(original.data(),direct.data(),count);
                    } else {
                        HIP_CHECK(hipMemcpy(d_O,original.data(),count,hipMemcpyHostToDevice));
                    }
                    uint8_t pad[256];
                    HIP_CHECK(hipMemcpy(pad,buf+size,sizeof(pad),hipMemcpyDeviceToHost));
                    for (auto byte:pad) ok=ok && byte==0x87;
                    HIP_CHECK(hipFree(buf));
                    printf("  [Direct KV %2d-bit] output bits, boundary and guards %s\n",bits,verdict(ok));
                }
                if (M>=128 && committed>=8192 && !window && !use_tail && !tree && !verify) {
                    // Compare every head and lane against the existing
                    // path, including the final non-aligned row. Exercise
                    // all four band sizes and check the allocation guard.
                    std::vector<__half> original(h_Q.size()),packed(h_Q.size());
                    const size_t count=h_Q.size()*sizeof(__half);
                    HIP_CHECK(hipMemcpy(original.data(),d_O,count,hipMemcpyDeviceToHost));
                    bool ok=true;
                    for (int pass:{1,2,3,6}) {
                        int tiles=(committed+M+15)/16-((committed+15)/16)*(6-pass)/6;
                        size_t size=(size_t)tiles*band_tile_bytes;
                        uint8_t* buf=nullptr;
                        HIP_CHECK(hipMalloc(&buf,size+256));
                        HIP_CHECK(hipMemset(buf+size,0x5e,256));
                        HIP_CHECK(hipMemset(d_O,0xff,count));
                        HIP_CHECK(hipMemset(d_pO,0xff,(size_t)splits*M*n_q*128*sizeof(float)));
                        const bool used=prepared_attention(d_Q,k,v,d_pm,d_pl,d_pO,M,committed,cache_stride,
                                                           scale,buf,size,nullptr);
                        if (!used) ok=false;
                        kernel_flash_attn_merge<<<dim3(n_q,M),128>>>(d_pm,d_pl,d_pO,d_O,M,n_q,splits);
                        HIP_CHECK(hipMemcpy(packed.data(),d_O,count,hipMemcpyDeviceToHost));
                        if (std::memcmp(original.data(),packed.data(),count)) {
                            int n=0, flipped=0, first=-1;
                            double worst=0;
                            for (int j=0; j<(int)original.size(); ++j) {
                                if (!memcmp(&original[j],&packed[j],2)) continue;
                                ++n;
                                const double a=__half2float(original[j]), b=__half2float(packed[j]);
                                if (first<0) first=j;
                                flipped+=(a==0 && b==0);
                                worst=std::max(worst,fabs(a-b));
                            }
                            printf("  bit differences pass %d: %d (signed zeros %d), max=%g, first row=%d head=%d channel=%d, %g vs %g\n",
                                pass,n,flipped,worst,first/4096,(first/128)%32,first%128,
                                (double)__half2float(original[first]),(double)__half2float(packed[first]));
                            ok=false;
                        }
                        uint8_t tail[256];
                        HIP_CHECK(hipMemcpy(tail,buf+size,256,hipMemcpyDeviceToHost));
                        for (auto byte:tail) if (byte!=0x5e) { printf("  Guard changed\n");ok=false; break; }
                        HIP_CHECK(hipFree(buf));
                    }
                    printf("  [Banded KV %2d-bit] all heads, guards and four band widths %s\n",bits,verdict(ok));
                }
            } else {
                kernel_wmma_attention<4,16,true,false><<<dim3(1,n_q/4,splits),128>>>(
                    d_Q,k,v,nullptr,d_pm,d_pl,d_pO,meta,M,n_q,n_kv,cache_stride,ring_cap,
                    committed,window,use_tail,scale,nullptr);
                kernel_flash_attn_merge<<<dim3(n_q,M),128>>>(d_pm,d_pl,d_pO,d_O,M,n_q,splits);
            }
        };
        auto packed_launch = [&]<typename Cache>(const std::vector<Cache>& k,const std::vector<Cache>& v) {
            HIP_CHECK(hipMemcpy(d_K,k.data(),k.size()*sizeof(Cache),hipMemcpyHostToDevice));
            HIP_CHECK(hipMemcpy(d_V,v.data(),v.size()*sizeof(Cache),hipMemcpyHostToDevice));
            launch(reinterpret_cast<Cache*>(d_K),reinterpret_cast<Cache*>(d_V));
        };
        if (bits==4) packed_launch(k4,v4);
        else if (bits==6) packed_launch(k6,v6);
        else if (bits==8) packed_launch(k8,v8);
        else launch(d_K,d_V);
        if (batch) HIP_CHECK(hipFree(d_batch));
        HIP_CHECK(hipFree(meta));
        HIP_CHECK(hipDeviceSynchronize());
        std::vector<__half> g_O(h_Q.size());
        HIP_CHECK(hipMemcpy(g_O.data(), d_O, h_Q.size() * 2, hipMemcpyDeviceToHost));

        float max_err = 0.0f;
        for (int m = 0; m < M; ++m)
            for (int qh = 0; qh < check_heads; ++qh)
                for (int d = 0; d < 128; ++d) {
                    float gv = __half2float(g_O[((size_t)m * n_q + sample_head(qh)) * 128 + d]);
                    float rv = ref_O[((size_t)m * check_heads + qh) * 128 + d];
                    max_err = checked_max(max_err, fabsf(gv - rv));
                }
        printf("  [%-28s] max_abs_err = %.3e %s\n", label, max_err, verdict(max_err < 3e-3f));

        HIP_CHECK(hipFree(d_Q)); HIP_CHECK(hipFree(d_K)); HIP_CHECK(hipFree(d_V)); HIP_CHECK(hipFree(d_O));
        HIP_CHECK(hipFree(d_pm)); HIP_CHECK(hipFree(d_pl)); HIP_CHECK(hipFree(d_pO));
    };

    test_attention("Batch packed split",135,32,2,8273,0,0,true,false,false,4,true,true);
    test_attention("Batch packed SWA",512,32,2,3021,2560,2048,true,false,false,16,true,true);
    test_attention("Batch partial private",251,32,2,37,2560,2048,true,false,false,16,true,true);
    for (int bits:{16,8,6,4}) {
        std::string label="Batch packed full "+std::to_string(bits);
        test_attention(label.c_str(),512,32,2,1185,0,0,true,false,false,bits,true,true);
    }
    test_attention("Batch long partial",13,32,2,32799,0,0,true,false,false,8,true);
    test_attention("Batch 64 SWA",64,32,2,2047,2560,2048,true,false,false,16,true);
    test_attention("Batch empty prefix",7,32,2,0,0,0,true,false,false,16,true);
    test_attention("Batch SWA wrap",32,32,2,6915,2560,2048,true,false,false,16,true);
    test_attention("Batch single SWA",1,32,2,1,2560,2048,true,false,false,16,true);
    for (int bits : {16,8,6,4}) {
        std::string label="Batch full, bits="+std::to_string(bits);
        test_attention(label.c_str(),16,32,2,1041,0,0,true,false,false,bits,true);
    }
    test_attention("Empty-prefix split", 2, 32, 2, 0, 2560, 2048, true, true);
    test_attention("Partial SWA wrap", 5, 32, 2, 2564, 2560, 2048, true, true);
    test_attention("SWA+tail verify", 11, 32, 2, 2080, 2560, 2048, true, true);
    test_attention("DFlash packed empty prefix",16,32,8,0,2560,2048,false,true,false,16,true);
    test_attention("DFlash packed ring wrap",16,32,8,5711,2560,2048,false,true,false,16,true);
    test_attention("DFlash noncausal", 16, 32, 8, 3679, 2560, 2048, false, true);
    test_attention("SWA 512-token wrap", 512, 32, 2, 2601, 2560, 2048, true, false);
    test_attention("Full prefill", 129, 32, 2, 128, 0, 0, true, false);
    for (int bits:{4,6,8,16}) {
        test_attention("Banded causal prefill",129,32,2,16397,0,0,true,false,false,bits);
        test_attention("Aligned banded prefill",128,32,2,16384,0,0,true,false,false,bits);
    }
    test_attention("Window transition",137,32,2,2017,2560,2048,true,false);
    test_attention("Window partial",129,32,2,5681,2560,2048,true,false);
    test_attention("Series SWA early",131,32,2,1,2560,2048,true,true,false,16,false,false,true);
    test_attention("Series SWA edge",253,32,2,1961,2560,2048,true,true,false,16,false,false,true);
    test_attention("Series SWA last",141,32,2,2046,2560,2048,true,true,false,16,false,false,true);
    test_attention("Series SWA wrap",198,32,2,2817,2560,2048,true,true,false,16,false,false,true);
    test_attention("Series full early",142,32,2,3,0,0,true,false,false,16,false,false,true);
    test_attention("Series full Q6",193,32,2,401,0,0,true,false,false,6,false,false,true);
    test_attention("Series full Q4",253,32,2,1537,0,0,true,false,false,4,false,false,true);
    test_attention("Series SWA 128",128,32,2,5117,2560,2048,true,true,false,16,false,false,true);
    test_attention("Series SWA 256",256,32,2,7543,2560,2048,true,true,false,16,false,false,true);
    test_attention("Series full 128",128,32,2,2007,0,0,true,false,false,16,false,false,true);
    test_attention("Series full 256",256,32,2,8209,0,0,true,false,false,8,false,false,true);
    test_attention("Midrange FP16",145,32,2,8192,0,0,true,false);
    test_attention("Midrange Q8",128,32,2,8201,0,0,true,false,false,8);
    test_attention("Series SWA",64,32,2,5091,2560,2048,true,true,false,16,false,false,true);
    for (int bits:{16,8,6,4}) {
        test_attention("Direct prefill",145,32,2,531,0,0,true,false,false,bits);
        test_attention("Series full",64,32,2,8193,0,0,true,false,false,bits,false,false,true);
    }
    test_attention("Full split", 32, 32, 2, 8191, 0, 0, true, false);
    test_attention("Tree full short", 16, 32, 2, 3, 0, 0, true, false, true);
    test_attention("Tree full long", 16, 32, 2, 8193, 0, 0, true, false, true);
    test_attention("Tree sliding", 16, 32, 2, 5173, 2560, 2048, true, true, true);
    test_attention("Split prefill FP16", 65, 32, 2, 8193, 0, 0, true, false);
    test_attention("Tree full 128K", 16, 32, 2, 131073, 0, 0, true, false, true, 4);
    for (int bits : {8,6,4}) {
        auto test = [&](const char* label,int rows,int offset,bool tree) {
            std::string name = "Q"+std::to_string(bits)+" "+label;
            test_attention(name.c_str(),rows,32,2,offset,0,0,true,false,tree,bits);
        };
        test("full decode",1,32769,false);
        test("tree full",16,4097,true);
        test("full prefill",79,257,false);
        test("split prefill",41,8193,false);
    }

    // 3c. DFlash-2 Conv + Astra Bigram Walk + 2-Stage Top-K Verification!
    {
        const int B = 16, H = 6656, n_groups = H / 16;
        std::vector<__half> h_in(B * H);
        std::vector<float> h_dyn(B * 4 * n_groups), h_base(4 * H), ref_out(B * H);
        for (auto& v : h_in) v = __float2half(dist(rng));
        for (auto& v : h_dyn) v = dist(rng) * 0.2f;
        for (auto& v : h_base) v = dist(rng) * 0.5f;
        for (int t = 0; t < B; ++t) {
            for (int c = 0; c < H; ++c) {
                int g = c >> 4;
                float w0 = h_base[2 * H + c] + h_dyn[t * 4 * n_groups + 2 * n_groups + g];
                float r = w0 * __half2float(h_in[t * H + c]);
                if (t > 0) {
                    float w1 = h_base[3 * H + c] + h_dyn[t * 4 * n_groups + 3 * n_groups + g];
                    r += w1 * __half2float(h_in[(t - 1) * H + c]);
                }
                ref_out[t * H + c] = r;
            }
        }
        __half* d_in; float *d_dyn, *d_base, *d_out;
        HIP_CHECK(hipMalloc(&d_in, B * H * 2)); HIP_CHECK(hipMalloc(&d_dyn, h_dyn.size() * 4));
        HIP_CHECK(hipMalloc(&d_base, h_base.size() * 4)); HIP_CHECK(hipMalloc(&d_out, B * H * 4));
        HIP_CHECK(hipMemcpy(d_in, h_in.data(), B * H * 2, hipMemcpyHostToDevice));
        HIP_CHECK(hipMemcpy(d_dyn, h_dyn.data(), h_dyn.size() * 4, hipMemcpyHostToDevice));
        HIP_CHECK(hipMemcpy(d_base, h_base.data(), h_base.size() * 4, hipMemcpyHostToDevice));
        kernel_dflash2_conv<__half, float><<<dim3((H + 255) / 256, B), 256>>>(d_in, d_dyn, d_base, d_out, B, H, 1);
        HIP_CHECK(hipDeviceSynchronize());
        std::vector<float> g_out(B * H);
        HIP_CHECK(hipMemcpy(g_out.data(), d_out, B * H * 4, hipMemcpyDeviceToHost));
        float err = 0;
        for (size_t i = 0; i < g_out.size(); ++i) err = checked_max(err, fabsf(g_out[i] - ref_out[i]));
        printf("  [DFlash-2 Grouped Dyn Conv] max_abs_err = %.2e %s\n", err, verdict(err < 1e-5f));
        // Ensure the first row in every job ignores the preceding job.
        BatchStep packed{};
        for (int t=0;t<B;++t) {
            packed.lane[t].generated=t%3;
            if (t%3) continue;
            for (int c=0;c<H;++c) {
                float w=h_base[2*H+c]+h_dyn[(t*4+2)*n_groups+(c>>4)];
                ref_out[t*H+c]=w*__half2float(h_in[t*H+c]);
            }
        }
        BatchStep* meta;
        HIP_CHECK(hipMalloc(&meta,sizeof(packed)));
        HIP_CHECK(hipMemcpy(meta,&packed,sizeof(packed),hipMemcpyHostToDevice));
        kernel_dflash2_conv<__half,float,true><<<dim3((H+255)/256,B),256>>>(d_in,d_dyn,d_base,d_out,B,H,1,meta);
        HIP_CHECK(hipMemcpy(g_out.data(),d_out,B*H*4,hipMemcpyDeviceToHost));
        err=0;
        for(size_t i=0;i<g_out.size();++i) err=checked_max(err,fabsf(g_out[i]-ref_out[i]));
        printf("  [DFlash-2 independent convolutions] max_abs_err = %.2e %s\n",err,verdict(err<1e-5f));
        HIP_CHECK(hipFree(meta));
        HIP_CHECK(hipFree(d_in)); HIP_CHECK(hipFree(d_dyn)); HIP_CHECK(hipFree(d_base)); HIP_CHECK(hipFree(d_out));
    }

    // Test the same dispatch used for generation. Include ties, an odd final
    // partition, and many winners mapped to one lane of the same work group.
    {
        constexpr int V=202048, rows=16;
        std::vector<float> logits(rows*V);
        for(auto& v:logits) v=(int(rng()%2049)-1024)/512.f;
        std::fill(logits.begin(),logits.begin()+V,0.f);
        for(int k=0;k<64;++k) {
            logits[V + V-1-k]=3.f;
            logits[2*V + 256*k]=4.f-k/64.f;
            logits[3*V + k*32]=3.f+k/64.f;
        }
        std::vector<int32_t> ref(rows*64);
        for(int row=0;row<rows;++row) {
            std::vector<int> order(V);
            for(int i=0;i<V;++i) order[i]=i;
            const float* v=logits.data()+row*V;
            std::partial_sort(order.begin(),order.begin()+64,order.end(),[&](int a,int b){
                return v[a]==v[b] ? a<b : v[a]>v[b];
            });
            std::copy_n(order.begin(),64,ref.begin()+row*64);
        }

        float *device_scores,*values;
        TopKPair* parts;
        int32_t* ids;
        StepMeta meta{},*device_meta;
        meta.rng_step=34;
        for(int m=0;m<rows;++m) {
            meta.tree.visible[m]=1;
            meta.tree.depth[m]=(m+1)/2;
        }
        HIP_CHECK(hipMalloc(&device_scores,logits.size()*sizeof(float)));
        HIP_CHECK(hipMalloc(&parts,rows*top_partitions(V)*64*sizeof(TopKPair)));
        HIP_CHECK(hipMalloc(&ids,rows*64*sizeof(int32_t)));
        HIP_CHECK(hipMalloc(&values,rows*64*sizeof(float)));
        HIP_CHECK(hipMalloc(&device_meta,sizeof(meta)));
        HIP_CHECK(hipMemcpy(device_meta,&meta,sizeof(meta),hipMemcpyHostToDevice));
        HIP_CHECK(hipMemcpy(device_scores,logits.data(),logits.size()*sizeof(float),hipMemcpyHostToDevice));
        auto test = [&]<int K>(int keep,float scale,float cap,bool gumbel=false) {
            constexpr uint64_t seed=9123;
            constexpr float temp=.7f, mass=.8f;
            const bool sample=keep!=0;
            select_logits<K>(device_scores,parts,ids,values,rows,V,scale,cap,sample,
                             temp,mass,seed,device_meta,keep,nullptr,nullptr,gumbel);
            std::vector<int32_t> got(rows*(sample?1:K));
            std::vector<TokenSignal> signals(rows);
            if(sample) {
                auto dst=reinterpret_cast<TokenSignal*>(values);
                token_stats::measure(device_scores,ids,parts,dst,rows,V,scale,cap,nullptr);
                HIP_CHECK(hipMemcpy(signals.data(),dst,rows*sizeof(TokenSignal),hipMemcpyDeviceToHost));
            }
            std::vector<float> scores(rows*K);
            HIP_CHECK(hipMemcpy(got.data(),ids,got.size()*sizeof(int32_t),hipMemcpyDeviceToHost));
            if(!sample)
                HIP_CHECK(hipMemcpy(scores.data(),values,scores.size()*sizeof(float),hipMemcpyDeviceToHost));
            int errors=0;
            for(int m=0;m<rows;++m) {
                auto value=[&](int k){
                    float x=logits[m*V+ref[m*64+k]];
                    if(scale!=0) x*=scale;
                    return cap>0 ? cap*tanhf(x/cap) : x;
                };
                if(!sample) {
                    for(int j=0;j<K;++j) {
                        errors+=got[m*K+j]!=ref[m*64+j];
                        errors+=!(fabsf(scores[m*K+j]-value(j))<2e-6f);
                    }
                } else {
                    // Match the defined FP32 inclusive nucleus cutoff.
                    // At 35 equal logits, comparing 28/35 in double to
                    // float(.8) would include an unintended 29th entry.
                    float p[K]{},sum=0;
                    for(int k=0;k<keep;++k) {
                        p[k]=expf((value(k)-value(0))/temp);
                        sum+=p[k];
                    }
                    const float inv=1.f/sum;
                    float part=0;
                    int count=0;
                    do {
                        p[count]*=inv;
                        part+=p[count++];
                    } while(count<keep && part<mass);
                    uint64_t z=seed ^ ((meta.rng_step+meta.tree.depth[m])*0x9E3779B97F4A7C15ULL);
                    z=(z^(z>>30))*0xBF58476D1CE4E5B9ULL;
                    z=(z^(z>>27))*0x94D049BB133111EBULL;
                    z^=z>>31;
                    double draw=double(z>>40)*part/16777216.;
                    int chosen=0;
                    while(chosen+1<count && draw>=p[chosen]) draw-=p[chosen++];
                    if (gumbel) {
                        float high=-INFINITY;
                        for (int k=0;k<count;++k) {
                            float v=value(k)+temp*token_gumbel(seed,
                                    meta.rng_step+meta.tree.depth[m],ref[m*64+k]);
                            if (v>high) {high=v;chosen=k;}
                        }
                    }
                    errors+=got[m]!=ref[m*64+chosen];
                    double weight=0,moment=0;
                    for(int token=0;token<V;++token) {
                        float x=logits[m*V+token];
                        if(scale) x*=scale;
                        if(cap>0) x=cap*tanhf(x/cap);
                        double w=std::exp(double(x)-value(0));
                        weight+=w;
                        moment+=w*x;
                    }
                    double lse=std::log(weight)+value(0);
                    errors+=!(std::abs(signals[m].nll-(lse-value(chosen)))<1e-5);
                    errors+=!(std::abs(signals[m].entropy-(lse-moment/weight))<1e-5);
                }
            }
            printf("  [202K logits top-%d, sample=%d, cap=%.1f] errors=%d %s\n",
                    K,keep,cap,errors,verdict(errors==0));
        };
        test.template operator()<1>(1,0,0);
        test.template operator()<1>(1,.75f,3.5f);
        test.template operator()<16>(0,0,0);
        test.template operator()<16>(7,.75f,3.5f);
        test.template operator()<32>(0,0,0);
        test.template operator()<32>(20,.75f,3.5f);
        test.template operator()<32>(32,0,0);
        test.template operator()<64>(0,.75f,3.5f);
        test.template operator()<64>(35,0,0);
        test.template operator()<64>(64,0,0);
        test.template operator()<16>(7,.75f,3.5f,true);
        test.template operator()<32>(20,.75f,3.5f,true);
        test.template operator()<64>(64,0,0,true);
        HIP_CHECK(hipFree(device_scores)); HIP_CHECK(hipFree(parts)); HIP_CHECK(hipFree(ids));
        HIP_CHECK(hipFree(values)); HIP_CHECK(hipFree(device_meta));
    }

    // 3e. Phase 2: Last-Block Fused M=1 GEMV + _ADD_AND_NORM (208 WGs, 10 consecutive replays!)
    {
        const int N = 6656, K = 4096, nb_k = K / 256;
        std::vector<BlockQ4K> raw((size_t)N * nb_k);
        for (auto& b : raw) {
            b.d = 0x2C00; b.dmin = 0x2800; // small FP16 scales
            for (int i = 0; i < 12; ++i) b.scales[i] = (uint8_t)(rng() & 0x3F);
            for (int i = 0; i < 128; ++i) b.qs[i] = (uint8_t)(rng() & 0xFF);
        }
        std::vector<__half> h_X(K);
        std::vector<float> h_bef(N), h_wp(N), h_wn(N);
        for (auto& v : h_X) v = __float2half(dist(rng) * 0.5f);
        for (auto& v : h_bef) v = dist(rng);
        for (auto& v : h_wp) v = 0.5f + 0.5f * fabsf(dist(rng));
        for (auto& v : h_wn) v = 0.5f + 0.5f * fabsf(dist(rng));

        BlockQ4K* d_raw; Q4KTile* d_w; __half *d_X, *d_sub_h, *d_n1, *d_n2;
        float *d_xsin, *d_xs1, *d_xs2, *d_bef, *d_wp, *d_wn, *d_h1, *d_h2, *d_sub_f;
        uint32_t* d_cnt;
        HIP_CHECK(hipMalloc(&d_raw, raw.size() * sizeof(BlockQ4K)));
        HIP_CHECK(hipMalloc(&d_w, (size_t)(N / 32) * nb_k * sizeof(Q4KTile)));
        HIP_CHECK(hipMalloc(&d_X, K * 2)); HIP_CHECK(hipMalloc(&d_sub_h, N * 2));
        HIP_CHECK(hipMalloc(&d_n1, N * 2)); HIP_CHECK(hipMalloc(&d_n2, N * 2));
        HIP_CHECK(hipMalloc(&d_xsin, (K / 32) * 4));
        HIP_CHECK(hipMalloc(&d_xs1, (N / 32) * 4)); HIP_CHECK(hipMalloc(&d_xs2, (N / 32) * 4));
        HIP_CHECK(hipMalloc(&d_bef, N * 4)); HIP_CHECK(hipMalloc(&d_wp, N * 4)); HIP_CHECK(hipMalloc(&d_wn, N * 4));
        HIP_CHECK(hipMalloc(&d_h1, N * 4)); HIP_CHECK(hipMalloc(&d_h2, N * 4));
        HIP_CHECK(hipMalloc(&d_sub_f, N * 4)); HIP_CHECK(hipMalloc(&d_cnt, 4));
        HIP_CHECK(hipMemcpy(d_raw, raw.data(), raw.size() * sizeof(BlockQ4K), hipMemcpyHostToDevice));
        launch_repack_q4k(d_raw, d_w, N, K);
        HIP_CHECK(hipMemcpy(d_X, h_X.data(), K * 2, hipMemcpyHostToDevice));
        HIP_CHECK(hipMemcpy(d_bef, h_bef.data(), N * 4, hipMemcpyHostToDevice));
        HIP_CHECK(hipMemcpy(d_wp, h_wp.data(), N * 4, hipMemcpyHostToDevice));
        HIP_CHECK(hipMemcpy(d_wn, h_wn.data(), N * 4, hipMemcpyHostToDevice));
        HIP_CHECK(hipMemset(d_cnt, 0, 4));
        kernel_compute_xsum<<<dim3((K / 32 + 255) / 256, 1), 256>>>(d_X, d_xsin, 1, K);

        // Reference: separate intra-4w GEMV + kernel_add_and_norm
        kernel_q4k_gemv_n32_intra_splitk<4, true, __half><<<N / 32, 128>>>(d_w, d_X, d_xsin, d_sub_h, N, nb_k);
        kernel_add_and_norm_m1_vec<<<1,1024>>>(d_bef,d_sub_h,d_wp,d_wn,d_h1,d_n1,d_xs1,N,1e-8f,1e-5f);

        // Fused: build FusedAddNormArgs on device and run 10 consecutive replays + speed compare!
        FusedAddNormArgs h_args{d_sub_f, d_cnt, d_bef, d_wp, d_wn, d_h2, d_n2, d_xs2, 1e-8f, 1e-5f};
        FusedAddNormArgs* d_args = nullptr;
        HIP_CHECK(hipMalloc(&d_args, sizeof(FusedAddNormArgs)));
        HIP_CHECK(hipMemcpy(d_args, &h_args, sizeof(FusedAddNormArgs), hipMemcpyHostToDevice));
        for (int rep = 0; rep < 10; ++rep) {
            kernel_q4k_m1_gemv_add_norm<4, true><<<N / 32, 128>>>(d_w, d_X, d_xsin, d_args, N, nb_k);
        }
        HIP_CHECK(hipDeviceSynchronize());

        // Speed check: separate intra-4w + vectorized 1024-thread AddNorm vs Fused GEMV+AddNorm!
        float t_sep = time_kernel_ms([&]() {
            kernel_q4k_gemv_n32_intra_splitk<4, true, __half><<<N / 32, 128>>>(d_w, d_X, d_xsin, d_sub_h, N, nb_k);
            kernel_add_and_norm_m1_vec<<<1, 1024>>>(d_bef, d_sub_h, d_wp, d_wn, d_h1, d_n1, d_xs1, N, 1e-8f, 1e-5f);
        }, 10, 100) * 1000.f;
        float t_fus = time_kernel_ms([&]() {
            kernel_q4k_m1_gemv_add_norm<4, true><<<N / 32, 128>>>(d_w, d_X, d_xsin, d_args, N, nb_k);
        }, 10, 100) * 1000.f;

        std::vector<float> h1(N), h2(N), xs1(N / 32), xs2(N / 32);
        std::vector<__half> n1(N), n2(N);
        HIP_CHECK(hipMemcpy(h1.data(), d_h1, N * 4, hipMemcpyDeviceToHost));
        HIP_CHECK(hipMemcpy(h2.data(), d_h2, N * 4, hipMemcpyDeviceToHost));
        HIP_CHECK(hipMemcpy(n1.data(), d_n1, N * 2, hipMemcpyDeviceToHost));
        HIP_CHECK(hipMemcpy(n2.data(), d_n2, N * 2, hipMemcpyDeviceToHost));
        HIP_CHECK(hipMemcpy(xs1.data(), d_xs1, (N / 32) * 4, hipMemcpyDeviceToHost));
        HIP_CHECK(hipMemcpy(xs2.data(), d_xs2, (N / 32) * 4, hipMemcpyDeviceToHost));
        float eh = 0, en = 0, ex = 0;
        for (int i = 0; i < N; ++i) {
            eh = checked_max(eh, fabsf(h1[i] - h2[i]));
            en = checked_max(en, fabsf(__half2float(n1[i]) - __half2float(n2[i])));
        }
        for (int i = 0; i < N / 32; ++i) ex = checked_max(ex, fabsf(xs1[i] - xs2[i]));
        printf("  [Fused M=1 GEMV+_ADD_AND_NORM (208 WGs x 10)] err_h=%.2e err_n=%.2e err_xs=%.2e (sep=%.1fus vs fused=%.1fus) %s\n",
               eh, en, ex, t_sep, t_fus, verdict(eh < 1e-5f && en < 1e-3f && ex < 1e-3f));
        HIP_CHECK(hipFree(d_args));
        HIP_CHECK(hipFree(d_raw)); HIP_CHECK(hipFree(d_w)); HIP_CHECK(hipFree(d_X)); HIP_CHECK(hipFree(d_sub_h));
        HIP_CHECK(hipFree(d_n1)); HIP_CHECK(hipFree(d_n2)); HIP_CHECK(hipFree(d_xsin)); HIP_CHECK(hipFree(d_xs1));
        HIP_CHECK(hipFree(d_xs2)); HIP_CHECK(hipFree(d_bef)); HIP_CHECK(hipFree(d_wp)); HIP_CHECK(hipFree(d_wn));
        HIP_CHECK(hipFree(d_h1)); HIP_CHECK(hipFree(d_h2)); HIP_CHECK(hipFree(d_sub_f));
        HIP_CHECK(hipFree(d_cnt));
    }

    // 3f. Production Q8 writer plus attention against an independent FP16 path.
    {
        const int M_pre = 128, M_ver = 11, n_q = 32, n_kv = 2, stride = 256;
        const float sc = 1.0f / sqrtf(128.0f);
        std::vector<__half> h_qkvg((size_t)(M_pre + M_ver) * 8704);
        std::vector<float> h_qn(128, 1.5f), h_kn(128, 1.0f);
        for (auto& v : h_qkvg) v = __float2half(dist(rng) * 0.5f);

        __half *d_qkvg, *d_q, *d_kf, *d_vf, *d_of, *d_oq;
        KvQ8Slot *d_kq, *d_vq;
        float *d_qn, *d_kn, *d_pm, *d_pl, *d_pO;
        StepMeta* d_meta;
        HIP_CHECK(hipMalloc(&d_qkvg, h_qkvg.size() * 2));
        HIP_CHECK(hipMalloc(&d_q, (size_t)M_pre * 4096 * 2));
        HIP_CHECK(hipMalloc(&d_kf, (size_t)n_kv * stride * 128 * 2));
        HIP_CHECK(hipMalloc(&d_vf, (size_t)n_kv * stride * 128 * 2));
        HIP_CHECK(hipMalloc(&d_kq, (size_t)n_kv * stride * sizeof(KvQ8Slot)));
        HIP_CHECK(hipMalloc(&d_vq, (size_t)n_kv * stride * sizeof(KvQ8Slot)));
        HIP_CHECK(hipMalloc(&d_of, (size_t)M_pre * 4096 * 2));
        HIP_CHECK(hipMalloc(&d_oq, (size_t)M_pre * 4096 * 2));
        HIP_CHECK(hipMalloc(&d_qn, 128 * 4)); HIP_CHECK(hipMalloc(&d_kn, 128 * 4));
        HIP_CHECK(hipMalloc(&d_pm, max_partial_rows * n_q * 4));
        HIP_CHECK(hipMalloc(&d_pl, max_partial_rows * n_q * 4));
        HIP_CHECK(hipMalloc(&d_pO, max_partial_rows * n_q * 128 * 4));
        HIP_CHECK(hipMalloc(&d_meta, sizeof(StepMeta)));

        HIP_CHECK(hipMemcpy(d_qkvg, h_qkvg.data(), h_qkvg.size() * 2, hipMemcpyHostToDevice));
        HIP_CHECK(hipMemcpy(d_qn, h_qn.data(), 128 * 4, hipMemcpyHostToDevice));
        HIP_CHECK(hipMemcpy(d_kn, h_kn.data(), 128 * 4, hipMemcpyHostToDevice));

        // Prefill M=128: FP16 vs Q8_0
        kernel_qk_norm_rope_kv_write<<<dim3(n_q + n_kv, M_pre), 32>>>(
            d_qkvg, d_qn, d_kn, d_q, d_kf, d_vf, M_pre, 8704, n_q, n_kv, 0, stride, 0, false, ROPE_NONE, 500000.f, 1e-5f);
        kernel_flash_attn_prefill_wmma<<<dim3(M_pre / 16, n_q / 4), 128>>>(
            d_q, d_kf, d_vf, d_of, M_pre, n_q, n_kv, stride, 0, 0, M_pre, 0, sc, d_qkvg, 8704, 4608);

        auto quantized = [&](int n,int base) {
            StepMeta params{base,base,base+n,0,0};
            HIP_CHECK(hipMemcpy(d_meta,&params,sizeof(params),hipMemcpyHostToDevice));
            const auto* input = d_qkvg + (size_t)base * 8704;
            kernel_qk_norm_kv_write_quantized<<<dim3(n_q+n_kv,n),32>>>(
                input,d_qn,d_kn,d_q,d_kq,d_vq,d_meta,n,8704,n_q,n_kv,stride,1e-5f);
            target_attention(d_q,d_kq,d_vq,d_oq,d_pm,d_pl,d_pO,d_meta,n,stride,0,
                             base,0,false,sc,input);
        };
        quantized(M_pre,0);
        HIP_CHECK(hipDeviceSynchronize());

        std::vector<__half> of(M_pre * 4096), oq(M_pre * 4096);
        HIP_CHECK(hipMemcpy(of.data(), d_of, of.size() * 2, hipMemcpyDeviceToHost));
        HIP_CHECK(hipMemcpy(oq.data(), d_oq, oq.size() * 2, hipMemcpyDeviceToHost));
        float ep = 0;
        for (size_t i = 0; i < of.size(); ++i) ep = checked_max(ep, fabsf(__half2float(of[i]) - __half2float(oq[i])));

        // M=1 Fused Q8 vs FP16 at pos=128
        StepMeta sm{M_pre, M_pre, M_pre + 1, 0, 0};
        HIP_CHECK(hipMemcpy(d_meta, &sm, sizeof(sm), hipMemcpyHostToDevice));
        const __half* d_qkvg_1 = d_qkvg + (size_t)M_pre * 8704;
        kernel_m1_qk_rope_kv_attn_gated_g<<<n_q, 256>>>(
            d_qkvg_1, d_qn, d_kn, d_kf, d_vf, d_of, nullptr, d_meta, n_q, n_kv, stride, 0, 0, ROPE_NONE, 500000.f, 1e-5f, sc);
        quantized(1,M_pre);
        HIP_CHECK(hipDeviceSynchronize());
        HIP_CHECK(hipMemcpy(of.data(), d_of, 4096 * 2, hipMemcpyDeviceToHost));
        HIP_CHECK(hipMemcpy(oq.data(), d_oq, 4096 * 2, hipMemcpyDeviceToHost));
        float em1 = 0;
        for (int i = 0; i < 4096; ++i) em1 = checked_max(em1, fabsf(__half2float(of[i]) - __half2float(oq[i])));

        // Verify M=11 SplitK Q8 vs FP16 at pos=128
        StepMeta smv{M_pre, M_pre, M_pre + M_ver, 0, 0};
        HIP_CHECK(hipMemcpy(d_meta, &smv, sizeof(smv), hipMemcpyHostToDevice));
        kernel_qk_norm_rope_kv_write_g<<<dim3(n_q + n_kv, M_ver), 32>>>(
            d_qkvg_1, d_qn, d_kn, d_q, d_kf, d_vf, d_meta, M_ver, 8704, n_q, n_kv, stride, 0, false, ROPE_NONE, 500000.f, 1e-5f);
        kernel_flash_attn_splitk_g<4><<<dim3((M_ver + 3) / 4, n_q / 4, 6), 128>>>(
            d_q, d_kf, d_vf, d_pm, d_pl, d_pO, d_meta, M_ver, n_q, n_kv, stride, 0, 0, true, false, sc, 6);
        kernel_flash_attn_merge<<<dim3(n_q, M_ver), 128>>>(d_pm, d_pl, d_pO, d_of, M_ver, n_q, 6, d_qkvg_1, nullptr, 8704, 4608);

        quantized(M_ver,M_pre);
        HIP_CHECK(hipDeviceSynchronize());
        HIP_CHECK(hipMemcpy(of.data(), d_of, M_ver * 4096 * 2, hipMemcpyDeviceToHost));
        HIP_CHECK(hipMemcpy(oq.data(), d_oq, M_ver * 4096 * 2, hipMemcpyDeviceToHost));
        float ev = 0;
        for (int i = 0; i < M_ver * 4096; ++i) ev = checked_max(ev, fabsf(__half2float(of[i]) - __half2float(oq[i])));

        printf("  [Q8_0 Full KV Attn vs FP16] prefill=%.2e m1=%.2e verify11=%.2e %s\n",
               ep, em1, ev, verdict(ep < 1.5e-2f && em1 < 1.5e-2f && ev < 1.5e-2f));
        HIP_CHECK(hipFree(d_qkvg)); HIP_CHECK(hipFree(d_q)); HIP_CHECK(hipFree(d_kf)); HIP_CHECK(hipFree(d_vf));
        HIP_CHECK(hipFree(d_kq)); HIP_CHECK(hipFree(d_vq)); HIP_CHECK(hipFree(d_of)); HIP_CHECK(hipFree(d_oq));
        HIP_CHECK(hipFree(d_qn)); HIP_CHECK(hipFree(d_kn)); HIP_CHECK(hipFree(d_pm)); HIP_CHECK(hipFree(d_pl));
        HIP_CHECK(hipFree(d_pO)); HIP_CHECK(hipFree(d_meta));
    }
}

// Real output weights. Compare with the complete language-model head
// at the scalar, matrix and partial-tile dispatch boundaries.
static void verify_label_projection(const GgufFile& gf) {
    const auto& t=gf.require_tensor("output.weight");
    const int dim=int(t.ne[0]),vocab=int(t.ne[1]),columns=LabelSet::projection;
    constexpr int rows=BatchStep::tile;
    BlockQ4K* raw;
    Q4KTile* weights;
    __half* x;
    float *full,*partial,*sum;
    HIP_CHECK(hipMalloc(&raw,t.n_bytes()));
    HIP_CHECK(hipMalloc(&weights,t.n_bytes()));
    HIP_CHECK(hipMemcpy(raw,gf.tensor_data(t),t.n_bytes(),hipMemcpyHostToDevice));
    launch_repack_q4k(raw,weights,vocab,dim);
    HIP_CHECK(hipFree(raw));
    HIP_CHECK(hipMalloc(&x,rows*dim*sizeof(__half)));
    HIP_CHECK(hipMalloc(&full,rows*vocab*sizeof(float)));
    HIP_CHECK(hipMalloc(&partial,rows*columns*sizeof(float)));
    HIP_CHECK(hipMalloc(&sum,dim/32*sizeof(float)));
    std::vector<__half> input(rows*dim);
    std::mt19937 rng(7001);
    for (auto& v:input) v=__float2half((int(rng()%2048)-1024)/512.f);
    HIP_CHECK(hipMemcpy(x,input.data(),rows*dim*sizeof(__half),hipMemcpyHostToDevice));
    kernel_compute_xsum<<<(dim/32+255)/256,256>>>(x,sum,1,dim);
    std::vector<float> a(rows*columns),b(rows*columns);
    bool ok=true;
    for (int m:{1,2,15,16,17,31,32,63,64,65,128,511,512}) {
        launch_q4k_linear<float>(weights,x,full,m,vocab,dim,m==1 ? sum : nullptr,nullptr,nullptr);
        project_labels(weights,x,partial,m,dim,sum,nullptr);
        HIP_CHECK(hipMemcpy2D(a.data(),columns*sizeof(float),full,vocab*sizeof(float),
                              columns*sizeof(float),m,hipMemcpyDeviceToHost));
        HIP_CHECK(hipMemcpy(b.data(),partial,m*columns*sizeof(float),hipMemcpyDeviceToHost));
        if (std::memcmp(a.data(),b.data(),m*columns*sizeof(float)) ||
            !std::all_of(a.begin(),a.begin()+m*columns,[](float x){return std::isfinite(x);})) {
            printf("  Label projection mismatch at M=%d\n",m);
            ok=false;
        }
    }
    printf("  [Label logits vs %d rows, 13 shapes] %s\n",vocab,verdict(ok));
    HIP_CHECK(hipFree(x));
    HIP_CHECK(hipFree(weights));
    HIP_CHECK(hipFree(sum));
    HIP_CHECK(hipFree(full));
    HIP_CHECK(hipFree(partial));
}

// Cover the complete output matrix including bytes adjacent to the
// borrowed region. Check explicit completion, early cancellation, and
// stack unwinding from a callback on a non-default stream.
static void verify_prefill_scratch(const GgufFile& gf) {
    const auto& t=gf.require_tensor("output.weight");
    const auto* src=reinterpret_cast<const uint8_t*>(gf.tensor_data(t));
    const size_t bytes=t.n_bytes();
    Q4KTile* weights=nullptr;
    hipStream_t stream;
    HIP_CHECK(hipStreamCreate(&stream));
    HIP_CHECK(hipMalloc(&weights,bytes));
    HIP_CHECK(hipMemcpy(weights,src,bytes,hipMemcpyHostToDevice));
    KvSnapshot backing;
    std::vector<uint8_t> chunk(8u<<20);
    const char* labels[]{"complete","cancel","exception"};
    const int lengths[]{65537,1047552,524288};
    for (int i=0;i<3;++i) {
        const int total=lengths[i];
        auto simulate=[&] {
            PrefillScratch scratch(stream);
            scratch.borrow(weights,bytes,1048576,total,backing);
            if (!scratch.device || scratch.size!=prefill_backup(total)) return false;
            HIP_CHECK(hipMemsetAsync(weights,77+i,scratch.size,stream));
            if (i==1) return true;
            if (i==2) throw std::runtime_error("callback stopped");
            scratch.restore();
            return true;
        };
        bool ok=false;
        try { ok=simulate(); }
        catch (const std::runtime_error&) { ok=(i==2); }
        HIP_CHECK(hipStreamSynchronize(stream));
        for (size_t p=0; p<bytes; p+=chunk.size()) {
            auto n=std::min(chunk.size(),bytes-p);
            HIP_CHECK(hipMemcpy(chunk.data(),reinterpret_cast<uint8_t*>(weights)+p,n,hipMemcpyDeviceToHost));
            if (memcmp(chunk.data(),src+p,n)) { ok=false; break; }
        }
        printf("  [Output table %s] %zu bytes %s\n",labels[i],bytes,verdict(ok));
    }
    HIP_CHECK(hipFree(weights));
    HIP_CHECK(hipStreamDestroy(stream));
}

int main(int argc, char** argv) {
    // Resolve and check the model before running any real-weight kernel.
    auto usage=[](FILE* out) {
        fprintf(out,"Usage: perigee_bench.exe [model.gguf] [--check | --gates | --projections]\n"
                    "  --check        Run GPU correctness tests without speed tests\n"
                    "  --gates        Time feed-forward gates on the target model\n"
                    "  --projections  Compare two 16-row matrix kernels\n");
    };
    if (argc==2 && std::string(argv[1])=="--help") { usage(stdout); return 0; }
    const char* runtime=std::getenv("PERIGEE_RUNTIME");
    std::string path=std::string(runtime && *runtime ? runtime : "C:\\Developer\\hypergravity-runtime")+
                     "\\models\\Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf";
    const bool explicit_path=argc>1 && argv[1][0]!='-';
    int next=explicit_path?2:1;
    if (explicit_path) path=argv[1];
    const std::string mode=argc>next?argv[next]:"";
    if (argc>next+1 || (!mode.empty() && mode!="--gates" && mode!="--projections" && mode!="--check")) {
        usage(stderr);
        return 2;
    }
    if (mode=="--gates") return benchmark_gates(path.c_str());
    if (mode=="--projections") {
        GgufFile model;
        if (!model.open(path.c_str(),true) || !check_muse_layout(model,false,8192)) return 2;
        return verify_projections(model,true) ? 0 : 1;
    }
    hipDeviceProp_t prop;
    HIP_CHECK(hipGetDeviceProperties(&prop, 0));
    printf("Perigee-HIP Bench (Astra 6.3 Q4K_N32_K256) | GPU: %s (%s, %d WGPs, Wave%d)\n\n",
           prop.name, prop.gcnArchName, prop.multiProcessorCount, prop.warpSize);

    const char* gguf_path=path.c_str();
    GgufFile gf;
    if (gf.open(gguf_path, true)) {
        if (!check_muse_layout(gf,false,8192)) return 2;
        printf("Opened GGUF: %s (%zu tensors, data_offset=%zu)\n",
               gguf_path, gf.tensors().size(), gf.data_offset());
        const auto& t = gf.require_tensor("blk.0.attn_q.weight");
        printf("Testing on REAL weights '%s' dims=[%llu, %llu] type=%u\n\n",
               t.name.c_str(), (unsigned long long)t.ne[0], (unsigned long long)t.ne[1], (unsigned)t.type);
        const BlockQ4K* blocks = reinterpret_cast<const BlockQ4K*>(gf.tensor_data(t));
        verify_q4k_correctness(blocks, 256, (int)t.ne[0]);
        verify_complete_tiles(blocks,t.n_bytes()/sizeof(BlockQ4K));
        verify_prefill_scratch(gf);
        verify_label_projection(gf);
        bool exact=verify_projections(gf,false);
        printf("  [16-row projections] K=4096 and K=19968, output bits %s\n",verdict(exact));
    } else {
        if (explicit_path || !mode.empty()) return 2;
        fprintf(stderr, "Failed to open GGUF, falling back to synthetic blocks\n");
        std::vector<BlockQ4K> fake(256 * 26);
        std::memset(fake.data(), 0x25, fake.size() * sizeof(BlockQ4K));
        verify_q4k_correctness(fake.data(), 256, 6656);
        verify_complete_tiles(fake.data(),fake.size());
    }

    if (mode!="--check") benchmark_q4k_shapes();
    verify_muse_and_dflash_kernels();
    printf("Correctness failures = %d\n", failures);
    return failures ? 1 : 0;
}
