#pragma once
// Perigee-HIP: End-to-End Muse-Glimmer 1.5 30B + DFlash-2 2.8B GPU Inference Engine
// Features:
//  - Canonical Astra 6.3 Q4K_N32_K256 repacked VRAM weights (zero extra persistent VRAM)
//  - Fused Q+K+V+Gate [6656, 8704] and FFN Gate+Up [6656, 39936] projections
//  - SWA ring sized for every query in a prefill chunk + full KV cache
//  - Exact Muse-Glimmer 1.5 math (post_norm_eps=1e-8, pre_norm_eps=1e-5, NORM RoPE on SWA / NoPE on Full,
//    QK-RMSNorm with baked 3.87 scale, sigmoid attn gate, logit_scale=0.196116 + tanh softcap 20.0)
//  - Complete DFlash-2 2.8B drafter (5 non-causal SWA layers, fc, enc.output_norm, NEOX RoPE,
//    grouped dynamic 2-tap conv, Astra fused 256-thread rank-256 bigram _walk selector)
//  - HIP Graph capture for M=1 decode and speculative verification steps!

#include <hip/hip_runtime.h>
#include <hip/hip_fp16.h>

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <functional>
#include <exception>
#include <string>
#include <unordered_map>
#include <vector>

#include "gguf.hpp"
#include "muse_layout.hpp"
#include "context_plan.hpp"
#include "json.hpp"
#include "q4k_kernels.hip"
#include "muse_kernels.hip"
#include "attention.hip"
#include "classify.hpp"
#define PERIGEE_DRAFT_TREE 1
#define PERIGEE_BATCH_LOOKAHEAD 1
#include "tokenizer.hpp"
#include "guesser.hpp"
#include "series.hpp"
#include "rewrite.hpp"
#include "kv_pool.hpp"
#include "rewind.hpp"
#include "sections.hpp"
#define PERIGEE_SECTIONS 1

namespace perigee {

#define PERIGEE_HIP_CHECK(call) do { \
    hipError_t _err = (call); \
    if (_err != hipSuccess) { \
        fprintf(stderr, "Perigee-HIP fatal error: %s at %s:%d\n", hipGetErrorString(_err), __FILE__, __LINE__); \
        std::exit(1); \
    } \
} while (0)

// Compute exactly the letter-bearing prefix of the vocabulary matrix.
// Use the same two-wave split as the full output projection for one row.
inline void project_labels(const Q4KTile* weight,const __half* x,float* logits,
                           int m,int dim,const float* xsum,hipStream_t stream) {
    constexpr int columns=LabelSet::projection;
    if (m==1)
        kernel_q4k_gemv_n32_intra_splitk<2,true,float><<<columns/32,64,0,stream>>>(
            weight,x,xsum,logits,columns,dim/256);
    else
        launch_q4k_linear<float>(weight,x,logits,m,columns,dim,nullptr,nullptr,stream);
}

struct SamplingParams {
    float    temperature = 0.0f;  // 0.0 = greedy
    int      top_k       = 64;
    float    top_p       = 0.95f;
    uint64_t seed        = 19770423ULL;
    bool     token_stats = false;
    bool     gumbel = false;
    float    proposal_noise = .7f;
};

struct GenStats {
    int    prompt_tokens    = 0;
    int    kept_tokens      = 0;
    int    read_tokens      = 0;
    int    generated_tokens = 0;
    double restore_ms       = 0.0;
    double prefill_ms       = 0.0;
    double decode_ms        = 0.0;
    double ttft_ms          = 0.0;
    int    draft_proposed   = 0;
    int    draft_accepted   = 0;
    int    lookup_proposed  = 0;
    int    lookup_accepted  = 0;
    int    project_accepted = 0;
    int    rewrite_proposed = 0;
    int    rewrite_accepted = 0;
    int    series_proposed  = 0;
    int    series_accepted  = 0;
    int    verify_steps     = 0;
    int    tree_steps       = 0;
    int    branch_hits      = 0;
    double draft_time_ms    = 0.0;
    double verify_time_ms   = 0.0;
    double vram_used_mib    = 0.0;
    bool   stopped          = false;
    bool   hit_length       = false;
};

struct GenerateOptions {
    int   n_draft            = 15;
    float p_min              = 0.25f;
    bool  use_hybrid_guesser = true;
    bool  use_tree           = true;
    bool  rewrite            = true;
    int   series_rows        = 512;
    int   copy_rows          = 128;
    float tree_temperature   = 1.5f;
    bool  reuse_prefix       = true;
    bool  save_turn_ckpt     = true;
    std::string hint_text;
    std::string project_key;
    const std::atomic<bool>* stop_flag = nullptr;
    std::function<void(int kept, int done, int total, double seconds)> on_reading = nullptr;
    std::function<void(int32_t)> on_token = nullptr;
};

// The dense output projection is only used once the input is complete.
// Borrow its storage for the long-attention tile cache. All writes and
// the final exact restoration are ordered on the same HIP stream.
// A cancelled chunk, callback failure or early return must restore too.
struct PrefillScratch {
    hipStream_t stream;
    void* device = nullptr;
    uint8_t* host = nullptr;
    size_t size = 0;

    explicit PrefillScratch(hipStream_t s) : stream(s) {}
    PrefillScratch(const PrefillScratch&) = delete;
    PrefillScratch& operator=(const PrefillScratch&) = delete;

    void borrow(Q4KTile* weights,size_t weight_bytes,int capacity,int total,KvSnapshot& backing) {
        const size_t bytes=prefill_backup(capacity);
        if (!bytes || bytes>weight_bytes) return;
        if (!backing.pinned_buf) {
            MEMORYSTATUSEX memory{};
            memory.dwLength=sizeof(memory);
            if (!GlobalMemoryStatusEx(&memory) || memory.ullAvailPhys<bytes+(2ull<<30)) return;
            if (hipHostMalloc(&backing.pinned_buf,bytes,hipHostMallocDefault)!=hipSuccess) {
                (void)hipGetLastError();
                backing.pinned_buf=nullptr;
                return;
            }
            backing.total_bytes=bytes;
            PERIGEE_HIP_CHECK(hipMemcpyAsync(backing.pinned_buf,weights,bytes,hipMemcpyDeviceToHost,stream));
        }
        device=weights;
        host=backing.pinned_buf;
        size=std::min(backing.total_bytes,size_t(prefill_backup(total)));
    }

    void restore() {
        if (size) {
            PERIGEE_HIP_CHECK(hipMemcpyAsync(device,host,size,hipMemcpyHostToDevice,stream));
            size=0;
        }
    }
    ~PrefillScratch() { restore(); }
};

// The loading thread allocates tensors and queues file slices. A reader
// fills one pinned page while earlier pages are in the HIP stream.
// Device transfers and repacks stay on the loading thread and stream.
struct StagingRepacker {
    static constexpr size_t STAGE_BYTES=8ULL<<20;
    static constexpr int pages=10;
    GgufReaders readers;
    BlockQ4K* d_stage=nullptr;
    hipStream_t stream=nullptr;
    uint8_t* host=nullptr;
    enum Phase : int { Ready, Read, Stop };
    struct Page {
        std::atomic<int> phase{Ready};
        hipEvent_t done=nullptr;
        bool submitted=false;
        const GgufFile* file=nullptr;
        const uint8_t* src=nullptr;
        uint8_t* dst=nullptr;
        size_t size=0;
        Q4KTile* tiles=nullptr;
        int rows=0,cols=0;
        void signal(Phase next) {
            phase.store(next,std::memory_order_release);
            phase.notify_one();
        }
    };
    Page slot[pages];
    std::thread worker;
    int first=0,queued=0;

    void read(int i) {
        const auto& p=slot[i];
        readers.copy(*p.file,host+i*STAGE_BYTES,p.src,p.size);
    }
    void init(hipStream_t s) {
        stream=s;
        PERIGEE_HIP_CHECK(hipMalloc(&d_stage,STAGE_BYTES));
        if (hipHostMalloc(&host,pages*STAGE_BYTES,hipHostMallocDefault)!=hipSuccess) {
            (void)hipGetLastError();
            host=nullptr;
            return;
        }
        for (auto& p:slot)
            PERIGEE_HIP_CHECK(hipEventCreateWithFlags(&p.done,hipEventDisableTiming));
        try {
            worker=std::thread([this] {
                for(int i=0;;i=(i+1)%pages) {
                    auto& p=slot[i];
                    p.phase.wait(Ready,std::memory_order_acquire);
                    if(p.phase.load(std::memory_order_acquire)==Stop) return;
                    read(i);
                    p.signal(Ready);
                }
            });
        } catch(const std::system_error&) {
            // Fall back to caller-thread reads with the same page guards.
        }
    }
    void submit() {
        auto& p=slot[first];
        p.phase.wait(Read,std::memory_order_acquire);
        PERIGEE_HIP_CHECK(hipMemcpyAsync(p.dst,host+first*STAGE_BYTES,p.size,hipMemcpyHostToDevice,stream));
        PERIGEE_HIP_CHECK(hipEventRecord(p.done,stream));
        p.submitted=true;
        if (p.tiles) launch_repack_q4k(d_stage,p.tiles,p.rows,p.cols,stream);
        first=(first+1)%pages;
        --queued;
    }
    // Drain all CPU references before rebinding or closing a file.
    void finish() {
        while (queued) submit();
    }
    void destroy() {
        finish();
        if (worker.joinable()) {
            slot[first].signal(Stop);
            worker.join();
        }
        PERIGEE_HIP_CHECK(hipStreamSynchronize(stream));
        for (auto& p:slot) {
            if (p.done) { PERIGEE_HIP_CHECK(hipEventDestroy(p.done)); p.done=nullptr; }
        }
        if (host) { PERIGEE_HIP_CHECK(hipHostFree(host)); host=nullptr; }
        if (d_stage) { PERIGEE_HIP_CHECK(hipFree(d_stage)); d_stage=nullptr; }
    }
    ~StagingRepacker() { if (d_stage) destroy(); }

    void upload(const GgufFile& file,void* dst,const void* src,size_t bytes,
                Q4KTile* tiles=nullptr,int rows=0,int cols=0) {
        auto* output=static_cast<uint8_t*>(dst);
        auto* input=static_cast<const uint8_t*>(src);
        if (!host) {
            PERIGEE_HIP_CHECK(hipMemcpyAsync(output,input,bytes,hipMemcpyHostToDevice,stream));
            if (tiles) launch_repack_q4k(d_stage,tiles,rows,cols,stream);
            PERIGEE_HIP_CHECK(hipStreamSynchronize(stream));
            return;
        }
        while (bytes) {
            const size_t size=std::min(bytes,STAGE_BYTES);
            const int i=(first+queued)%pages;
            auto& p=slot[i];
            if (p.submitted) PERIGEE_HIP_CHECK(hipEventSynchronize(p.done));
            p.file=&file;
            p.src=input;
            p.dst=output;
            p.size=size;
            p.tiles=tiles;
            p.rows=rows;
            p.cols=cols;
            if (worker.joinable()) p.signal(Read);
            else read(i);
            // Leave half the pages available for DMA.
            if (++queued>=pages/2) submit();
            input+=size;
            output+=size;
            bytes-=size;
        }
    }

    // Repack raw host BlockQ4K [N, K/256] directly into device Q4KTile* d_dst (at tile offset `dst_tile_offset`).
    void upload_and_repack(const GgufFile& gf, const BlockQ4K* h_src, Q4KTile* d_dst, int N, int K, int dst_row_offset = 0) {
        int nb_k = K / 256;
        size_t row_bytes = (size_t)nb_k * sizeof(BlockQ4K);
        // Process in strips of multiples of 32 rows that fit in STAGE_BYTES
        int max_rows = (int)(STAGE_BYTES / row_bytes);
        max_rows = (max_rows / 32) * 32;
        if (max_rows < 32) max_rows = 32;

        for (int r0 = 0; r0 < N; r0 += max_rows) {
            int nr = std::min(max_rows, N - r0);
            size_t chunk_bytes = (size_t)nr * row_bytes;
            Q4KTile* tile_dst = d_dst + (size_t)((dst_row_offset + r0) / 32) * nb_k;
            upload(gf,d_stage,h_src+(size_t)r0*nb_k,chunk_bytes,tile_dst,nr,K);
        }
    }

    Q4KTile* alloc_and_repack(const GgufFile& gf, const std::string& name, int& out_K, int& out_N) {
        const auto& t = gf.require_tensor(name);
        out_K = (int)t.ne[0];
        out_N = (int)t.ne[1];
        size_t n_tiles = (size_t)((out_N + 31) / 32) * (out_K / 256);
        Q4KTile* d_ptr = nullptr;
        PERIGEE_HIP_CHECK(hipMalloc(&d_ptr, n_tiles * sizeof(Q4KTile)));
        upload_and_repack(gf, reinterpret_cast<const BlockQ4K*>(gf.tensor_data(t)), d_ptr, out_N, out_K, 0);
        return d_ptr;
    }

    // Concatenate multiple Q4_K tensors with identical K along N into ONE fused Q4KTile buffer!
    Q4KTile* alloc_and_repack_fused(const GgufFile& gf, const std::vector<std::string>& names, int expected_K) {
        int total_N = 0;
        for (const auto& nm : names) {
            const auto& t = gf.require_tensor(nm);
            if ((int)t.ne[0] != expected_K || ((int)t.ne[1] % 32) != 0) {
                fprintf(stderr, "Fused tensor %s dim mismatch: [%llu, %llu] expected K=%d\n",
                        nm.c_str(), (unsigned long long)t.ne[0], (unsigned long long)t.ne[1], expected_K);
                std::exit(1);
            }
            total_N += (int)t.ne[1];
        }
        size_t n_tiles = (size_t)(total_N / 32) * (expected_K / 256);
        Q4KTile* d_ptr = nullptr;
        PERIGEE_HIP_CHECK(hipMalloc(&d_ptr, n_tiles * sizeof(Q4KTile)));
        int row_off = 0;
        for (const auto& nm : names) {
            const auto& t = gf.require_tensor(nm);
            int nr = (int)t.ne[1];
            upload_and_repack(gf, reinterpret_cast<const BlockQ4K*>(gf.tensor_data(t)), d_ptr, nr, expected_K, row_off);
            row_off += nr;
        }
        return d_ptr;
    }

    float* upload_f32(const GgufFile& gf, const std::string& name) {
        const auto& t = gf.require_tensor(name);
        size_t bytes = t.n_bytes();
        float* d_ptr = nullptr;
        PERIGEE_HIP_CHECK(hipMalloc(&d_ptr, bytes));
        upload(gf, d_ptr, gf.tensor_data(t), bytes);
        return d_ptr;
    }

    uint16_t* upload_bf16(const GgufFile& gf, const std::string& name) {
        const auto& t = gf.require_tensor(name);
        size_t bytes = t.n_bytes();
        uint16_t* d_ptr = nullptr;
        PERIGEE_HIP_CHECK(hipMalloc(&d_ptr, bytes));
        upload(gf, d_ptr, gf.tensor_data(t), bytes);
        return d_ptr;
    }
};

// ============================================================================
// Muse-Glimmer 1.5 30B Target Model Weights & KV Cache
// ============================================================================
struct MuseLayerWeights {
    bool     is_swa         = true;
    Q4KTile* qkvg_w         = nullptr; // fused [6656, 8704] = Q(4096) | K(256) | V(256) | Gate(4096)
    Q4KTile* attn_o_w       = nullptr; // [4096, 6656]
    Q4KTile* ffn_gate_up_w  = nullptr; // fused [6656, 39936] = Gate(19968) | Up(19968)
    Q4KTile* ffn_down_w     = nullptr; // [19968, 6656]
    float*   attn_norm      = nullptr; // [6656]
    float*   post_attn_norm = nullptr; // [6656]
    float*   ffn_norm       = nullptr; // [6656]
    float*   post_ffw_norm  = nullptr; // [6656]
    float*   attn_q_norm    = nullptr; // [128]
    float*   attn_k_norm    = nullptr; // [128]

    // Separate FP16 K and V caches: [n_kv, cache_stride, 128] (or Q8_0 for full layers when --kv-q8)
    __half*   k_cache       = nullptr;
    __half*   v_cache       = nullptr;
    int       row_bytes     = 256;
    int       cache_stride  = 0;
    int       ring_cap      = 0;
};

// ============================================================================
// DFlash-2 2.8B Drafter Model Weights & KV Cache
// ============================================================================
struct DFlashLayerWeights {
    Q4KTile* qkv_w          = nullptr; // fused [6656, 6144] = Q(4096) | K(1024) | V(1024)
    Q4KTile* kv_inject_w    = nullptr; // view into qkv_w starting at row 4096! ZERO extra VRAM!
    Q4KTile* attn_o_w       = nullptr; // [4096, 6656]
    Q4KTile* ffn_gate_up_w  = nullptr; // fused [6656, 39936]
    Q4KTile* ffn_down_w     = nullptr; // [19968, 6656]
    float*   attn_norm      = nullptr;
    float*   ffn_norm       = nullptr;
    float*   attn_q_norm    = nullptr;
    float*   attn_k_norm    = nullptr;
    float*   attn_conv_base = nullptr; // [6656, 2, 2] F32
    uint16_t* attn_conv_proj= nullptr; // [6656, 1664] BF16
    float*   ffn_conv_base  = nullptr; // [6656, 2, 2] F32
    uint16_t* ffn_conv_proj = nullptr; // [6656, 1664] BF16

    __half*  k_cache        = nullptr; // [8, 2336, 128] FP16
    __half*  v_cache        = nullptr; // [8, 2336, 128] FP16
};

class PerigeeEngine {
public:
    // Muse-Glimmer 1.5 30B hyperparameters (loaded from GGUF)
    int   n_layers       = 52;
    int   n_embd         = 6656;
    int   n_ff           = 19968;
    int   n_heads        = 32;
    int   n_kv_heads     = 2;
    int   head_dim       = 128;
    int   n_vocab        = 202048;
    int   swa_window     = 2048;
    int   swa_ring_cap   = 2560;
    static constexpr int verifier_rows=512;
    static constexpr int logits_rows=64;
    int   swa_tail_cap   = verifier_rows;   // uncommitted speculative tail slots
    int   swa_stride     = swa_ring_cap + swa_tail_cap;
    int   max_ctx        = 32768;
    int   prefill_chunk  = 512;

    // Before --plan, size the same sliding ring load() will allocate.
    bool set_prefill_chunk(int rows) {
        if (!valid_prefill_chunk(rows)) return false;
        prefill_chunk=rows;
        swa_ring_cap=swa_window+rows;
        swa_stride=swa_ring_cap+swa_tail_cap;
        return true;
    }
    float rms_eps        = 1e-5f;
    float post_norm_eps  = 1e-8f;
    float rope_theta     = 500000.0f;
    float logit_scale    = 0.1961161345243454f;
    float logit_softcap  = 20.0f;

    // DFlash-2 hyperparameters (loaded from draft GGUF)
    bool  has_dflash          = false;
    int   df_layers           = 5;
    int   df_kv_heads         = 8;
    int   df_block_size       = 16;
    int   df_selector_rank    = 256;
    int   df_selector_top_k   = 16;
    int   df_swa_window       = 2048;
    int32_t df_mask_token_id  = 201818;
    int   df_target_layers[5] = {2, 14, 26, 38, 50};

    // Runtime state
    BpeTokenizer tokenizer;
    DecimalPieces digits;
    int  kv_len          = 0; // committed target KV length
    int  df_kv_len       = 0; // committed DFlash KV length
    int  swa_floor       = 0; // oldest resident position, survives repeated rollbacks
    bool use_hip_graph   = true;
    using CacheFormat = perigee::CacheFormat;
    static_assert(sizeof(KvQ4Slot)==cache_row_bytes(CacheFormat::Q4) &&
                  sizeof(KvQ6Slot)==cache_row_bytes(CacheFormat::Q6) &&
                  sizeof(KvQ8Slot)==cache_row_bytes(CacheFormat::Q8));
    CacheFormat cache_format = CacheFormat::Fp16;
    bool host_embeddings = false;
    int full_row_bytes() const { return cache_row_bytes(cache_format); }
    const char* kv_name() const { return cache_name(cache_format); }
    std::string load_error;
    double loaded_vram_mib = 0.0;
    std::string gpu_name = "AMD Radeon RX 7900 XTX";

    std::vector<int32_t> committed_tokens; // exact committed tokens [0 .. kv_len)
    KvSnapshotPool kv_pool;
    KvSnapshot warm_header_;
    int rewind_slots = RewindIndex::default_slots;
    StepCosts step_costs;
    std::unordered_map<std::string, ProjectIndex> project_indexes;

    PerigeeEngine() = default;
    ~PerigeeEngine() { destroy(); }

    bool load(const std::string& target_gguf, const std::string& draft_gguf = "", int ctx_len = 32768,
              std::function<void(double, const std::string&)> on_progress = nullptr,
              BatchLayout batch = {}, int feature_layers=0) {
        if (feature_layers && (feature_layers<4 || feature_layers>52 || feature_layers%4 ||
            !draft_gguf.empty() || !batch.width || cache_format!=CacheFormat::Fp16)) {
            load_error="A classifier requires whole layer groups in a target-only FP16 batch";
            return false;
        }
        features_only_=feature_layers!=0;
        max_ctx = ctx_len;
        auto report = [&](double p, const std::string& msg) {
            if (on_progress) on_progress(p, msg);
        };
        report(0.05, "Opening Muse-Glimmer-1.5 GGUF...");

        GgufFile gf,df;
        auto metadata=[&] {
            if (!gf.open(target_gguf,true)) {
                fprintf(stderr,"PerigeeEngine: failed to open %s\n",target_gguf.c_str());
                return false;
            }
            if (!check_muse_layout(gf,false,max_ctx) || !tokenizer.load(gf)) return false;
            digits.load(tokenizer);
            return draft_gguf.empty() ||
                   (df.open(draft_gguf,false) && check_muse_layout(df,true,max_ctx));
        };
        // The first HIP stream can take seconds on Windows. Parse the two
        // files and index the vocabulary while HIP starts. All HIP calls
        // and callbacks remain on the caller's thread.
        bool valid=false;
        std::exception_ptr failure;
        std::thread reader;
        try {
            reader=std::thread([&] {
                try { valid=metadata(); }
                catch (...) { failure=std::current_exception(); }
            });
        } catch (const std::system_error&) {
            valid=metadata();
        }
        hipDeviceProp_t prop{};
        if (hipGetDeviceProperties(&prop,0)==hipSuccess) gpu_name=prop.name;
        PERIGEE_HIP_CHECK(hipStreamCreate(&stream_));
        // Report the time after HIP initialization, as in earlier builds.
        auto t0=std::chrono::steady_clock::now();
        if (reader.joinable()) reader.join();
        if (failure) std::rethrow_exception(failure);
        if (!valid) return false;
        report(0.10, "Repacking Muse-Glimmer-1.5 Q4_K weights...");

        n_layers      = (int)gf.get_u32("muse-glimmer.block_count", 52);
        if (features_only_) n_layers=feature_layers;
        n_embd        = (int)gf.get_u32("muse-glimmer.embedding_length", 6656);
        n_ff          = (int)gf.get_u32("muse-glimmer.feed_forward_length", 19968);
        n_heads       = (int)gf.get_u32("muse-glimmer.attention.head_count", 32);
        n_kv_heads    = (int)gf.get_u32("muse-glimmer.attention.head_count_kv", 2);
        head_dim      = (int)gf.get_u32("muse-glimmer.attention.key_length", 128);
        n_vocab       = (int)gf.get_u32("muse-glimmer.vocab_size", 202048);
        swa_window    = (int)gf.get_u32("muse-glimmer.attention.sliding_window", 2048);
        rms_eps       = gf.get_f32("muse-glimmer.attention.layer_norm_rms_epsilon", 1e-5f);
        rope_theta    = gf.get_f32("muse-glimmer.rope.freq_base", 500000.0f);
        logit_scale   = gf.get_f32("muse-glimmer.logit_scale", 0.1961161345243454f);
        logit_softcap = gf.get_f32("muse-glimmer.final_logit_softcapping", 20.0f);

        // The entire chunk writes KV before the earliest query reads it.
        swa_ring_cap = swa_window + prefill_chunk;
        if (batch.width && ((!draft_gguf.empty() && batch.width>8) || batch.width<1 ||
            batch.width>BatchStep::capacity || batch.local_rows<batch.width ||
            batch.local_rows>swa_ring_cap*batch.width || batch.full_rows<batch.width ||
            batch.full_rows>batch.width*max_ctx)) {
            load_error="Invalid batch layout";
            return false;
        }
        batch_layout_=batch;
        swa_stride = swa_ring_cap+swa_tail_cap+batch.local_rows;
        const int full_stride = batch.width ? std::max(batch.full_rows,max_ctx) : max_ctx;
        std::vector<bool> swa_pattern(n_layers, true);
        if (gf.has_kv("muse-glimmer.attention.sliding_window_pattern")) {
            swa_pattern = gf.kv("muse-glimmer.attention.sliding_window_pattern").arr_bool;
        } else {
            for (int i = 0; i < n_layers; ++i) swa_pattern[i] = ((i % 4) != 3);
        }

        kv_pool.target_id = gf.file_id();
        kv_pool.draft_id = draft_gguf.empty() ? ModelFileId{} : df.file_id();
        ContextPlan plan(gf, draft_gguf.empty() ? nullptr : &df, full_stride,
                         cache_format, host_embeddings, swa_stride,batch.width,feature_layers,prefill_chunk);
        size_t initial_free = 0, initial_total = 0;
        PERIGEE_HIP_CHECK(hipMemGetInfo(&initial_free,&initial_total));
        if (plan.device_bytes() > initial_free) {
            load_error = "Need about " + std::to_string(plan.device_bytes()/ContextPlan::MiB)
                + " MiB for " + kv_name() + " at context " + std::to_string(max_ctx)
                + ", HIP reports " + std::to_string(initial_free/ContextPlan::MiB)
                + " MiB free. Try a smaller context, --kv-q4, --host-embeddings or --no-draft.";
            fprintf(stderr,"Perigee: %s\n",load_error.c_str());
            return false;
        }
        // WDDM may evict allocations even when HIP reports enough free space.
        if (plan.device_bytes() + 2048 * ContextPlan::MiB > initial_free)
            fprintf(stderr,"Perigee: less than 2 GiB headroom. Watch for shared-memory spill.\n");

        StagingRepacker repacker;
        repacker.init(stream_);
        if (repacker.host) repacker.readers.bind(gf);

        auto mapped_table = [](const GgufFile& file,const GgufTensorInfo& tensor,
                               auto*& host,auto*& device) {
            PERIGEE_HIP_CHECK(hipHostMalloc(&host,tensor.n_bytes(),hipHostMallocMapped));
            file.read_into(host,file.tensor_data(tensor),tensor.n_bytes());
            PERIGEE_HIP_CHECK(hipHostGetDevicePointer(reinterpret_cast<void**>(&device),host,0));
        };

        // 1. Upload raw token_embd (BlockQ4K, 756.5 MB)
        {
            const auto& te = gf.require_tensor("token_embd.weight");
            // The gather reads 3744 bytes per token. Leave this sparse table
            // in page-locked memory when the full KV cache needs the VRAM.
            if (host_embeddings) {
                mapped_table(gf,te,h_tok_embd_,d_tok_embd_);
            } else {
                PERIGEE_HIP_CHECK(hipMalloc(&d_tok_embd_, te.n_bytes()));
                repacker.upload(gf, d_tok_embd_, gf.tensor_data(te), te.n_bytes());
            }
        }

        // 2. Upload & repack lm_head (output.weight -> Q4K_N32_K256, 756.5 MB)
        {
            int k_tmp = 0, n_tmp = 0;
            if (!features_only_) d_lm_head_ = repacker.alloc_and_repack(gf, "output.weight", k_tmp, n_tmp);
            d_output_norm_ = repacker.upload_f32(gf, "output_norm.weight");
        }

        // 3. Upload & repack all 52 layers with fused Q+K+V+Gate and FFN Gate+Up!
        layers_.resize(n_layers);
        std::vector<__half*> swa_k_ptrs, swa_v_ptrs;
        for (int il = 0; il < n_layers; ++il) {
            auto& L = layers_[il];
            L.is_swa = swa_pattern[il];
            std::string p = "blk." + std::to_string(il) + ".";

            L.qkvg_w = repacker.alloc_and_repack_fused(gf, {
                p + "attn_q.weight", p + "attn_k.weight", p + "attn_v.weight", p + "attn_gate.weight"
            }, n_embd);

            int k_tmp = 0, n_tmp = 0;
            L.attn_o_w = repacker.alloc_and_repack(gf, p + "attn_output.weight", k_tmp, n_tmp);
            L.ffn_gate_up_w = repacker.alloc_and_repack_fused(gf, {
                p + "ffn_gate.weight", p + "ffn_up.weight"
            }, n_embd);
            L.ffn_down_w = repacker.alloc_and_repack(gf, p + "ffn_down.weight", k_tmp, n_tmp);

            L.attn_norm      = repacker.upload_f32(gf, p + "attn_norm.weight");
            L.post_attn_norm = repacker.upload_f32(gf, p + "post_attention_norm.weight");
            L.ffn_norm       = repacker.upload_f32(gf, p + "ffn_norm.weight");
            L.post_ffw_norm  = repacker.upload_f32(gf, p + "post_ffw_norm.weight");
            L.attn_q_norm    = repacker.upload_f32(gf, p + "attn_q_norm.weight");
            L.attn_k_norm    = repacker.upload_f32(gf, p + "attn_k_norm.weight");

            // Allocate KV cache for this layer (FP16 for SWA, FP16 or Q8_0 for Full layers!)
            L.ring_cap     = L.is_swa ? swa_ring_cap : 0;
            L.cache_stride = L.is_swa ? swa_stride : full_stride;
            L.row_bytes = L.is_swa ? int(head_dim * sizeof(__half)) : full_row_bytes();
            size_t kv_bytes = (size_t)n_kv_heads * L.cache_stride * L.row_bytes;
            PERIGEE_HIP_CHECK(hipMalloc(&L.k_cache, kv_bytes));
            PERIGEE_HIP_CHECK(hipMalloc(&L.v_cache, kv_bytes));
            if (L.is_swa) {
                swa_k_ptrs.push_back(L.k_cache);
                swa_v_ptrs.push_back(L.v_cache);
            }
            if ((il + 1) % 13 == 0 || il+1==n_layers) {
                report(0.15 + 0.65 * double(il + 1) / n_layers,
                       "Repacking Muse-Glimmer-1.5 layer " + std::to_string(il + 1) + "/" + std::to_string(n_layers) + "...");
            }
        }
        std::vector<CacheRows> rows;
        for (auto& L : layers_) {
            rows.push_back({reinterpret_cast<uint8_t*>(L.k_cache),
                            reinterpret_cast<uint8_t*>(L.v_cache),
                            L.row_bytes,L.cache_stride,L.ring_cap});
        }
        PERIGEE_HIP_CHECK(hipMalloc(&d_cache_rows_, rows.size() * sizeof(CacheRows)));
        PERIGEE_HIP_CHECK(hipMemcpy(d_cache_rows_, rows.data(), rows.size() * sizeof(CacheRows), hipMemcpyHostToDevice));
        n_swa_layers_ = (int)swa_k_ptrs.size();
        PERIGEE_HIP_CHECK(hipMalloc(&d_swa_k_ptrs_, swa_k_ptrs.size() * sizeof(__half*)));
        PERIGEE_HIP_CHECK(hipMalloc(&d_swa_v_ptrs_, swa_v_ptrs.size() * sizeof(__half*)));
        PERIGEE_HIP_CHECK(hipMemcpy(d_swa_k_ptrs_, swa_k_ptrs.data(), swa_k_ptrs.size() * sizeof(__half*), hipMemcpyHostToDevice));
        PERIGEE_HIP_CHECK(hipMemcpy(d_swa_v_ptrs_, swa_v_ptrs.data(), swa_v_ptrs.size() * sizeof(__half*), hipMemcpyHostToDevice));

        repacker.finish();
        gf.close();

        // 4. Optional: Load DFlash-2 2.8B drafter!
        if (!draft_gguf.empty()) {
            if (repacker.host) repacker.readers.bind(df);
            report(0.84, "Repacking DFlash-2 2.8B drafter weights...");
            has_dflash        = true;
            df_layers         = (int)df.get_u32("dflash.block_count", 5);
            df_kv_heads       = (int)df.get_u32("dflash.attention.head_count_kv", 8);
            df_block_size     = (int)df.get_u32("dflash.block_size", 16);
            df_selector_rank  = (int)df.get_u32("dflash.selector_rank", 256);
            df_selector_top_k = (int)df.get_u32("dflash.selector_top_k", 16);
            df_swa_window     = (int)df.get_u32("dflash.attention.sliding_window", 2048);
            df_mask_token_id  = df.get_i32("tokenizer.ggml.mask_token_id", 201818);
            tokenizer.mask_id = df_mask_token_id;
            if (df.has_kv("dflash.target_layers")) {
                const auto& tl = df.kv("dflash.target_layers");
                for (int i = 0; i < 5; ++i) {
                    if (!tl.arr_u64.empty() && i < (int)tl.arr_u64.size()) df_target_layers[i] = (int)tl.arr_u64[i];
                    else if (!tl.arr_i64.empty() && i < (int)tl.arr_i64.size()) df_target_layers[i] = (int)tl.arr_i64[i];
                }
            }

            int k_tmp = 0, n_tmp = 0;
            d_df_fc_w_        = repacker.alloc_and_repack(df, "fc.weight", k_tmp, n_tmp);
            d_df_enc_norm_    = repacker.upload_f32(df, "enc.output_norm.weight");
            d_df_out_norm_    = repacker.upload_f32(df, "output_norm.weight");
            d_df_sel_hidden_  = repacker.upload_bf16(df, "selector_hidden.weight");
            if (host_embeddings) {
                mapped_table(df,df.require_tensor("selector_predecessor.weight"),h_sel_prev_,d_df_sel_prev_);
                mapped_table(df,df.require_tensor("selector_successor.weight"),h_sel_next_,d_df_sel_next_);
            } else {
                d_df_sel_prev_ = repacker.upload_bf16(df,"selector_predecessor.weight");
                d_df_sel_next_ = repacker.upload_bf16(df,"selector_successor.weight");
            }

            df_layer_w_.resize(df_layers);
            for (int il = 0; il < df_layers; ++il) {
                auto& DL = df_layer_w_[il];
                std::string p = "blk." + std::to_string(il) + ".";
                DL.qkv_w = repacker.alloc_and_repack_fused(df, {
                    p + "attn_q.weight", p + "attn_k.weight", p + "attn_v.weight"
                }, n_embd);
                // Pointer into K+V portion of qkv_w (rows 4096..6143 = 128 Q4KTile offset!) -> ZERO extra VRAM!
                DL.kv_inject_w    = DL.qkv_w + (size_t)(4096 / 32) * (n_embd / 256);
                DL.attn_o_w       = repacker.alloc_and_repack(df, p + "attn_output.weight", k_tmp, n_tmp);
                DL.ffn_gate_up_w  = repacker.alloc_and_repack_fused(df, {
                    p + "ffn_gate.weight", p + "ffn_up.weight"
                }, n_embd);
                DL.ffn_down_w     = repacker.alloc_and_repack(df, p + "ffn_down.weight", k_tmp, n_tmp);
                DL.attn_norm      = repacker.upload_f32(df, p + "attn_norm.weight");
                DL.ffn_norm       = repacker.upload_f32(df, p + "ffn_norm.weight");
                DL.attn_q_norm    = repacker.upload_f32(df, p + "attn_q_norm.weight");
                DL.attn_k_norm    = repacker.upload_f32(df, p + "attn_k_norm.weight");
                DL.attn_conv_base = repacker.upload_f32(df, p + "attn_conv_base");
                DL.attn_conv_proj = repacker.upload_bf16(df, p + "attn_conv_proj.weight");
                DL.ffn_conv_base  = repacker.upload_f32(df, p + "ffn_conv_base");
                DL.ffn_conv_proj  = repacker.upload_bf16(df, p + "ffn_conv_proj.weight");

                size_t dkv_bytes = (size_t)df_kv_heads * swa_stride * head_dim * sizeof(__half);
                PERIGEE_HIP_CHECK(hipMalloc(&DL.k_cache, dkv_bytes));
                PERIGEE_HIP_CHECK(hipMalloc(&DL.v_cache, dkv_bytes));
            }
            repacker.finish();
            df.close();
        }

        repacker.destroy();

        std::vector<__half*> rings;
        auto append_heads = [&](auto& layer, int heads, int stride) {
            for (int h=0; h<heads; ++h) {
                rings.push_back(layer.k_cache + (size_t)h * stride * head_dim);
                rings.push_back(layer.v_cache + (size_t)h * stride * head_dim);
            }
        };
        for (auto& layer : layers_) if (layer.is_swa) append_heads(layer,n_kv_heads,swa_stride);
        for (auto& layer : df_layer_w_) append_heads(layer,df_kv_heads,swa_stride);
        ring_rows_ = (int)rings.size();
        ring_addresses_ = rings;
        PERIGEE_HIP_CHECK(hipMalloc(&d_ring_rows_, rings.size()*sizeof(__half*)));
        PERIGEE_HIP_CHECK(hipMemcpy(d_ring_rows_, rings.data(), rings.size()*sizeof(__half*),hipMemcpyHostToDevice));

        // 5. Allocate reusable activation and scratch workspace for the selected chunk.
        alloc_workspace();

        auto t1 = std::chrono::steady_clock::now();
        double load_s = std::chrono::duration<double>(t1 - t0).count();
        size_t free_b = 0, total_b = 0;
        PERIGEE_HIP_CHECK(hipMemGetInfo(&free_b, &total_b));
        double used_mib = (total_b - free_b) / (1024.0 * 1024.0);
        loaded_vram_mib = initial_free > free_b ? (initial_free - free_b) / 1048576.0 : 0.0;
        report(0.95, "Model loaded");
        if (features_only_) fprintf(stderr,"Perigee classifier using the first %d of 52 layers\n",n_layers);
        fprintf(stderr, "Perigee-HIP loaded Muse 30B%s (ctx=%d, kv=%s) in %.2f s | device-wide HIP memory used: %.1f / %.1f MiB (%.1f MiB free)\n",
                has_dflash ? " + DFlash-2 2.8B" : "", max_ctx, kv_name(),
                load_s, used_mib, total_b / (1024.0 * 1024.0), free_b / (1024.0 * 1024.0));
        return true;
    }

    void reset_kv() {
        rewind_.trim(0);
        kv_len    = 0;
        df_kv_len = 0;
        swa_floor = 0;
        committed_tokens.clear();
        turn_len_ = 0;
        turn_saved_ = false;
    }

    // Delay any checkpoint until a write would destroy the previous turn's
    // working window. Full-attention KV is append-only during generation.
    void protect_turn(int writing) {
        if (!turn_len_ || turn_saved_) return;
        int first = std::max(0,turn_len_ - swa_window - 32);
        if (kv_len + writing <= first + swa_ring_cap) return;
        if (!d_turn_) {
            const size_t bytes = (size_t)ring_rows_ * swa_ring_cap * head_dim * sizeof(__half);
            if (hipMalloc(&d_turn_,bytes) != hipSuccess) {
                // Optional optimization. Without a backup, prepare_prefix
                // still checks the high-water mark before allowing reuse.
                (void)hipGetLastError();
                d_turn_ = nullptr;
                turn_len_ = 0;
                return;
            }
        }
        turn_floor_ = swa_floor;
        turn_vectors_ = std::min(turn_len_,swa_ring_cap) * head_dim / 8;
        kernel_turn_rings<false><<<dim3((turn_vectors_+255)/256,ring_rows_),256,0,stream_>>>(
            d_ring_rows_,d_turn_,turn_vectors_);
        turn_saved_ = true;
    }

    bool valid_prefix(int shared) const {
        return shared > 0 && shared <= kv_len && (!has_dflash || shared <= df_kv_len) &&
               (swa_floor == 0 || shared >= swa_floor + swa_window);
    }

    // Host frames hold just the sliding-window rows. Full-attention KV
    // for this lineage stays on the card. Each frame costs at most 147.5
    // MiB including the draft rings, even at a million tokens.
    size_t rewind_bytes() const {
        size_t total = 0;
        for (const auto& frame : rewind_frames_) total += frame.total_bytes;
        return total;
    }

    void save_rewind() {
        if (!valid_prefix(kv_len)) return;
        const int slot = rewind_.select(kv_len,rewind_slots);
        if (slot < 0) return;
        KvSnapshot& frame = rewind_frames_[slot];
        const size_t capacity = (size_t)head_dim * sizeof(__half) * swa_ring_cap * ring_rows_;
        if (!frame.pinned_buf) {
            MEMORYSTATUSEX memory{};
            memory.dwLength = sizeof(memory);
            if (!GlobalMemoryStatusEx(&memory) ||
                memory.ullAvailPhys < capacity + (2ull<<30)) return;
            if (hipHostMalloc(&frame.pinned_buf,capacity,hipHostMallocDefault) != hipSuccess) {
                (void)hipGetLastError();
                frame.pinned_buf = nullptr;
                return;
            }
            frame.total_bytes = capacity;
        }
        const size_t bytes = (size_t)head_dim * sizeof(__half) * std::min(kv_len,swa_ring_cap);
        for (int i=0; i<ring_rows_; ++i)
            PERIGEE_HIP_CHECK(hipMemcpyAsync(frame.pinned_buf + i*bytes,ring_addresses_[i],
                                            bytes,hipMemcpyDeviceToHost,stream_));
        frame.swa_floor = swa_floor;
        rewind_.position[slot] = kv_len;
        // The normal end-of-chunk barrier covers the transfers, too.
    }

    int load_rewind(int slot) {
        const KvSnapshot& frame = rewind_frames_[slot];
        const int at = rewind_.position[slot];
        const size_t bytes = (size_t)head_dim * sizeof(__half) * std::min(at,swa_ring_cap);
        for (int i=0; i<ring_rows_; ++i)
            PERIGEE_HIP_CHECK(hipMemcpyAsync(ring_addresses_[i],frame.pinned_buf + i*bytes,
                                            bytes,hipMemcpyHostToDevice,stream_));
        PERIGEE_HIP_CHECK(hipStreamSynchronize(stream_));
        swa_floor = frame.swa_floor;
        return at;
    }

    // Save current live GPU KV cache (+ DFlash-2 KV + committed tokens) into Pinned Host RAM Pool (+ optional NVMe .pkv)
    double save_snapshot(const std::string& slot, bool write_disk = false, bool prompt_only = false,
                         KvSnapshot* private_copy = nullptr) {
        auto t0 = std::chrono::steady_clock::now();
        if (slot.empty() || kv_len <= 0 || committed_tokens.size() != (size_t)kv_len ||
            (write_disk && kv_pool.disk_dir.empty())) return -1.0;
        KvSnapshot snap;
        snap.slot = slot;
        // A rendered reply need not round-trip through tokenization. Keep
        // the question boundary on a session change. Long generations may
        // already have rolled the live local-attention rings past it.
        const bool at_turn = prompt_only && turn_len_ > 0 && turn_len_ <= kv_len &&
            (!has_dflash || df_kv_len >= turn_len_) && (turn_saved_ || valid_prefix(turn_len_));
        const bool from_backup = at_turn && turn_saved_;
        snap.kv_len = at_turn ? turn_len_ : kv_len;
        snap.tokens.assign(committed_tokens.begin(),committed_tokens.begin()+snap.kv_len);
        snap.df_kv_len = std::min(df_kv_len,snap.kv_len);
        snap.swa_floor = from_backup ? turn_floor_ : swa_floor;
        snap.swa_stored = std::min(snap.kv_len,swa_ring_cap);
        snap.df_swa_stored = has_dflash ? std::min(snap.df_kv_len,swa_ring_cap) : 0;
        if (at_turn) snap.turn_logits.resize(n_vocab);
        snap.full_row_bytes = full_row_bytes();
        snap.swa_row_bytes  = (size_t)head_dim * sizeof(__half);

        size_t total = 0;
        for (const auto& L : layers_) {
            size_t rows = L.is_swa ? (size_t)snap.swa_stored : (size_t)snap.kv_len;
            size_t rbytes = L.is_swa ? snap.swa_row_bytes : snap.full_row_bytes;
            total += 2ULL * (size_t)n_kv_heads * rows * rbytes;
        }
        if (has_dflash) {
            total += (size_t)df_layers * 2ULL * (size_t)df_kv_heads * (size_t)snap.df_swa_stored * snap.swa_row_bytes;
        }
        snap.total_bytes = total;
        if (snap.ram_bytes() > kv_pool.max_ram_bytes ||
            (write_disk && !kv_pool.allow_disk_save(snap))) return -1.0;
        if (total > 0) {
            // Do not consume the old RAM slot before a fallible disk write.
            if (!write_disk && !private_copy) snap.pinned_buf = kv_pool.take_reusable_buf(slot, total);
            if (!snap.pinned_buf) {
                // Pinning a very large prompt must not exhaust system RAM.
                MEMORYSTATUSEX memory{};
                memory.dwLength = sizeof(memory);
                if (!GlobalMemoryStatusEx(&memory) ||
                    memory.ullAvailPhys < total + (2ull<<30)) return -1.0;
                if (hipHostMalloc(&snap.pinned_buf,total,hipHostMallocDefault) != hipSuccess) {
                    (void)hipGetLastError();
                    return -1.0;
                }
            }
            uint8_t* dst = snap.pinned_buf;
            int ring = 0;
            auto copy_rings = [&](int count, int stored) {
                const size_t cbytes = (size_t)stored * snap.swa_row_bytes;
                for (int i=0; i<count; ++i, ++ring) {
                    const void* src = from_backup
                        ? static_cast<const void*>(d_turn_ + (size_t)ring*turn_vectors_)
                        : static_cast<const void*>(ring_addresses_[ring]);
                    PERIGEE_HIP_CHECK(hipMemcpyAsync(dst,src,cbytes,hipMemcpyDeviceToHost,stream_));
                    dst += cbytes;
                }
            };
            for (const auto& L : layers_) {
                if (L.is_swa) {
                    copy_rings(2*n_kv_heads,snap.swa_stored);
                } else {
                    size_t cbytes = (size_t)snap.kv_len * snap.full_row_bytes;
                    if (cbytes > 0) {
                        for (int h = 0; h < n_kv_heads; ++h) {
                            const size_t off = (size_t)h * L.cache_stride * L.row_bytes;
                            const auto* ks = reinterpret_cast<const uint8_t*>(L.k_cache) + off;
                            const auto* vs = reinterpret_cast<const uint8_t*>(L.v_cache) + off;
                            PERIGEE_HIP_CHECK(hipMemcpyAsync(dst, ks, cbytes, hipMemcpyDeviceToHost, stream_)); dst += cbytes;
                            PERIGEE_HIP_CHECK(hipMemcpyAsync(dst, vs, cbytes, hipMemcpyDeviceToHost, stream_)); dst += cbytes;
                        }
                    }
                }
            }
            if (snap.df_swa_stored > 0)
                copy_rings(2*df_layers*df_kv_heads,snap.df_swa_stored);
            if (at_turn)
                PERIGEE_HIP_CHECK(hipMemcpyAsync(snap.turn_logits.data(),d_turn_logits_,
                                                n_vocab*sizeof(float),hipMemcpyDeviceToHost,stream_));
            PERIGEE_HIP_CHECK(hipStreamSynchronize(stream_));
        }

        if (write_disk && !kv_pool.disk_dir.empty()) {
            if (!kv_pool.write_disk(snap, swa_ring_cap, has_dflash)) return -1.0;
        }
        if (private_copy) *private_copy = std::move(snap);
        else kv_pool.put(std::move(snap));
        auto t1 = std::chrono::steady_clock::now();
        return std::chrono::duration<double, std::milli>(t1 - t0).count();
    }

    // Persist an inactive slot without touching the live GPU conversation.
    double persist_snapshot(const std::string& slot) {
        auto start = std::chrono::steady_clock::now();
        const auto* snap = kv_pool.find(slot);
        if (!snap || !kv_pool.write_disk(*snap,swa_ring_cap,has_dflash)) return -1.0;
        return std::chrono::duration<double,std::milli>(
            std::chrono::steady_clock::now()-start).count();
    }

    double restore_snapshot(const std::string& slot, bool want_turn = true, const KvSnapshot* private_copy = nullptr,
                            const SectionPlan* sections = nullptr) {
        auto t0 = std::chrono::steady_clock::now();
        const KvSnapshot* snap = private_copy ? private_copy : kv_pool.find(slot);
        if (!snap && !kv_pool.disk_dir.empty()) {
            KvSnapshot loaded;
            if (kv_pool.load_disk(slot, loaded, swa_ring_cap, max_ctx, has_dflash, full_row_bytes(), n_vocab)) {
                kv_pool.put(std::move(loaded));
                snap = kv_pool.find(slot);
            }
        }
        if (!snap || snap->full_row_bytes != full_row_bytes() || snap->kv_len > max_ctx) return -1.0;

        const bool at_turn = want_turn && snap->turn_logits.size() == (size_t)n_vocab;
        if (snap->total_bytes > 0 && snap->pinned_buf) {
            if (at_turn)
                PERIGEE_HIP_CHECK(hipMemcpyAsync(d_turn_logits_,snap->turn_logits.data(),
                                                n_vocab*sizeof(float),hipMemcpyHostToDevice,stream_));
            const uint8_t* src = snap->pinned_buf;
            auto copy=[&](uint8_t* dst,size_t bytes,bool ring) {
                if(!sections || (ring && sections->keep_rings)) {
                    PERIGEE_HIP_CHECK(hipMemcpyAsync(dst,src,bytes,hipMemcpyHostToDevice,stream_));
                } else if(!ring) {
                    const size_t row=snap->full_row_bytes;
                    for(auto c:sections->copies) {
                        PERIGEE_HIP_CHECK(hipMemcpyAsync(dst+row*c.begin,src+row*c.source,
                                                        row*c.count,hipMemcpyHostToDevice,stream_));
                    }
                }
                src+=bytes;
            };
            for (auto& L : layers_) {
                if (L.is_swa) {
                    size_t cbytes = (size_t)snap->swa_stored * snap->swa_row_bytes;
                    if (cbytes > 0) {
                        for (int h = 0; h < n_kv_heads; ++h) {
                            uint8_t* kd = reinterpret_cast<uint8_t*>(L.k_cache + (size_t)h * L.cache_stride * head_dim);
                            uint8_t* vd = reinterpret_cast<uint8_t*>(L.v_cache + (size_t)h * L.cache_stride * head_dim);
                            copy(kd,cbytes,true);
                            copy(vd,cbytes,true);
                        }
                    }
                } else {
                    size_t cbytes = (size_t)snap->kv_len * snap->full_row_bytes;
                    if (cbytes > 0) {
                        for (int h = 0; h < n_kv_heads; ++h) {
                            const size_t off = (size_t)h * L.cache_stride * L.row_bytes;
                            auto* kd = reinterpret_cast<uint8_t*>(L.k_cache) + off;
                            auto* vd = reinterpret_cast<uint8_t*>(L.v_cache) + off;
                            copy(kd,cbytes,false);
                            copy(vd,cbytes,false);
                        }
                    }
                }
            }
            if (has_dflash && snap->df_swa_stored > 0) {
                size_t cbytes = (size_t)snap->df_swa_stored * snap->swa_row_bytes;
                for (auto& DL : df_layer_w_) {
                    for (int h = 0; h < df_kv_heads; ++h) {
                        uint8_t* kd = reinterpret_cast<uint8_t*>(DL.k_cache + (size_t)h * swa_stride * head_dim);
                        uint8_t* vd = reinterpret_cast<uint8_t*>(DL.v_cache + (size_t)h * swa_stride * head_dim);
                        copy(kd,cbytes,true);
                        copy(vd,cbytes,true);
                    }
                }
            }
            PERIGEE_HIP_CHECK(hipStreamSynchronize(stream_));
        }

        if(sections) return std::chrono::duration<double,std::milli>(
                std::chrono::steady_clock::now()-t0).count();

        turn_len_ = at_turn ? snap->kv_len : 0;
        turn_saved_ = false;
        rewind_.trim(0);
        kv_len = snap->kv_len;
        df_kv_len = snap->df_kv_len;
        swa_floor = snap->swa_floor;
        committed_tokens = snap->tokens;
        auto t1 = std::chrono::steady_clock::now();
        return std::chrono::duration<double, std::milli>(t1 - t0).count();
    }

    // Match exact token IDs before rolling back the live rings, restoring a
    // turn or a rewind frame, or switching to a complete saved snapshot.
    // Always leaves at least 1 token to prefill when `need_logits` is true.
    int prepare_prefix(const std::vector<int32_t>& prompt_ids, bool reuse_prefix, bool need_logits, double& out_restore_ms) {
        out_restore_ms = 0.0;
        if (!reuse_prefix || prompt_ids.empty()) {
            reset_kv();
            return 0;
        }
        int max_keep = need_logits ? std::max(0, (int)prompt_ids.size() - 1) : (int)prompt_ids.size();
        int live_eq = 0;
        int lim = std::min<int>((int)committed_tokens.size(), max_keep);
        while (live_eq < lim && committed_tokens[live_eq] == prompt_ids[live_eq]) ++live_eq;

        if (has_dflash) live_eq = std::min(live_eq,df_kv_len);
        bool live_ok = valid_prefix(live_eq);
        int backup_eq = turn_saved_ ? std::min(live_eq,turn_len_) : 0;
        if (turn_floor_ && backup_eq < turn_floor_ + swa_window) backup_eq = 0;
        turn_len_ = 0;
        turn_saved_ = false;
        int pool_eq = 0;
        const KvSnapshot* best_snap = kv_pool.find_best_prefix(prompt_ids, swa_window, max_keep, has_dflash, pool_eq);

        int frame = live_ok ? -1 : rewind_.best(live_eq);
        int frame_eq = frame < 0 ? 0 : rewind_.position[frame];
        int available = live_ok ? live_eq : std::max(backup_eq,frame_eq);
        if (best_snap && pool_eq > 0 && (!available || pool_eq > available + 32)) {
            double ms = restore_snapshot(best_snap->slot,false);
            if (ms >= 0.0) {
                out_restore_ms = ms;
                kv_len = pool_eq;
                if (has_dflash) df_kv_len = pool_eq;
                committed_tokens.resize((size_t)pool_eq);
                return pool_eq;
            }
        }

        const int n=warm_header_.kv_len;
        if (n>available+32 && n<=max_keep &&
            std::equal(warm_header_.tokens.begin(),warm_header_.tokens.end(),prompt_ids.begin())) {
            const double ms=restore_snapshot("",false,&warm_header_);
            if (ms>=0) {
                out_restore_ms=ms;
                return n;
            }
        }

        if (!live_ok && frame_eq > backup_eq) {
            auto t = std::chrono::steady_clock::now();
            live_eq = load_rewind(frame);
            out_restore_ms = std::chrono::duration<double,std::milli>(
                std::chrono::steady_clock::now()-t).count();
            live_ok = true;
        } else if (!live_ok && backup_eq > 0) {
            auto t = std::chrono::steady_clock::now();
            kernel_turn_rings<true><<<dim3((turn_vectors_+255)/256,ring_rows_),256,0,stream_>>>(
                d_ring_rows_,d_turn_,turn_vectors_);
            PERIGEE_HIP_CHECK(hipStreamSynchronize(stream_));
            out_restore_ms = std::chrono::duration<double,std::milli>(
                std::chrono::steady_clock::now()-t).count();
            live_eq = backup_eq;
            swa_floor = turn_floor_;
            live_ok = true;
        }
        if (live_ok) {
            rewind_.trim(live_eq);
            kv_len = live_eq;
            if (has_dflash) df_kv_len = live_eq;
            committed_tokens.resize((size_t)live_eq);
            return live_eq;
        }

        reset_kv();
        return 0;
    }

    // Incremental prefill (reuses prefix `kept` tokens and prefills ONLY delta `[kept .. total)`!).
    // Preemptible between chunks via `stop_flag`! Returns first sampled token (or -1 if stopped / !want_token).
    int32_t prefill_incremental(
        const std::vector<int32_t>& prompt_ids,
        const SamplingParams& sp,
        uint64_t rng_step,
        bool reuse_prefix,
        bool want_first_token,
        const std::atomic<bool>* stop_flag,
        std::function<void(int kept, int done, int total, double seconds)> on_reading,
        int& out_kept,
        double& out_restore_ms,
        bool& out_stopped,
        bool remember = false) {
        out_stopped = false;
        out_restore_ms = 0.0;
        int total = (int)prompt_ids.size();
        if (total == 0) { out_kept = 0; return tokenizer.bos_id; }

        auto t0 = std::chrono::steady_clock::now();
        // A retry may change temperature or seed. Keep the target distribution
        // at the exact turn boundary and sample afresh without replaying the
        // last token through a numerically different single-row matrix path.
        prompt_logits_row_ = 0;
        bool retry = want_first_token && reuse_prefix && turn_len_==total &&
            (valid_prefix(total) || (turn_saved_ && (!turn_floor_ || total >= turn_floor_+swa_window))) &&
            kv_len>=total && (!has_dflash || df_kv_len>=total) &&
            std::equal(prompt_ids.begin(),prompt_ids.end(),committed_tokens.begin());
        // A session name alone can never authorize reuse. Verify every
        // input ID, then sample the saved distribution with the new seed.
        double session_ms = 0.0;
        if (!retry && want_first_token && reuse_prefix) {
            if (const auto* exact = kv_pool.exact_retry(prompt_ids,n_vocab)) {
                session_ms = restore_snapshot(exact->slot);
                retry = session_ms >= 0.0;
            }
        }
        int kept = prepare_prefix(prompt_ids, reuse_prefix, want_first_token && !retry, out_restore_ms);
        if (session_ms > 0.0) out_restore_ms += session_ms;
        out_kept = kept;
        const int delta = total - kept;
        if (retry && delta==0) {
            StepMeta meta{kept-1,kept-1,kept,0,rng_step};
            int32_t token=-1;
            PERIGEE_HIP_CHECK(hipMemcpyAsync(d_step_meta_,&meta,sizeof(meta),hipMemcpyHostToDevice,stream_));
            sample_logits_gpu(1,sp,d_sampled_ids_,d_turn_logits_);
            PERIGEE_HIP_CHECK(hipMemcpyAsync(&token,d_sampled_ids_,sizeof(token),hipMemcpyDeviceToHost,stream_));
            PERIGEE_HIP_CHECK(hipStreamSynchronize(stream_));
            prompt_logits_row_=-1;
            if (on_reading) on_reading(kept,total,total,std::chrono::duration<double>(
                std::chrono::steady_clock::now()-t0).count());
            return token;
        }

        // A one-token delta uses the decode graph. Pad larger deltas to
        // a causal verifier tile and commit just the real input rows.
        if (want_first_token && use_hip_graph && delta >= 1 && delta <= 32 && (kv_len + 32) <= max_ctx) {
            if (stop_flag && stop_flag->load(std::memory_order_relaxed)) {
                out_stopped = true;
                return -1;
            }
            if (delta == 1) {
                int32_t tok = decode_one(prompt_ids[kept], sp, rng_step, has_dflash);
                if (on_reading) {
                    double sec = std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();
                    on_reading(kept, total, total, sec);
                }
                return tok;
            }
            static constexpr int P_BUCKETS[] = {16, 32};
            int B = 32;
            for (int b : P_BUCKETS) { if (delta <= b) { B = b; break; } }

            int32_t h_in[32] = {};
            for (int i = 0; i < delta; ++i) h_in[i] = prompt_ids[kept + i];
            StepMeta meta{kv_len, kv_len, kv_len + B, 0, rng_step - (uint64_t)(delta - 1)};
            PERIGEE_HIP_CHECK(hipMemcpyAsync(d_tok_ids_, h_in, B * sizeof(int32_t), hipMemcpyHostToDevice, stream_));
            PERIGEE_HIP_CHECK(hipMemcpyAsync(d_step_meta_, &meta, sizeof(StepMeta), hipMemcpyHostToDevice, stream_));

            PERIGEE_HIP_CHECK(hipGraphLaunch(target_graph(B,kv_len),stream_));
            sample_logits_gpu(B, sp, d_sampled_ids_);

            // Commit ONLY the `delta` real SWA tail slots and inject ONLY the `delta` real DFlash-2 taps!
            kernel_commit_swa_tail<<<dim3(n_swa_layers_, n_kv_heads), 128, 0, stream_>>>(
                d_swa_k_ptrs_, d_swa_v_ptrs_, n_swa_layers_, n_kv_heads, swa_stride, swa_ring_cap, kv_len, delta);
            if (has_dflash) {
                inject_dflash_context(d_df_feats_, kv_len, delta);
                df_kv_len = kv_len + delta;
            }
            int32_t target_out[32];
            PERIGEE_HIP_CHECK(hipMemcpyAsync(target_out, d_sampled_ids_, B * sizeof(int32_t), hipMemcpyDeviceToHost, stream_));
            PERIGEE_HIP_CHECK(hipStreamSynchronize(stream_));

            kv_len += delta;
            swa_floor = std::max(swa_floor, kv_len - swa_ring_cap);
            committed_tokens.insert(committed_tokens.end(), prompt_ids.begin() + kept, prompt_ids.end());
            if (on_reading) {
                double sec = std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();
                on_reading(kept, total, total, sec);
            }
            prompt_logits_row_ = delta-1;
            return target_out[delta - 1];
        }

        PrefillScratch scratch(stream_);
        if (d_lm_head_ && total>32768 && delta>=512 && (total>=131072 || delta>=4096)) {
            const size_t weight_bytes=size_t(n_vocab)*(n_embd/256)*sizeof(BlockQ4K);
            scratch.borrow(d_lm_head_,weight_bytes,max_ctx,total,prefill_weights_);
        }
        // Incremental sessions can stop at any chunk boundary. Keep the
        // draft ring aligned so resuming never discards a finished chunk.
        int dflash_start = !has_dflash ? total :
            (remember ? kept : std::max(kept,total-swa_ring_cap));
        int32_t next_token = -1;

        for (int off = kept; off < total; off += prefill_chunk) {
            if (stop_flag && stop_flag->load(std::memory_order_relaxed)) {
                out_stopped = true;
                return -1;
            }
            int M = std::min(prefill_chunk, total - off);
            bool is_last_chunk = (off + M == total);
            bool need_taps = has_dflash && (off + M > dflash_start);

            PERIGEE_HIP_CHECK(hipMemcpyAsync(d_tok_ids_, prompt_ids.data() + off,
                                             M * sizeof(int32_t), hipMemcpyHostToDevice, stream_));

            // Upload StepMeta so both M==1 (graph kernels) and Q8_0 kernels always see exact pos!
            StepMeta meta{kv_len, kv_len, kv_len + M, 0, rng_step};
            PERIGEE_HIP_CHECK(hipMemcpyAsync(d_step_meta_, &meta, sizeof(StepMeta), hipMemcpyHostToDevice, stream_));

            run_target_layers(M,kv_len,false,need_taps,M==1,nullptr,0,0,&scratch);
            if (is_last_chunk) scratch.restore();

            if (need_taps) {
                int skip = std::max(0, dflash_start - off);
                int n_inj = M - skip;
                if (df_kv_len < off + skip) swa_floor = std::max(swa_floor,off+skip);
                inject_dflash_context(d_df_feats_ + (size_t)skip * (5 * n_embd), off + skip, n_inj);
                df_kv_len = off + M;
            }

            kv_len += M;
            swa_floor = std::max(swa_floor, kv_len - swa_ring_cap);
            committed_tokens.insert(committed_tokens.end(),
                                    prompt_ids.begin() + off, prompt_ids.begin() + off + M);

            if (remember && RewindIndex::wanted(kv_len,kept,total,prefill_chunk,rewind_slots))
                save_rewind();

            if (is_last_chunk && want_first_token) {
                __half* last_xnorm = d_xnorm_ + (size_t)(M - 1) * n_embd;
                if (M > 1) {
                    kernel_compute_xsum<<<(n_embd / 32 + 255) / 256, 256, 0, stream_>>>(last_xnorm, d_xsum_, 1, n_embd);
                }
                launch_q4k_linear<float>(d_lm_head_, last_xnorm, d_logits_, 1, n_vocab, n_embd, d_xsum_, nullptr, stream_);
                sample_logits_gpu(1, sp, d_sampled_ids_);
                PERIGEE_HIP_CHECK(hipMemcpyAsync(&next_token, d_sampled_ids_, sizeof(int32_t), hipMemcpyDeviceToHost, stream_));
                PERIGEE_HIP_CHECK(hipStreamSynchronize(stream_));
            } else {
                PERIGEE_HIP_CHECK(hipStreamSynchronize(stream_));
            }

            if (on_reading) {
                double sec = std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();
                on_reading(kept, off + M, total, sec);
            }
        }
        return next_token;
    }

    // Build independent document sections. Full layers have no rotary
    // position. During ingestion, normalize the interior sections' local
    // rotary positions, so unchanged global K/V rows can move verbatim.
    // Only the final section keeps the live absolute-position SWA rings.
    SectionPlan read_sections(const std::vector<int32_t>& ids,int target,const KvSnapshot* previous,
                              std::function<void(int,int,int,double)> progress={}) {
        if (ids.empty() || ids.size()>size_t(max_ctx) || features_only_ ||
            !SectionPlan::valid(target) || kv_pool.section_encoding!=SectionPlan::encoding(target))
            throw std::invalid_argument("incompatible section configuration");
        for(int id:ids) if(id<0 || id>=n_vocab) throw std::invalid_argument("invalid document token");
        if (previous && (!previous->pinned_buf || previous->full_row_bytes!=full_row_bytes() ||
            previous->kv_len!=int(previous->tokens.size()) || previous->kv_len>max_ctx ||
            previous->swa_floor!=std::max(0,previous->kv_len-swa_ring_cap) ||
            (has_dflash && previous->df_kv_len!=previous->kv_len)))
            throw std::invalid_argument("incompatible section snapshot");

        const auto begin=std::chrono::steady_clock::now();
        SectionPlan plan(ids,target,previous?&previous->tokens:nullptr);
        reset_kv();
        const int total=int(ids.size());
        int done=plan.kept;
        // A replay writes temporary rows just before its destination.
        // Save those rows if they belong to a page we just rebuilt. Cache
        // hits are copied from the immutable snapshot after all replays.
        std::vector<uint8_t> overlap;
        auto guard=[&](int first,bool save) {
            const size_t bytes=full_row_bytes()*SectionPlan::overlap;
            if(save && overlap.empty())
                overlap.resize(bytes*(layers_.size()-n_swa_layers_)*n_kv_heads*2);
            auto* p=overlap.data();
            for(const auto& L:layers_) if(!L.is_swa)
                for(int h=0;h<n_kv_heads;++h) for(auto* kv:{L.k_cache,L.v_cache}) {
                    auto* addr=reinterpret_cast<uint8_t*>(kv)+(size_t(h)*L.cache_stride+first)*L.row_bytes;
                    if(save) PERIGEE_HIP_CHECK(hipMemcpyAsync(p,addr,bytes,hipMemcpyDeviceToHost,stream_));
                    else PERIGEE_HIP_CHECK(hipMemcpyAsync(addr,p,bytes,hipMemcpyHostToDevice,stream_));
                    p+=bytes;
                }
            PERIGEE_HIP_CHECK(hipStreamSynchronize(stream_));
        };
        bool protect=false;
        for(const auto& page:plan.work) {
            if(page.hit()) { protect=false; continue; }
            const bool last=page.end==plan.independent;
            const int floor=page.floor();
            auto input=SectionPlan::inputs(ids,page);
            if(protect) guard(floor,true);
            for(int pos=floor;pos<page.end;pos+=prefill_chunk) {
                const int rows=std::min(prefill_chunk,page.end-pos);
                const bool taps=has_dflash && last && pos+rows>total-swa_ring_cap;
                StepMeta meta{pos,pos,pos+rows,0,0};
                meta.attention_floor=floor;
                PERIGEE_HIP_CHECK(hipMemcpyAsync(d_tok_ids_,input.data()+(pos-floor),rows*sizeof(int32_t),
                                                hipMemcpyHostToDevice,stream_));
                PERIGEE_HIP_CHECK(hipMemcpyAsync(d_step_meta_,&meta,sizeof(meta),hipMemcpyHostToDevice,stream_));
                run_target_layers(rows,pos,false,taps,false,nullptr,0,0,nullptr,floor,last?0:floor);
                if(taps) {
                    int skip=std::max(0,total-swa_ring_cap-pos);
                    inject_dflash_context(d_df_feats_+size_t(skip)*(5*n_embd),pos+skip,rows-skip);
                }
                PERIGEE_HIP_CHECK(hipStreamSynchronize(stream_));
            }
            if(protect) guard(floor,false);
            protect=true;
            done+=page.size();
            if(progress) progress(plan.kept,done,total,std::chrono::duration<double>(
                    std::chrono::steady_clock::now()-begin).count());
        }
        if(plan.kept && restore_snapshot("",false,previous,&plan)<0)
            throw std::runtime_error("section restore failed");
        if(!plan.keep_rings && total>plan.independent) {
            PrefillScratch scratch(stream_);
            if(d_lm_head_ && total>=131072) {
                const size_t weight_bytes=size_t(n_vocab)*(n_embd/256)*sizeof(BlockQ4K);
                scratch.borrow(d_lm_head_,weight_bytes,max_ctx,total,prefill_weights_);
            }
            for(int pos=plan.independent;pos<total;pos+=prefill_chunk) {
                const int rows=std::min(prefill_chunk,total-pos);
                StepMeta meta{pos,pos,pos+rows,0,0};
                PERIGEE_HIP_CHECK(hipMemcpyAsync(d_tok_ids_,ids.data()+pos,rows*sizeof(int32_t),
                                                hipMemcpyHostToDevice,stream_));
                PERIGEE_HIP_CHECK(hipMemcpyAsync(d_step_meta_,&meta,sizeof(meta),hipMemcpyHostToDevice,stream_));
                const bool taps=has_dflash && pos+rows>total-swa_ring_cap;
                run_target_layers(rows,pos,false,taps,false,nullptr,0,0,&scratch);
                if(taps) {
                    int skip=std::max(0,total-swa_ring_cap-pos);
                    inject_dflash_context(d_df_feats_+size_t(skip)*(5*n_embd),pos+skip,rows-skip);
                }
                PERIGEE_HIP_CHECK(hipStreamSynchronize(stream_));
            }
            scratch.restore();
            PERIGEE_HIP_CHECK(hipStreamSynchronize(stream_));
            if(progress) progress(plan.kept,total,total,std::chrono::duration<double>(
                    std::chrono::steady_clock::now()-begin).count());
        }
        kv_len=total;
        df_kv_len=has_dflash?total:0;
        swa_floor=std::max(0,total-swa_ring_cap);
        committed_tokens=ids;
        return plan;
    }

    // Legacy single-shot cold prefill helper
    int32_t prefill(const std::vector<int32_t>& prompt_ids, const SamplingParams& sp, uint64_t rng_step = 0) {
        int kept = 0; double rms = 0.0; bool stp = false;
        return prefill_incremental(prompt_ids, sp, rng_step, false, true, nullptr, nullptr, kept, rms, stp);
    }

    // Sampling stays outside every graph. Temperature, seed and top-p can
    // all change between requests without invalidating the model graphs.
    // Decode 1 token using M=1 HIP Graph (or direct launch if !use_hip_graph)!
    int32_t decode_one(int32_t token_id, const SamplingParams& sp, uint64_t rng_step, bool extract_taps = false) {
        protect_turn(1);
        StepMeta meta;
        meta.start_pos     = kv_len;
        meta.committed_len = kv_len;
        meta.total_keys    = kv_len + 1;
        meta.p_min         = 0;
        meta.rng_step      = rng_step;

        PERIGEE_HIP_CHECK(hipMemcpyAsync(d_tok_ids_, &token_id, sizeof(int32_t), hipMemcpyHostToDevice, stream_));
        PERIGEE_HIP_CHECK(hipMemcpyAsync(d_step_meta_, &meta, sizeof(StepMeta), hipMemcpyHostToDevice, stream_));

        if (use_hip_graph) {
            PERIGEE_HIP_CHECK(hipGraphLaunch(target_graph(1,kv_len),stream_));
        } else {
            run_target_layers(1, kv_len, /*use_tail=*/false, /*extract_taps=*/extract_taps, /*use_graph_meta=*/true);
            launch_q4k_linear<float>(d_lm_head_, d_xnorm_, d_logits_, 1, n_vocab, n_embd, d_xsum_, nullptr, stream_);
        }
        sample_logits_gpu(1, sp, d_sampled_ids_);

        if (extract_taps && has_dflash) {
            inject_dflash_context(d_df_feats_, kv_len, 1);
            df_kv_len = kv_len + 1;
        }
        kv_len += 1;
        swa_floor = std::max(swa_floor, kv_len - swa_ring_cap);
        committed_tokens.push_back(token_id);

        int32_t out_tok = 0;
        PERIGEE_HIP_CHECK(hipMemcpyAsync(&out_tok, d_sampled_ids_, sizeof(int32_t), hipMemcpyDeviceToHost, stream_));
        PERIGEE_HIP_CHECK(hipStreamSynchronize(stream_));
        return out_tok;
    }

    // DFlash-2 Draft Step: proposes up to `n_draft` tokens after `anchor_token` at `kv_len`!
    // Uses HIP Graph capture (keyed by `n_draft`) to eliminate ~110 WDDM kernel launches per draft step!
    int draft_dflash2(int32_t anchor_token, int n_draft, float p_min, std::vector<int32_t>& out_draft,
                      DraftTree* tree = nullptr, float tree_temperature = 1.f,
                      float noise=0,uint64_t seed=0,uint64_t position=0) {
        out_draft.clear();
        if (!has_dflash || n_draft <= 0) return 0;
        n_draft = std::min(n_draft, df_block_size - 1);
        const int B = n_draft + 1;

        int32_t h_block[32];
        h_block[0] = anchor_token;
        for (int i = 1; i < B; ++i) h_block[i] = df_mask_token_id;

        StepMeta meta;
        meta.start_pos     = kv_len;
        meta.committed_len = df_kv_len;
        meta.total_keys    = df_kv_len + B;
        meta.p_min         = p_min;
        meta.rng_step      = 0;

        PERIGEE_HIP_CHECK(hipMemcpyAsync(d_tok_ids_, h_block, B * sizeof(int32_t), hipMemcpyHostToDevice, stream_));
        PERIGEE_HIP_CHECK(hipMemcpyAsync(d_step_meta_, &meta, sizeof(StepMeta), hipMemcpyHostToDevice, stream_));

        if (use_hip_graph) {
            const int key = n_draft + (tree ? 16 : 0);
            if (!draft_graphs_.contains(key)) capture_draft_graph(n_draft,tree!=nullptr);
            PERIGEE_HIP_CHECK(hipGraphLaunch(draft_graphs_.at(key), stream_));
        } else {
            run_dflash2_draft_body(n_draft,tree!=nullptr);
        }

        if (tree) {
            DraftScores scores;
            PERIGEE_HIP_CHECK(hipMemcpyAsync(&scores, d_tree_scores_, sizeof(scores), hipMemcpyDeviceToHost, stream_));
            PERIGEE_HIP_CHECK(hipStreamSynchronize(stream_));
            tree->build(scores, n_draft, n_draft, p_min, tree_temperature,
                        tokenizer.eos_id, tokenizer.eot_id, out_draft,noise,seed,position);
            return (int)out_draft.size();
        }
        int32_t h_len = 0;
        int32_t h_draft[32];
        PERIGEE_HIP_CHECK(hipMemcpyAsync(&h_len, d_df_draft_len_, sizeof(int32_t), hipMemcpyDeviceToHost, stream_));
        PERIGEE_HIP_CHECK(hipMemcpyAsync(h_draft, d_df_draft_out_, n_draft * sizeof(int32_t), hipMemcpyDeviceToHost, stream_));
        PERIGEE_HIP_CHECK(hipStreamSynchronize(stream_));

        out_draft.assign(h_draft, h_draft + h_len);
        return h_len;
    }

    // Target Speculative Verification of [anchor_token, draft[0..k-1]] (M = k + 1 tokens)!
    // Writes SWA KV to uncommitted tail, commits accepted prefix, injects accepted target taps to DFlash-2,
    // and returns all newly accepted tokens (including the bonus/correction token)!
    std::vector<int32_t> verify_and_commit(
        int32_t anchor_token,
        const std::vector<int32_t>& draft_tokens,
        const SamplingParams& sp,
        uint64_t rng_step,
        int& out_accepted_draft,
        const DraftTree* tree = nullptr,
        GenStats* stats = nullptr, int emission_limit = 32) {
        const int k = (int)draft_tokens.size();
        // Avoid a distinct graph per draft length. Padded rows are always
        // later in the causal order and are never eligible for commitment.
        if (k<0 || k>=verifier_rows || (tree && k>15) ||
            (k>=logits_rows && sp.temperature>0 && sp.top_k!=1)) throw std::runtime_error("invalid verifier width");
        const int padded = k<16 ? 16 : k<32 ? 32 : k<64 ? 64 : k<128 ? 128 : k<256 ? 256 : 512;
        const int M = use_hip_graph && max_ctx-kv_len >= padded ? padded : (tree ? 16 : k+1);
        int32_t h_in[verifier_rows]{};
        h_in[0] = anchor_token;
        for (int i = 0; i < k; ++i) h_in[i + 1] = draft_tokens[i];

        StepMeta meta;
        meta.start_pos     = kv_len;
        meta.committed_len = kv_len;
        meta.total_keys    = kv_len + M;
        if (tree) meta.tree = tree->layout;
        meta.p_min         = 0;
        meta.rng_step      = rng_step;

        PERIGEE_HIP_CHECK(hipMemcpyAsync(d_tok_ids_, h_in, M * sizeof(int32_t), hipMemcpyHostToDevice, stream_));
        PERIGEE_HIP_CHECK(hipMemcpyAsync(d_step_meta_, &meta, sizeof(StepMeta), hipMemcpyHostToDevice, stream_));

        if (use_hip_graph && (M<=logits_rows || M==padded)) {
            PERIGEE_HIP_CHECK(hipGraphLaunch(target_graph(M,kv_len),stream_));
        } else {
            run_target_layers(M, kv_len, /*use_tail=*/true, /*extract_taps=*/true, /*use_graph_meta=*/true);
            if (M<=logits_rows)
                launch_q4k_linear<float>(d_lm_head_,d_xnorm_,d_logits_,M,n_vocab,n_embd,nullptr,nullptr,stream_);
        }
        // Keep the full vocabulary projection bounded. Greedy rows do
        // not need per-slice RNG offsets. Never slice sampled requests.
        if (M>logits_rows) {
            for (int i=0;i<M;i+=logits_rows) {
                const int n=std::min(logits_rows,M-i);
                launch_q4k_linear<float>(d_lm_head_,d_xnorm_+size_t(i)*n_embd,d_logits_,n,n_vocab,n_embd,
                                         nullptr,nullptr,stream_);
                sample_logits_gpu(n,sp,d_sampled_ids_+i);
            }
        } else sample_logits_gpu(M,sp,d_sampled_ids_);

        int32_t target_out[verifier_rows];
        PERIGEE_HIP_CHECK(hipMemcpyAsync(target_out, d_sampled_ids_, M * sizeof(int32_t), hipMemcpyDeviceToHost, stream_));
        PERIGEE_HIP_CHECK(hipStreamSynchronize(stream_));

        TreePath path{};
        std::vector<int32_t> emitted;
        emitted.reserve(M);
        int row = 0;
        bool branched = false;
        for (;;) {
            int32_t next = target_out[row];
            emitted.push_back(next);
            if (tokenizer.is_eog(next) || (int)emitted.size() >= emission_limit) break;
            int child = tree ? tree->child(row, next, draft_tokens)
                             : ((row < k && draft_tokens[row] == next) ? row+1 : -1);
            if (child < 0) break;
            row = child;
            if (tree) {
                path.slot[emitted.size()] = row;
                branched |= row != (int)emitted.size();
            }
        }
        const int n_commit = (int)emitted.size();
        out_accepted_draft = n_commit - 1;
        if (tree && stats) {
            ++stats->tree_steps;
            if (branched) ++stats->branch_hits;
        }
        protect_turn(n_commit);
        if (branched) {
            kernel_commit_tree<<<dim3(n_layers, n_kv_heads), 64, 0, stream_>>>(
                d_cache_rows_, kv_len, path, n_commit);
            const int width = 5*n_embd;
            kernel_compact_tree_features<<<(width+255)/256,256,0,stream_>>>(
                d_df_feats_, width, path, n_commit);
        } else {
            kernel_commit_swa_tail<<<dim3(n_swa_layers_, n_kv_heads), 128, 0, stream_>>>(
                d_swa_k_ptrs_, d_swa_v_ptrs_, n_swa_layers_, n_kv_heads, swa_stride, swa_ring_cap, kv_len, n_commit);
        }

        // Inject the `n_commit` accepted target hidden states into DFlash-2 KV cache!
        if (has_dflash) {
            inject_dflash_context(d_df_feats_, kv_len, n_commit);
            df_kv_len = kv_len + n_commit;
        }
        kv_len += n_commit;
        swa_floor = std::max(swa_floor, kv_len - swa_ring_cap);
        committed_tokens.push_back(anchor_token);
        committed_tokens.insert(committed_tokens.end(), emitted.begin(), emitted.end()-1);
        return emitted;
    }

    // Full Phase 2 end-to-end generation (incremental KV reuse + Pinned RAM pool + Hybrid Guesser + DFlash-2 + cancellation!)
    std::vector<int32_t> generate_ex(
        const std::vector<int32_t>& prompt_ids,
        int max_new_tokens,
        const SamplingParams& sp,
        const GenerateOptions& opts,
        GenStats* stats = nullptr) {
        std::vector<int32_t> generated;
        GenStats st;
        st.prompt_tokens = (int)prompt_ids.size();
        if (prompt_ids.empty() || prompt_ids.size() >= (size_t)max_ctx || max_new_tokens <= 0) {
            st.hit_length = true;
            if (stats) *stats = st;
            return {};
        }
        if (opts.stop_flag && opts.stop_flag->load(std::memory_order_relaxed)) {
            st.stopped = true;
            if (stats) *stats = st;
            return {};
        }
        max_new_tokens = std::min(max_new_tokens,max_ctx-st.prompt_tokens);

        auto t_start = std::chrono::steady_clock::now();
        int kept = 0;
        double restore_ms = 0.0;
        bool was_stopped = false;
        int32_t cur_tok = prefill_incremental(
            prompt_ids, sp, 0, opts.reuse_prefix, true, opts.stop_flag, opts.on_reading,
            kept, restore_ms, was_stopped, opts.save_turn_ckpt);
        auto t_prefill = std::chrono::steady_clock::now();

        st.kept_tokens = kept;
        st.read_tokens = std::clamp(kv_len - kept, 0, st.prompt_tokens-kept);
        st.restore_ms  = restore_ms;
        st.prefill_ms  = std::chrono::duration<double, std::milli>(t_prefill - t_start).count();
        st.ttft_ms     = st.prefill_ms;

        if (was_stopped || cur_tok < 0 || (opts.stop_flag && opts.stop_flag->load(std::memory_order_relaxed))) {
            st.stopped = true;
            if (stats) *stats = st;
            return generated;
        }

        generated.push_back(cur_tok);
        if (opts.on_token) opts.on_token(cur_tok);

        if (opts.save_turn_ckpt && kv_len == (int)prompt_ids.size()) {
            turn_len_ = kv_len;
            if (prompt_logits_row_>=0) {
                PERIGEE_HIP_CHECK(hipMemcpyAsync(d_turn_logits_,d_logits_+(size_t)prompt_logits_row_*n_vocab,
                        n_vocab*sizeof(float),hipMemcpyDeviceToDevice,stream_));
            }
        }

        if (tokenizer.is_eog(cur_tok) || max_new_tokens <= 1) {
            st.generated_tokens = (int)generated.size();
            st.hit_length = (!tokenizer.is_eog(cur_tok) && (int)generated.size() >= max_new_tokens);
            if (stats) *stats = st;
            return generated;
        }

        auto t_dec_start = std::chrono::steady_clock::now();
        uint64_t step = 1;

        const int helper = has_dflash ? std::clamp(opts.n_draft, 0, df_block_size-1) : 0;
        const bool hybrid = opts.use_hybrid_guesser;
        auto& lookup = turn_lookup_;
        ProjectMatcher project;
        ProjectMatcher* index = nullptr;
        if (hybrid) {
            if (!opts.reuse_prefix) lookup.clear();
            lookup.start(prompt_ids);
            if (!opts.hint_text.empty()) lookup.follow(tokenizer.encode(opts.hint_text, false, false));
            auto it = project_indexes.find(opts.project_key);
            if (!opts.project_key.empty() && it != project_indexes.end() && !it->second.empty()) {
                project = ProjectMatcher(&it->second);
                project.begin(prompt_ids);
                index = &project;
            }
        }
        HybridGuesser guesser(hybrid ? &lookup : nullptr, &step_costs, helper, hybrid, index);
        RewriteDraft rewrite(hybrid && opts.rewrite ? &prompt_ids : nullptr);
        SeriesDraft series(hybrid && opts.series_rows ? &digits : nullptr, &prompt_ids);
        const int max_series=std::min(opts.series_rows,sp.temperature>0 && sp.top_k>1 ? logits_rows : verifier_rows);
        int horizon=32;
        int copy_horizon=32;
        const int max_copy=std::min(opts.copy_rows,sp.temperature>0 && sp.top_k>1 ? logits_rows : verifier_rows);
        if (hybrid) {
            rewrite.said({cur_tok},lookup);
            guesser.said({cur_tok});
            series.said({cur_tok});
        }
        std::vector<int32_t> draft;
        auto stopped = [&] {
            return opts.stop_flag && opts.stop_flag->load(std::memory_order_relaxed);
        };

        while ((int)generated.size() < max_new_tokens && !tokenizer.is_eog(cur_tok)) {
            if (stopped()) { st.stopped = true; break; }
            const int remaining = max_new_tokens - (int)generated.size();
            // The anchor occupies one input row. The last sampled output
            // does not consume a KV slot until it becomes the next anchor.
            const int room = std::min(remaining - 1, max_ctx - kv_len - 1);
            GuessPlan plan;
            bool pattern=false, replaced=false;
            if (hybrid) {
                const int desired=std::min({max_series,horizon,room+1});
                const int width=desired>=512 ? 512 : desired>=256 ? 256 : desired>=128 ? 128 : desired>=64 ? 64 : std::min(32,desired);
                const int cap=std::min({max_copy,copy_horizon,room+1});
                plan.tokens=rewrite.guess((cap>=256 ? 256 : cap>=128 ? 128 : cap>=64 ? 64 : std::min(cap,32))-1);
                replaced=!plan.tokens.empty();
                if (!replaced) {
                    plan.tokens=series.guess(width-1);
                    if (!plan.tokens.empty() && lookup.copying_input(int(prompt_ids.size())))
                        plan.tokens.clear();
                }
                if (plan.tokens.size()>=4) {
                    pattern=!replaced;
                    plan.source=DraftSource::TextLookup;
                    plan.count=int(plan.tokens.size());
                    if (replaced) st.rewrite_proposed+=plan.count;
                    else st.series_proposed+=plan.count;
                } else {
                    plan=guesser.plan(room);
                    // Grow only after seeing a complete verified run and
                    // a strong match at the start of the next block.
                    if (plan.source==DraftSource::TextLookup && plan.count==31 && plan.match_len>=16) {
                        const int wanted=std::min({max_copy,copy_horizon,room+1});
                        for (int w:{256,128,64}) {
                            if (w<=wanted && lookup.extend(plan.tokens,w-1)) {
                                plan.count=w-1;
                                break;
                            }
                        }
                    }
                }
            } else if (helper && room > 0) {
                plan.source = DraftSource::DFlashHelper;
                plan.count = std::min(room,helper);
            }
            const auto begin = std::chrono::steady_clock::now();
            const auto seconds = [&] {
                return std::chrono::duration<double>(std::chrono::steady_clock::now()-begin).count();
            };
            DraftTree tree;
            DraftTree* branches = nullptr;
            const std::vector<int32_t>* active = nullptr;
            if (plan.source == DraftSource::DFlashHelper && plan.count > 0) {
                if (hybrid && opts.use_tree && max_ctx-kv_len >= 16) {
                    branches = &tree;
                    plan.count = helper;
                    plan.signs.assign(helper,1.0);
                }
                int got = draft_dflash2(cur_tok, plan.count, opts.p_min, draft,
                                        branches, opts.tree_temperature,
                                        sp.gumbel && sp.top_k>1 && sp.temperature<=10.f ? sp.temperature*sp.proposal_noise : 0,
                                        sp.seed,step);
                st.draft_time_ms += 1000.0 * seconds();
                st.draft_proposed += got;
                if (got) active = &draft;
                if (branches) plan.count = 15; // cost of the 16-row verifier, including anchor
            } else if (!plan.tokens.empty()) {
                active = &plan.tokens;
                st.lookup_proposed += (int)active->size();
            }
            if (stopped()) { st.stopped = true; break; }

            int accepted = 0;
            std::vector<int32_t> emitted;
            if (active) {
                const auto verify = std::chrono::steady_clock::now();
                emitted = verify_and_commit(cur_tok,*active,sp,step,accepted,branches,&st,remaining);
                st.verify_time_ms += std::chrono::duration<double,std::milli>(
                        std::chrono::steady_clock::now()-verify).count();
                ++st.verify_steps;
            } else {
                emitted.push_back(decode_one(cur_tok,sp,step,has_dflash && (helper || hybrid)));
            }
            if (pattern) {
                series.feedback(accepted);
                if (accepted==plan.count) horizon=std::min(verifier_rows,2*(plan.count+1));
                else {
                    // A change often ends the table, opens a different
                    // section or switches the layout. Re-establish the
                    // pattern before paying for another wide verification.
                    horizon=32;
                }
            }
            else if (hybrid) {
                if(replaced) rewrite.feedback(accepted);
                else guesser.learn(plan,accepted,seconds());
                if (plan.source==DraftSource::TextLookup && plan.count>=31 && plan.count==accepted)
                    copy_horizon=std::min(verifier_rows,2*(plan.count+1));
                else copy_horizon=32;
            }

            size_t delivered = 0;
            for (int32_t t : emitted) {
                if (stopped()) break;
                ++delivered;
                generated.push_back(t);
                cur_tok = t;
                if (opts.on_token) opts.on_token(t);
                if (tokenizer.is_eog(t)) break;
            }
            // A stop can arrive between any two tokens of a verified path.
            // Discard the unseen suffix from both caches and the token log.
            if (delivered != emitted.size()) {
                kv_len -= (int)(emitted.size()-delivered);
                df_kv_len = std::min(df_kv_len,kv_len);
                committed_tokens.resize(kv_len);
                accepted = std::max(0,(int)delivered-1);
            }
            if (plan.source == DraftSource::DFlashHelper) st.draft_accepted += accepted;
            else {
                st.lookup_accepted += accepted;
                if (pattern) st.series_accepted+=accepted;
                if (replaced) st.rewrite_accepted+=accepted;
                if (plan.source == DraftSource::ProjectLookup) st.project_accepted += accepted;
            }
            if (stopped()) { st.stopped = true; break; }
            if (hybrid) {
                rewrite.said(emitted,lookup);
                guesser.said(emitted);
                series.said(emitted);
            }
            step += delivered;
        }
        PERIGEE_HIP_CHECK(hipStreamSynchronize(stream_));

        auto t_dec_end = std::chrono::steady_clock::now();
        st.decode_ms = std::chrono::duration<double, std::milli>(t_dec_end - t_dec_start).count();
        st.generated_tokens = (int)generated.size();
        st.hit_length = (!st.stopped && !generated.empty() && !tokenizer.is_eog(generated.back()) &&
                         (int)generated.size() >= max_new_tokens);

        size_t free_b = 0, total_b = 0;
        (void)hipMemGetInfo(&free_b, &total_b);
        st.vram_used_mib = (total_b - free_b) / (1024.0 * 1024.0);
        if (stats) *stats = st;
        return generated;
    }

    BatchStats generate_batch(
            const std::vector<BatchJob>& jobs, const SamplingParams& sp,
            std::function<void(size_t,const std::vector<int32_t>&)> complete,
            bool reuse_prefix=false,
            std::function<void(size_t,const float*)> scores={},
            const std::vector<uint8_t>* selected=nullptr, size_t trim=0,
            const std::atomic<bool>* stop=nullptr,bool lookahead=true,TokenStatistics* signals=nullptr) {
        auto check=[&] {
            if (stop && stop->load(std::memory_order_relaxed)) throw BatchCancelled{};
        };
        check();
        const int rows=batch_layout_.width;
        const BatchPlan plan(jobs,rows,max_ctx,swa_ring_cap+swa_tail_cap,selected,trim);
        int pool=0;
        if (plan.size.local_rows>batch_layout_.local_rows || plan.size.full_rows>batch_layout_.full_rows)
            pool=batch_layout_.pool;
        if (!d_batch_ || (features_only_ && !scores) || (scores && trim) || plan.size.width>rows ||
            (pool ? (scores || plan.first.prefix+pool>batch_layout_.full_rows ||
                     pool>batch_layout_.local_rows) :
                (plan.size.local_rows>batch_layout_.local_rows || plan.size.full_rows>batch_layout_.full_rows)))
            throw std::invalid_argument("Batch exceeds its allocated capacity");
        for (const auto& job : jobs)
            for (int32_t id : job.tokens)
                if (id<0 || id>=n_vocab) throw std::invalid_argument("Invalid input token ID");

        auto start=std::chrono::steady_clock::now();
        int kept=0;
        if (!plan.first.prefix) reset_kv();
        if (plan.first.prefix) {
            const auto& tokens=jobs.front().tokens;
            const std::vector<int32_t> shared(tokens.begin(),tokens.begin()+plan.first.prefix);
            double restore_ms=0;
            bool stopped=false;
            prefill_incremental(shared,sp,0,reuse_prefix,false,stop,nullptr,kept,restore_ms,stopped);
            if (stopped) throw BatchCancelled{};
            if (stopped || kv_len!=plan.first.prefix)
                throw std::runtime_error("Incomplete batch prefix");
        }
        PERIGEE_HIP_CHECK(hipStreamSynchronize(stream_));
        const double prefix_ms=std::chrono::duration<double,std::milli>(
            std::chrono::steady_clock::now()-start).count();

        auto next = [&](const BatchStep& step,const int32_t* input,int32_t* output) {
            check();
            const int rows=step.rows;
            const auto graph=use_hip_graph ? target_graph<true>(rows,plan.first.prefix) : nullptr;
            PERIGEE_HIP_CHECK(hipMemcpyAsync(d_tok_ids_,input,rows*sizeof(int32_t),
                                           hipMemcpyHostToDevice,stream_));
            PERIGEE_HIP_CHECK(hipMemcpyAsync(d_batch_,&step,pool ? sizeof(step) : BatchStep::bytes(rows),hipMemcpyHostToDevice,stream_));
            if (graph) {
                PERIGEE_HIP_CHECK(hipGraphLaunch(graph,stream_));
            } else {
                run_target_layers<true>(rows,plan.first.prefix,false,has_dflash,true);
                launch_q4k_linear<float>(d_lm_head_,d_xnorm_,d_logits_,rows,n_vocab,n_embd,
                                         rows==1 ? d_xsum_ : nullptr,nullptr,stream_,rows==16 && batch_layout_.width>16,false,batch_layout_.width<=8);
            }
            sample_logits_gpu(rows,sp,d_sampled_ids_,nullptr,d_batch_);
            // One transfer for all IDs and optional row statistics.
            static_assert(alignof(TokenSignal)==alignof(int32_t));
            unsigned char buffer[BatchStep::capacity*(sizeof(int32_t)+sizeof(TokenSignal))];
            const size_t ids=rows*sizeof(int32_t);
            if(signals) {
                token_stats::measure(d_logits_,d_sampled_ids_,d_topk_s1_,
                        reinterpret_cast<TokenSignal*>(d_sampled_ids_+rows),
                        rows,n_vocab,logit_scale,logit_softcap,stream_);
            }
            PERIGEE_HIP_CHECK(hipMemcpyAsync(signals ? (void*)buffer : (void*)output,d_sampled_ids_,
                    ids+(signals?rows*sizeof(TokenSignal):0),hipMemcpyDeviceToHost,stream_));
            PERIGEE_HIP_CHECK(hipStreamSynchronize(stream_));
            if(signals) {
                memcpy(output,buffer,ids);
                memcpy(signals->rows,buffer+ids,rows*sizeof(TokenSignal));
            }
        };
        // All rows in this dispatch are known inputs. Skip the vocabulary
        // projection, sampling, device-to-host copy and intermediate outputs.
        auto prepare=[&](const BatchStep& step,const int32_t* input,int count) {
            check();
            PERIGEE_HIP_CHECK(hipMemcpyAsync(d_tok_ids_,input,count*sizeof(int32_t),hipMemcpyHostToDevice,stream_));
            PERIGEE_HIP_CHECK(hipMemcpyAsync(d_batch_,&step,sizeof(step),hipMemcpyHostToDevice,stream_));
            run_target_layers<true>(count,step.prefix,false,has_dflash,true,nullptr,step.blocks,step.longest);
        };
        if (scores) {
            constexpr int columns=LabelSet::projection;
            int stride=features_only_ ? n_embd : columns;
            std::vector<float> logits(BatchStep::tile*stride);
            auto evaluate=[&](const BatchStep& step,const int32_t* input,bool score) {
                const int m=step.rows;
                prepare(step,input,m);
                if (score && features_only_) {
                    // The classification head consumes the pre-normalization
                    // residual, before any vocabulary projection.
                    PERIGEE_HIP_CHECK(hipMemcpyAsync(logits.data(),d_hidden_,size_t(m)*stride*sizeof(float),
                                                    hipMemcpyDeviceToHost,stream_));
                } else if (score) {
                    project_labels(d_lm_head_,d_xnorm_,d_logits_,m,n_embd,d_xsum_,stream_);
                    PERIGEE_HIP_CHECK(hipMemcpyAsync(logits.data(),d_logits_,m*columns*sizeof(float),
                                                    hipMemcpyDeviceToHost,stream_));
                }
                PERIGEE_HIP_CHECK(hipStreamSynchronize(stream_));
            };
            auto stats=run_labels(plan,jobs,evaluate,[&](size_t i,int row) {
                scores(i,logits.data()+row*stride);
            });
            stats.prefix_ms=prefix_ms; stats.reused=kept;
            return stats;
        }
        auto prefill=[&](const BatchStep& step,const int32_t* input,int count) {
            prepare(step,input,count);
            PERIGEE_HIP_CHECK(hipStreamSynchronize(stream_));
        };
        BatchProposer propose;
        if(has_dflash) propose=[&](const BatchStep& step,const int32_t* ids,BatchForecast* guesses,int width) {
            propose_batch(step,ids,guesses,width);
        };
        auto stats=run_batch(plan,jobs,next,[&](int id) {return tokenizer.is_eog(id);},complete,prefill,
                             lookahead,signals,pool,has_dflash || plan.size.width==rows,propose);
        stats.prefix_ms=prefix_ms; stats.reused=kept;
        return stats;
    }

    // Run a bounded auxiliary query without evicting the live chat.
    // Only the first (input + output + graph padding) physical positions
    // can be written. This also covers wrapped rings and draft context.
    // Never write checkpoints, session slots or disk from this operation.
    bool generate_isolated(const std::vector<int32_t>& ids, int limit,
                           GenerateOptions opts, GenStats& stats) {
        if (ids.empty() || ids.size()>512 || limit<1 || limit>256 ||
            int(ids.size())+limit>max_ctx || batch_layout_.width) return false;
        const int rows=std::min(kv_len,int(ids.size())+limit+swa_tail_cap);
        std::vector<std::pair<uint8_t*,size_t>> ranges;
        KvSnapshot front;
        if (rows) {
            auto keep=[&](void* p, size_t bytes) {
                ranges.emplace_back(static_cast<uint8_t*>(p),bytes);
                front.total_bytes+=bytes;
            };
            for (auto* ring:ring_addresses_) keep(ring,size_t(rows)*head_dim*sizeof(__half));
            for (auto& layer:layers_) if (!layer.is_swa) {
                for (auto* p:{layer.k_cache,layer.v_cache})
                    for (int h=0;h<n_kv_heads;++h)
                        keep(reinterpret_cast<uint8_t*>(p)+size_t(h)*layer.cache_stride*layer.row_bytes,
                             size_t(rows)*layer.row_bytes);
            }
            if (hipHostMalloc(&front.pinned_buf,front.total_bytes,hipHostMallocDefault)!=hipSuccess) {
                (void)hipGetLastError();
                front.pinned_buf=nullptr;
                return false;
            }
        }
        auto transfer=[&](bool save) {
            auto* host=front.pinned_buf;
            for (auto [device,bytes]:ranges) {
                PERIGEE_HIP_CHECK(hipMemcpyAsync(save ? host : device,save ? device : host,bytes,
                        save ? hipMemcpyDeviceToHost : hipMemcpyHostToDevice,stream_));
                host+=bytes;
            }
            if (!save) PERIGEE_HIP_CHECK(hipStreamSynchronize(stream_));
        };
        transfer(true);
        const int old_len=kv_len, old_df=df_kv_len, floor=swa_floor, turn=turn_len_, logit=prompt_logits_row_;
        const bool saved=turn_saved_;
        const auto frames=rewind_;
        const auto costs=step_costs;
        TokenLookup lookup;
        std::swap(lookup,turn_lookup_);
        auto tokens=std::move(committed_tokens);
        auto restore=[&] {
            transfer(false);
            kv_len=old_len; df_kv_len=old_df; swa_floor=floor;
            turn_len_=turn; turn_saved_=saved; prompt_logits_row_=logit;
            rewind_=frames;
            step_costs=costs;
            committed_tokens=std::move(tokens);
            std::swap(lookup,turn_lookup_);
        };
        opts.reuse_prefix=false;
        opts.save_turn_ckpt=false;
        SamplingParams sp;
        sp.temperature=0;
        try {
            generate_ex(ids,limit,sp,opts,&stats);
        } catch (...) { restore(); throw; }
        restore();
        return true;
    }

    // Backward-compatible generate() wrapper
    std::vector<int32_t> generate(
        const std::vector<int32_t>& prompt_ids,
        int max_new_tokens,
        const SamplingParams& sp,
        int n_draft = 0,
        float p_min = 0.25f,
        GenStats* stats = nullptr,
        std::function<void(int32_t)> on_token = nullptr) {
        GenerateOptions opts;
        opts.n_draft = n_draft;
        opts.p_min = p_min;
        opts.use_hybrid_guesser = (n_draft > 0);
        opts.reuse_prefix = false;
        opts.save_turn_ckpt = false;
        opts.on_token = std::move(on_token);
        return generate_ex(prompt_ids, max_new_tokens, sp, opts, stats);
    }

    // Precompute only the standard template. No session, user text,
    // system override or tool definition can enter this private prefix.
    int warm_header(const std::string& effort, const std::string& date) {
        auto text=tokenizer.format_muse_prompt("",effort,date,nullptr,false);
        constexpr std::string_view end="<|eot|>";
        if (!text.ends_with(end)) return 0;
        text.resize(text.size()-end.size());
        auto ids=tokenizer.encode(text,false,true);
        if (ids.empty() || ids.size()>=size_t(max_ctx)) return 0;
        int kept=0;
        double restore=0;
        bool stopped=false;
        prefill_incremental(ids,SamplingParams{},0,false,false,nullptr,nullptr,kept,restore,stopped);
        const bool ready=!stopped && valid_prefix(int(ids.size())) &&
                         (!has_dflash || df_kv_len==int(ids.size())) &&
                         save_snapshot("header",false,false,&warm_header_)>=0;
        reset_kv();
        return ready ? int(ids.size()) : 0;
    }

    // Warm up HIP graphs outside timed benchmark window!
    void warmup_graphs(int n_draft = 15, float = 0.25f) {
        if (!use_hip_graph) return;
        n_draft = std::clamp(n_draft, 0, 15);
        for (int m : {1,16,32}) (void)target_graph(m,0);
        if (has_dflash && n_draft > 0) {
            static constexpr int D_BUCKETS[] = {6, 10, 15};
            for (int d : D_BUCKETS) {
                if (d <= df_block_size - 1 && draft_graphs_.find(d) == draft_graphs_.end()) {
                    capture_draft_graph(d);
                }
            }
            if (!draft_graphs_.contains(n_draft)) capture_draft_graph(n_draft);
            if (!draft_graphs_.contains(n_draft+16)) capture_draft_graph(n_draft,true);
        }
    }

    // Timestamp the same operations used by inference, including the
    // selected KV format and all 52 layers. The separate graph-free pass
    // incurs event overhead, so report attribution, never decode speed.
    struct StageTimes {
        enum Part { Embed, Qkvg, Local, Full, Project, GateUp, Down, Head, Count };
        hipStream_t stream;
        std::vector<hipEvent_t> events;
        std::vector<Part> parts;
        explicit StageTimes(hipStream_t s, int layers) : stream(s), events(6*layers+3) {
            for (auto& e : events) PERIGEE_HIP_CHECK(hipEventCreate(&e));
            parts.reserve(events.size());
            PERIGEE_HIP_CHECK(hipEventRecord(events[0],stream));
        }
        ~StageTimes() { for (auto e : events) (void)hipEventDestroy(e); }
        void mark(Part part) {
            parts.push_back(part);
            PERIGEE_HIP_CHECK(hipEventRecord(events.at(parts.size()),stream));
        }
        void report(int rows, int offset) {
            float ms[Count]{};
            PERIGEE_HIP_CHECK(hipEventSynchronize(events[parts.size()]));
            for (size_t i=0; i<parts.size(); ++i) {
                float dt=0;
                PERIGEE_HIP_CHECK(hipEventElapsedTime(&dt,events[i],events[i+1]));
                ms[parts[i]] += dt;
            }
            printf("[Profile M=%d pos=%d] GPU ms including event overhead | embed=%.3f QKVG+taps=%.3f local=%.3f full=%.3f O+norm=%.3f gate+up+SiLU=%.3f down+norm=%.3f LM=%.3f\n",
                   rows,offset,ms[Embed],ms[Qkvg],ms[Local],ms[Full],ms[Project],ms[GateUp],ms[Down],ms[Head]);
        }
    };

    void profile_stages() {
        if (kv_len < prefill_chunk) return;
        for (int M : {1,16,32,prefill_chunk}) {
            int offset=kv_len-M;
            bool verify=M>1 && M<=32;
            StepMeta meta{offset,offset,kv_len,0,0};
            PERIGEE_HIP_CHECK(hipMemcpyAsync(d_step_meta_,&meta,sizeof(meta),hipMemcpyHostToDevice,stream_));
            PERIGEE_HIP_CHECK(hipMemcpyAsync(d_tok_ids_,committed_tokens.data()+offset,
                M*sizeof(int32_t),hipMemcpyHostToDevice,stream_));
            StageTimes times(stream_,n_layers);
            run_target_layers(M,offset,verify,M<=32 && has_dflash,M<=32,&times);
            if (M<=32) {
                launch_q4k_linear<float>(d_lm_head_,d_xnorm_,d_logits_,M,n_vocab,n_embd,
                                         M==1 ? d_xsum_ : nullptr,nullptr,stream_);
                times.mark(StageTimes::Head);
            }
            times.report(M,offset);
        }
        reset_kv();
    }

    void destroy() {
        for (auto& kv : target_graphs_) (void)hipGraphExecDestroy(kv.second);
        target_graphs_.clear();
        for (auto& kv : draft_graphs_) (void)hipGraphExecDestroy(kv.second);
        draft_graphs_.clear();

        auto safe_free = [](auto*& p) { if (p) { (void)hipFree(p); p = nullptr; } };
        auto free_table = [&](auto*& host,auto*& device) {
            if (host) {
                (void)hipHostFree(host);
                host=device=nullptr;
            } else safe_free(device);
        };
        free_table(h_tok_embd_,d_tok_embd_);
        safe_free(d_lm_head_); safe_free(d_output_norm_);
        safe_free(d_swa_k_ptrs_); safe_free(d_swa_v_ptrs_);
        safe_free(d_cache_rows_); safe_free(d_tree_scores_); safe_free(d_batch_);
        prefill_weights_.release();
        safe_free(d_ring_rows_); safe_free(d_turn_);
        rewind_.trim(0);
        for (auto& frame : rewind_frames_) frame.release();
        ring_addresses_.clear();
        kv_pool.clear();
        warm_header_ = KvSnapshot{};
        for (auto& L : layers_) {
            safe_free(L.qkvg_w); safe_free(L.attn_o_w); safe_free(L.ffn_gate_up_w); safe_free(L.ffn_down_w);
            safe_free(L.attn_norm); safe_free(L.post_attn_norm); safe_free(L.ffn_norm); safe_free(L.post_ffw_norm);
            safe_free(L.attn_q_norm); safe_free(L.attn_k_norm);
            safe_free(L.k_cache); safe_free(L.v_cache);
        }
        layers_.clear();

        safe_free(d_df_fc_w_); safe_free(d_df_enc_norm_); safe_free(d_df_out_norm_);
        safe_free(d_df_sel_hidden_);
        free_table(h_sel_prev_,d_df_sel_prev_);
        free_table(h_sel_next_,d_df_sel_next_);
        for (auto& DL : df_layer_w_) {
            safe_free(DL.qkv_w); safe_free(DL.attn_o_w); safe_free(DL.ffn_gate_up_w); safe_free(DL.ffn_down_w);
            safe_free(DL.attn_norm); safe_free(DL.ffn_norm); safe_free(DL.attn_q_norm); safe_free(DL.attn_k_norm);
            safe_free(DL.attn_conv_base); safe_free(DL.attn_conv_proj);
            safe_free(DL.ffn_conv_base); safe_free(DL.ffn_conv_proj);
            safe_free(DL.k_cache); safe_free(DL.v_cache);
        }
        df_layer_w_.clear();

        safe_free(d_tok_ids_); safe_free(d_step_meta_);
        safe_free(d_hidden_); safe_free(d_xnorm_); safe_free(d_sub_out_);
        safe_free(d_qkvg_); safe_free(d_q_rot_); safe_free(d_attn_out_);
        safe_free(d_ffn_gu_); safe_free(d_ffn_act_); safe_free(d_xsum_);
        safe_free(d_attn_pm_); safe_free(d_attn_pl_); d_attn_pO_ = nullptr;
        d_logits_=nullptr; safe_free(d_turn_logits_); safe_free(d_topk_s1_); safe_free(d_sampled_ids_);
        safe_free(d_df_feats_);
        safe_free(d_df_hidden_); safe_free(d_df_xnorm_); safe_free(d_df_conv_dyn_);
        safe_free(d_df_conv_out_h_); safe_free(d_df_conv_out_f_);
        safe_free(d_df_cand_ids_); safe_free(d_df_cand_vals_); safe_free(d_df_about_);
        safe_free(d_df_draft_out_); safe_free(d_df_draft_len_);

        if (stream_) { (void)hipStreamDestroy(stream_); stream_ = nullptr; }
    }

private:
    friend struct TeacherForcing;
    BatchLayout batch_layout_{};
    bool features_only_=false;
    BatchStep* d_batch_ = nullptr;
    void alloc_workspace() {
        const int M = prefill_chunk;
        PERIGEE_HIP_CHECK(hipMalloc(&d_tok_ids_,    M * sizeof(int32_t)));
        PERIGEE_HIP_CHECK(hipMalloc(&d_step_meta_,  sizeof(StepMeta)));
        if (batch_layout_.width) PERIGEE_HIP_CHECK(hipMalloc(&d_batch_,sizeof(BatchStep)));
        PERIGEE_HIP_CHECK(hipMalloc(&d_hidden_,     (size_t)M * n_embd * sizeof(float)));
        PERIGEE_HIP_CHECK(hipMalloc(&d_xnorm_,      (size_t)M * n_embd * sizeof(__half)));
        PERIGEE_HIP_CHECK(hipMalloc(&d_sub_out_,(size_t)M*n_embd*sizeof(__half)));
        PERIGEE_HIP_CHECK(hipMalloc(&d_ffn_act_,(size_t)M*n_ff*sizeof(__half)));
        PERIGEE_HIP_CHECK(hipMalloc(&d_qkvg_,       (size_t)M * 8704   * sizeof(__half)));
        PERIGEE_HIP_CHECK(hipMalloc(&d_q_rot_,      (size_t)M * 4096   * sizeof(__half)));
        PERIGEE_HIP_CHECK(hipMalloc(&d_attn_out_,   (size_t)M * 4096   * sizeof(__half)));
        // Attention partials, gate/up activations and the final vocabulary
        // projection have disjoint lifetimes on one stream. Sampling
        // consumes logits before another layer can overwrite the storage.
        // Keep the separate retry distribution across calls.
        const int max_log_m=std::max(logits_rows,batch_layout_.width);
        size_t logit_bytes=(size_t)max_log_m*n_vocab*sizeof(float);
        const int partial_rows=std::max(max_partial_rows,6*M);
        size_t attention_bytes=(size_t)partial_rows*n_heads*head_dim*sizeof(float);
        size_t activation_bytes=(size_t)M*2*n_ff*sizeof(__half);
        PERIGEE_HIP_CHECK(hipMalloc(&d_ffn_gu_,std::max({attention_bytes,activation_bytes,logit_bytes})));
        d_attn_pO_=reinterpret_cast<float*>(d_ffn_gu_);
        PERIGEE_HIP_CHECK(hipMalloc(&d_xsum_,       (size_t)(n_ff / 32 + 256) * sizeof(float)));
        PERIGEE_HIP_CHECK(hipMalloc(&d_attn_pm_, (size_t)partial_rows * n_heads * sizeof(float)));
        PERIGEE_HIP_CHECK(hipMalloc(&d_attn_pl_, (size_t)partial_rows * n_heads * sizeof(float)));

        // Up to 64 verification rows or one row per active batch slot.
        PERIGEE_HIP_CHECK(hipMalloc(&d_turn_logits_,n_vocab*sizeof(float)));
        d_logits_=reinterpret_cast<float*>(d_ffn_gu_);
        PERIGEE_HIP_CHECK(hipMalloc(&d_topk_s1_,     (size_t)max_log_m * top_partitions(n_vocab) * 64 * sizeof(TopKPair)));
        PERIGEE_HIP_CHECK(hipMalloc(&d_sampled_ids_, std::max(max_log_m,verifier_rows) * (sizeof(int32_t)+sizeof(TokenSignal))));

        if (has_dflash) {
            PERIGEE_HIP_CHECK(hipMalloc(&d_df_feats_,      (size_t)M * 5 * n_embd * sizeof(__half)));
            const int Bmax = 32;
            PERIGEE_HIP_CHECK(hipMalloc(&d_df_hidden_,     (size_t)Bmax * n_embd * sizeof(float)));
            PERIGEE_HIP_CHECK(hipMalloc(&d_df_xnorm_,      (size_t)Bmax * n_embd * sizeof(__half)));
            PERIGEE_HIP_CHECK(hipMalloc(&d_df_conv_dyn_,   (size_t)Bmax * 1664   * sizeof(float)));
            PERIGEE_HIP_CHECK(hipMalloc(&d_df_conv_out_h_, (size_t)Bmax * n_embd * sizeof(__half)));
            PERIGEE_HIP_CHECK(hipMalloc(&d_df_conv_out_f_, (size_t)Bmax * n_embd * sizeof(float)));
            PERIGEE_HIP_CHECK(hipMalloc(&d_df_cand_ids_,   (size_t)Bmax * 16 * sizeof(int32_t)));
            PERIGEE_HIP_CHECK(hipMalloc(&d_df_cand_vals_,  (size_t)Bmax * 16 * sizeof(float)));
            PERIGEE_HIP_CHECK(hipMalloc(&d_df_about_,      (size_t)Bmax * df_selector_rank * sizeof(float)));
            PERIGEE_HIP_CHECK(hipMalloc(&d_df_draft_out_,  Bmax * sizeof(int32_t)));
            PERIGEE_HIP_CHECK(hipMalloc(&d_tree_scores_, sizeof(DraftScores)));
            PERIGEE_HIP_CHECK(hipMalloc(&d_df_draft_len_,  sizeof(int32_t)));
        }
    }

    template<bool BATCH=false>
    void inject_dflash_context(const __half* d_feats_ptr, int start_pos, int n_tokens) {
        if (!has_dflash || n_tokens <= 0) return;
        // Injection runs between passes. Reuse the idle sublayer, FFN
        // and rotated query buffers. Preserve d_xnorm_ and the logits
        // because prefill may still need them after injection.
        auto* d_df_enc_out_ = d_sub_out_;    // M x 6656
        auto* d_df_enc_normed_ = d_ffn_act_; // M x 19968
        auto* d_df_kv_buf_ = d_q_rot_;       // M x 4096
        // 1. fc [33280 -> 6656] + enc.output_norm
        launch_q4k_linear<__half>(d_df_fc_w_, d_feats_ptr, d_df_enc_out_, n_tokens, n_embd, 5 * n_embd, nullptr, nullptr, stream_);
        kernel_rms_norm<__half><<<n_tokens, 256, 0, stream_>>>(d_df_enc_out_, d_df_enc_norm_, d_df_enc_normed_, nullptr, n_embd, rms_eps);
        // 2. For all 5 draft layers: fused KV [6656 -> 2048] + k_norm + NEOX RoPE + ring write!
        for (int il = 0; il < df_layers; ++il) {
            const auto& DL = df_layer_w_[il];
            launch_q4k_linear<__half>(DL.kv_inject_w, d_df_enc_normed_, d_df_kv_buf_, n_tokens, 2048, n_embd, nullptr, nullptr, stream_);
            kernel_dflash_kv_inject_write<BATCH><<<dim3(df_kv_heads, n_tokens), 32, 0, stream_>>>(
                d_df_kv_buf_, DL.attn_k_norm, DL.k_cache, DL.v_cache,
                n_tokens, df_kv_heads, start_pos, swa_stride, swa_ring_cap, rope_theta, rms_eps, BATCH?d_batch_:nullptr);
        }
    }

    template<bool BATCH=false>
    void run_target_layers(int M, int start_pos, bool use_tail, bool extract_taps, bool use_graph_meta,
                           StageTimes* profile = nullptr, int blocks=0, int longest=0,
                           const PrefillScratch* scratch=nullptr,int section_floor=0,int rope_origin=0) {
        const float attn_scale = 1.0f / sqrtf((float)head_dim);
        float* xsum_ptr = (M == 1) ? d_xsum_ : nullptr;

        // 1. Token embedding + parameter-free RMSNorm (exact match to muse-glimmer.cpp!) -> FP32 residual d_hidden_
        kernel_embed_q4k<true, float><<<M, 256, 0, stream_>>>(d_tok_embd_, d_tok_ids_, d_hidden_, n_embd, rms_eps);
        // 2. Layer 0 pre-attn RMSNorm (+ fused x_sum when M==1)
        kernel_rms_norm<float><<<M, 256, 0, stream_>>>(d_hidden_, layers_[0].attn_norm, d_xnorm_, xsum_ptr, n_embd, rms_eps);

        if (profile) profile->mark(StageTimes::Embed);
        int next_tap = 0;
        for (int il = 0; il < n_layers; ++il) {
            const auto& L = layers_[il];

            // Capture target residual BEFORE layer `il` for DFlash-2 (target_layers = [2, 14, 26, 38, 50])
            if (extract_taps && has_dflash && next_tap < 5 && il == df_target_layers[next_tap]) {
                kernel_pack_dflash_tap<<<dim3((n_embd + 255) / 256, M), 256, 0, stream_>>>(
                    d_hidden_, d_df_feats_, M, n_embd, next_tap);
                next_tap++;
            }

            // Fused Q+K+V+Gate [6656 -> 8704]
            launch_q4k_linear<__half>(L.qkvg_w, d_xnorm_, d_qkvg_, M, 8704, n_embd, xsum_ptr, nullptr, stream_,
                                     BATCH && M==16 && batch_layout_.width>16,(BATCH ? blocks==0 : use_tail),
                                         BATCH && !blocks && batch_layout_.width<=8);

            if (profile) profile->mark(StageTimes::Qkvg);

            // Local layers use rotary positions. Full layers use NoPE and
            // can store compressed KV. Share the tiled attention path for
            // single-token, speculative and prompt queries.
            const int rope_mode = L.is_swa ? ROPE_NORM : ROPE_NONE;
            const bool layer_tail = L.is_swa ? use_tail : false;
            const int window = L.is_swa ? swa_window : 0;

            auto attend = [&](const auto* k, const auto* v) {
                if constexpr (BATCH) {
                    batch_attention(d_q_rot_,k,v,d_attn_out_,d_attn_pm_,d_attn_pl_,d_attn_pO_,
                                    d_batch_,M,L.cache_stride,L.ring_cap,window,
                                    start_pos,attn_scale,d_qkvg_,xsum_ptr,stream_,batch_layout_.width,blocks,longest);
                } else {
                    // Feed-forward activations do not overlap attention.
                    // Reuse that storage for transposed K,V when the
                    // long-context projection backup is absent or smaller.
                    const size_t ff_bytes=size_t(prefill_chunk)*n_ff*sizeof(__half);
                    const bool use_backup=scratch && scratch->device && scratch->size>ff_bytes;
                    target_attention(d_q_rot_,k,v,d_attn_out_,d_attn_pm_,d_attn_pl_,d_attn_pO_,
                                     d_step_meta_,M,L.cache_stride,L.ring_cap,start_pos,window,
                                     layer_tail,attn_scale,d_qkvg_,xsum_ptr,stream_,
                                     use_backup ? scratch->device : static_cast<void*>(d_ffn_act_),
                                     use_backup ? scratch->size : ff_bytes,section_floor,use_tail,
                                     size_t(max_partial_rows)*n_heads*head_dim*sizeof(float));
                }
            };
            auto quantized = [&]<typename Cache>() {
                auto* k = reinterpret_cast<Cache*>(L.k_cache);
                auto* v = reinterpret_cast<Cache*>(L.v_cache);
                kernel_qk_norm_kv_write_quantized<BATCH><<<dim3(n_heads + n_kv_heads, M), 32, 0, stream_>>>(
                    d_qkvg_, L.attn_q_norm, L.attn_k_norm, d_q_rot_, k, v,
                    d_step_meta_, M, 8704, n_heads, n_kv_heads, L.cache_stride, rms_eps, d_batch_);
                attend(k,v);
            };
            if (!L.is_swa && cache_format==CacheFormat::Q4) quantized.template operator()<KvQ4Slot>();
            else if (!L.is_swa && cache_format==CacheFormat::Q6) quantized.template operator()<KvQ6Slot>();
            else if (!L.is_swa && cache_format==CacheFormat::Q8) quantized.template operator()<KvQ8Slot>();
            else {
                if (use_graph_meta) {
                    kernel_qk_norm_rope_kv_write_g<BATCH><<<dim3(n_heads + n_kv_heads, M), 32, 0, stream_>>>(
                        d_qkvg_, L.attn_q_norm, L.attn_k_norm, d_q_rot_, L.k_cache, L.v_cache,
                        d_step_meta_, M, 8704, n_heads, n_kv_heads,
                        L.cache_stride, L.ring_cap, layer_tail, rope_mode, rope_theta, rms_eps, d_batch_);
                } else {
                    kernel_qk_norm_rope_kv_write<<<dim3(n_heads + n_kv_heads, M), 32, 0, stream_>>>(
                        d_qkvg_, L.attn_q_norm, L.attn_k_norm, d_q_rot_, L.k_cache, L.v_cache,
                        M, 8704, n_heads, n_kv_heads, start_pos,
                        L.cache_stride, L.ring_cap, layer_tail, rope_mode, rope_theta, rms_eps,rope_origin);
                }
                attend(L.k_cache, L.v_cache);
            }

            if (profile) profile->mark(L.is_swa ? StageTimes::Local : StageTimes::Full);

            launch_q4k_linear<__half>(L.attn_o_w, d_attn_out_, d_sub_out_, M, n_embd, 4096, xsum_ptr, nullptr, stream_,false,(BATCH ? blocks==0 : use_tail));
            if (M == 1) {
                kernel_add_and_norm_m1_vec<<<1, 1024, 0, stream_>>>(
                    d_hidden_, d_sub_out_, L.post_attn_norm, L.ffn_norm, d_hidden_, d_xnorm_, xsum_ptr,
                    n_embd, post_norm_eps, rms_eps);
            } else {
                kernel_add_and_norm<__half, 8><<<M, 256, 0, stream_>>>(
                    d_hidden_, d_sub_out_, L.post_attn_norm, L.ffn_norm, d_hidden_, d_xnorm_, xsum_ptr,
                    n_embd, post_norm_eps, rms_eps);
            }

            if (profile) profile->mark(StageTimes::Project);
            const float* next_norm_w = (il + 1 < n_layers) ? layers_[il + 1].attn_norm : d_output_norm_;
            if (M == 1) {
                const Q4KTile* w_up = L.ffn_gate_up_w + (size_t)(n_ff / 32) * (n_embd / 256);
                float* xsum_ffn_ptr = d_xsum_ + 256;
                kernel_q4k_m1_ffn_gate_up_swiglu<4, true><<<n_ff / 32, 128, 0, stream_>>>(
                    L.ffn_gate_up_w, w_up, d_xnorm_, xsum_ptr, d_ffn_act_, xsum_ffn_ptr, n_ff, n_embd / 256);
                if (profile) profile->mark(StageTimes::GateUp);
                launch_q4k_linear<__half>(L.ffn_down_w, d_ffn_act_, d_sub_out_, 1, n_embd, n_ff, xsum_ffn_ptr, nullptr, stream_);
                kernel_add_and_norm_m1_vec<<<1, 1024, 0, stream_>>>(
                    d_hidden_, d_sub_out_, L.post_ffw_norm, next_norm_w, d_hidden_, d_xnorm_, xsum_ptr,
                    n_embd, post_norm_eps, rms_eps);
            } else if (M >= 64 && (M>256 || !(BATCH ? blocks==0 : use_tail))) {
                const Q4KTile* w_up = L.ffn_gate_up_w + (size_t)(n_ff / 32) * (n_embd / 256);
                if (M>=512 && M%64==0 && n_ff%128==0 && int64_t(M)*n_ff<=INT32_MAX) {
                    kernel_q4k_wmma_regB_ldsA_vec<1,8,4,__half,true,true,true>
                        <<<dim3(M/64,n_ff/128),256,0,stream_>>>(
                            L.ffn_gate_up_w,d_xnorm_,d_ffn_act_,M,n_ff,n_embd);
                } else {
                    launch_q4k_linear<__half>(L.ffn_gate_up_w, d_xnorm_, d_ffn_gu_, M, n_ff, n_embd, nullptr, nullptr, stream_,false,(BATCH ? blocks==0 : use_tail));
                    launch_q4k_linear<__half>(w_up, d_xnorm_, d_ffn_gu_ + (size_t)M * n_ff, M, n_ff, n_embd, nullptr, nullptr, stream_,false,(BATCH ? blocks==0 : use_tail));
                    kernel_swiglu_fused<<<dim3(n_ff / 256, M), 256, 0, stream_>>>(
                        d_ffn_gu_, d_ffn_gu_ + (size_t)M * n_ff, d_ffn_act_, nullptr, M, n_ff, n_ff);
                }
                if (profile) profile->mark(StageTimes::GateUp);
                launch_q4k_linear<__half>(L.ffn_down_w, d_ffn_act_, d_sub_out_, M, n_embd, n_ff, nullptr, nullptr, stream_,false,(BATCH ? blocks==0 : use_tail));
                kernel_add_and_norm<__half, 8><<<M, 256, 0, stream_>>>(
                    d_hidden_, d_sub_out_, L.post_ffw_norm, next_norm_w, d_hidden_, d_xnorm_, nullptr,
                    n_embd, post_norm_eps, rms_eps);
            } else {
                const bool compact=BATCH && M==16 && batch_layout_.width>16;
                const bool narrow=BATCH && !blocks && batch_layout_.width<=8;
                if (!launch_q4k_split_gate(L.ffn_gate_up_w,d_xnorm_,d_ffn_act_,M,n_ff,n_embd,
                                           stream_,compact,narrow)) {
                    launch_q4k_linear<__half>(L.ffn_gate_up_w, d_xnorm_, d_ffn_gu_, M, 2 * n_ff, n_embd, xsum_ptr, nullptr, stream_,
                                             compact,(BATCH ? blocks==0 : use_tail),
                                             narrow);
                    kernel_swiglu_fused<<<dim3(n_ff / 256, M), 256, 0, stream_>>>(
                        d_ffn_gu_, d_ffn_gu_ + n_ff, d_ffn_act_, xsum_ptr, M, n_ff, 2 * n_ff);
                }
                if (profile) profile->mark(StageTimes::GateUp);
                launch_q4k_linear<__half>(L.ffn_down_w, d_ffn_act_, d_sub_out_, M, n_embd, n_ff, xsum_ptr, nullptr, stream_,false,(BATCH ? blocks==0 : use_tail));
                kernel_add_and_norm<__half, 8><<<M, 256, 0, stream_>>>(
                    d_hidden_, d_sub_out_, L.post_ffw_norm, next_norm_w, d_hidden_, d_xnorm_, xsum_ptr,
                    n_embd, post_norm_eps, rms_eps);
            }
            if (profile) profile->mark(StageTimes::Down);
        }
        if constexpr (BATCH)
            if (extract_taps && has_dflash) inject_dflash_context<true>(d_df_feats_,start_pos,M);
    }

    void sample_logits_gpu(int M, const SamplingParams& sp, int32_t* d_out, const float* scores = nullptr,
                           const BatchStep* batch=nullptr) {
        auto select = [&]<int K>() {
            select_logits<K>(scores ? scores : d_logits_, d_topk_s1_, d_out, nullptr,
                    M, n_vocab, logit_scale, logit_softcap, true, sp.temperature, sp.top_p,
                    sp.seed, d_step_meta_, sp.top_k, stream_,batch,sp.gumbel);
        };
        if (sp.temperature <= 0 || sp.top_k == 1) select.operator()<1>();
        else if (sp.top_k <= 16) select.operator()<16>();
        else if (sp.top_k <= 32) select.operator()<32>();
        else select.operator()<64>();
    }

    // Graph topology depends only on the tile size and the key-range
    // schedule. Exact position and branch masks are uploaded in StepMeta.
    template<bool BATCH=false>
    hipGraphExec_t target_graph(int M, int pos) {
        const int tier=M>=128 && pos<prepared_verify_limit ? 3 : pos<32768 ? 0 : pos<131072 ? 1 : 2;
        const int key=BATCH ? BatchStep::graph_key(M,pos) : -(tier*verifier_rows+M);
        auto it=target_graphs_.find(key);
        if (it!=target_graphs_.end()) return it->second;
        if constexpr (BATCH) {
            // A resident worker may see any queue width. Keep graph
            // storage bounded as widths and prefix ranges change.
            if (target_graphs_.size()>=16) {
                auto victim=target_graphs_.begin();
                PERIGEE_HIP_CHECK(hipGraphExecDestroy(victim->second));
                target_graphs_.erase(victim);
            }
        }
        hipGraph_t graph = nullptr;
        hipGraphExec_t exec = nullptr;
        PERIGEE_HIP_CHECK(hipStreamBeginCapture(stream_,hipStreamCaptureModeGlobal));
        run_target_layers<BATCH>(M,pos,!BATCH && M>1,has_dflash,true);
        if (BATCH || M<=logits_rows)
            launch_q4k_linear<float>(d_lm_head_,d_xnorm_,d_logits_,M,n_vocab,n_embd,
                                     M==1 ? d_xsum_ : nullptr,nullptr,stream_,BATCH && M==16 && batch_layout_.width>16,false,BATCH && batch_layout_.width<=8);
        PERIGEE_HIP_CHECK(hipStreamEndCapture(stream_,&graph));
        PERIGEE_HIP_CHECK(hipGraphInstantiate(&exec,graph,nullptr,nullptr,0));
        PERIGEE_HIP_CHECK(hipGraphDestroy(graph));
        target_graphs_[key]=exec;
        return exec;
    }

    void propose_batch(const BatchStep& step,const int32_t* ids,BatchForecast* guesses,int width) {
        BatchDraft draft;
        if(!draft.prepare(step,ids,guesses,width,df_mask_token_id)) return;
        const int n=draft.pack.rows;
        const int key=32+n;
        const size_t bytes=n*sizeof(int32_t);
        if(use_hip_graph && !draft_graphs_.contains(key)) capture_draft_graph<true>(n);
        PERIGEE_HIP_CHECK(hipMemcpyAsync(d_tok_ids_,draft.tokens,bytes,hipMemcpyHostToDevice,stream_));
        PERIGEE_HIP_CHECK(hipMemcpyAsync(d_batch_,&draft.pack,draft.bytes(),hipMemcpyHostToDevice,stream_));
        if(use_hip_graph) {
            PERIGEE_HIP_CHECK(hipGraphLaunch(draft_graphs_.at(key),stream_));
        } else run_dflash2_draft_body<true>(n,false);
        PERIGEE_HIP_CHECK(hipMemcpyAsync(draft.tokens,d_df_draft_out_,bytes,hipMemcpyDeviceToHost,stream_));
        PERIGEE_HIP_CHECK(hipStreamSynchronize(stream_));
        draft.distribute(guesses,n_vocab);
    }

    template<bool PACKED=false>
    void run_dflash2_draft_body(int n_draft, bool tree) {
        const int B = PACKED ? n_draft : n_draft+1;
        const BatchStep* pack=PACKED ? d_batch_ : nullptr;
        const float attn_scale = 1.0f / sqrtf((float)head_dim);
        const int splits = 12;

        kernel_embed_q4k<false, float><<<B, 256, 0, stream_>>>(d_tok_embd_, d_tok_ids_, d_df_hidden_, n_embd, rms_eps);

        for (int il = 0; il < df_layers; ++il) {
            const auto& DL = df_layer_w_[il];
            kernel_rms_norm<float><<<B, 256, 0, stream_>>>(d_df_hidden_, DL.attn_norm, d_df_xnorm_, nullptr, n_embd, rms_eps);
            launch_draft_projection(DL.attn_conv_proj, d_df_xnorm_, d_df_conv_dyn_, B, 1664, n_embd, stream_);
            kernel_dflash2_conv<__half, __half, PACKED><<<dim3((n_embd + 255) / 256, B), 256, 0, stream_>>>(
                d_df_xnorm_, d_df_conv_dyn_, DL.attn_conv_base, d_df_conv_out_h_, B, n_embd, 0, pack);
            launch_q4k_linear<__half>(DL.qkv_w, d_df_conv_out_h_, d_qkvg_, B, 6144, n_embd, nullptr, nullptr, stream_);
            kernel_qk_norm_rope_kv_write_g<PACKED><<<dim3(n_heads + df_kv_heads, B), 32, 0, stream_>>>(
                d_qkvg_, DL.attn_q_norm, DL.attn_k_norm, d_q_rot_, DL.k_cache, DL.v_cache,
                d_step_meta_, B, 6144, n_heads, df_kv_heads, swa_stride, swa_ring_cap, /*use_tail=*/true,
                ROPE_NEOX, rope_theta, rms_eps,pack);
            kernel_wmma_attention<4,16,true,false,true,__half,PACKED,PACKED>
                    <<<dim3(PACKED?8:1, n_heads/4, splits), 128, 0, stream_>>>(
                d_q_rot_, DL.k_cache, DL.v_cache, nullptr, d_attn_pm_, d_attn_pl_, d_attn_pO_,
                PACKED?nullptr:d_step_meta_, B, n_heads, df_kv_heads, swa_stride, swa_ring_cap,
                0, df_swa_window, /*use_tail=*/true, attn_scale, nullptr,pack);
            kernel_flash_attn_merge<<<dim3(n_heads, B), 128, 0, stream_>>>(
                d_attn_pm_, d_attn_pl_, d_attn_pO_, d_attn_out_, B, n_heads, splits);
            launch_q4k_linear<__half>(DL.attn_o_w, d_attn_out_, d_sub_out_, B, n_embd, 4096, nullptr, nullptr, stream_);
            kernel_dflash2_conv<__half, float, PACKED><<<dim3((n_embd + 255) / 256, B), 256, 0, stream_>>>(
                d_sub_out_, d_df_conv_dyn_, DL.attn_conv_base, d_df_conv_out_f_, B, n_embd, 1, pack);
            kernel_residual_add<float><<<dim3((n_embd + 255) / 256, B), 256, 0, stream_>>>(d_df_hidden_, d_df_conv_out_f_, B, n_embd);

            kernel_rms_norm<float><<<B, 256, 0, stream_>>>(d_df_hidden_, DL.ffn_norm, d_df_xnorm_, nullptr, n_embd, rms_eps);
            launch_draft_projection(DL.ffn_conv_proj, d_df_xnorm_, d_df_conv_dyn_, B, 1664, n_embd, stream_);
            kernel_dflash2_conv<__half, __half, PACKED><<<dim3((n_embd + 255) / 256, B), 256, 0, stream_>>>(
                d_df_xnorm_, d_df_conv_dyn_, DL.ffn_conv_base, d_df_conv_out_h_, B, n_embd, 0, pack);
            if (!launch_q4k_split_gate(DL.ffn_gate_up_w,d_df_conv_out_h_,d_ffn_act_,B,n_ff,n_embd,stream_)) {
                launch_q4k_linear<__half>(DL.ffn_gate_up_w, d_df_conv_out_h_, d_ffn_gu_, B, 2 * n_ff, n_embd, nullptr, nullptr, stream_);
                kernel_swiglu_fused<<<dim3(n_ff / 256, B), 256, 0, stream_>>>(
                    d_ffn_gu_, d_ffn_gu_ + n_ff, d_ffn_act_, nullptr, B, n_ff, 2 * n_ff);
            }
            launch_q4k_linear<__half>(DL.ffn_down_w, d_ffn_act_, d_sub_out_, B, n_embd, n_ff, nullptr, nullptr, stream_);
            kernel_dflash2_conv<__half, float, PACKED><<<dim3((n_embd + 255) / 256, B), 256, 0, stream_>>>(
                d_sub_out_, d_df_conv_dyn_, DL.ffn_conv_base, d_df_conv_out_f_, B, n_embd, 1, pack);
            kernel_residual_add<float><<<dim3((n_embd + 255) / 256, B), 256, 0, stream_>>>(d_df_hidden_, d_df_conv_out_f_, B, n_embd);
        }

        kernel_rms_norm<float><<<n_draft, 256, 0, stream_>>>(
            d_df_hidden_ + (PACKED?0:n_embd), d_df_out_norm_, d_df_xnorm_, nullptr, n_embd, rms_eps);
        launch_q4k_linear<float>(d_lm_head_, d_df_xnorm_, d_logits_, n_draft, n_vocab, n_embd, nullptr, nullptr, stream_);

        select_logits<16>(d_logits_, d_topk_s1_, d_df_cand_ids_, d_df_cand_vals_,
                n_draft, n_vocab, 0, 0, false, 0, 1, 0, nullptr, 16, stream_);

        launch_draft_projection(d_df_sel_hidden_, d_df_xnorm_, d_df_about_, n_draft, df_selector_rank, n_embd, stream_);
        // Tree mode already evaluates all predecessor pairs. Never run
        // the serial greedy walk as well, especially with host tables.
        if (tree) {
            kernel_dflash_tree_scores<<<dim3(16,n_draft),256,0,stream_>>>(
                d_df_cand_ids_,d_df_cand_vals_,d_df_about_,d_df_sel_prev_,d_df_sel_next_,
                d_tok_ids_,d_tree_scores_);
            return;
        }
        kernel_dflash2_bigram_walk<PACKED><<<PACKED?8:1, 256, 0, stream_>>>(
            d_df_cand_ids_, d_df_cand_vals_, d_df_about_, d_df_sel_prev_, d_df_sel_next_,
            d_tok_ids_, n_draft, d_step_meta_, d_df_draft_out_, d_df_draft_len_,pack);
    }

    template<bool PACKED=false>
    void capture_draft_graph(int n_draft, bool tree = false) {
        hipGraph_t graph = nullptr;
        hipGraphExec_t exec = nullptr;
        PERIGEE_HIP_CHECK(hipStreamBeginCapture(stream_, hipStreamCaptureModeGlobal));
        run_dflash2_draft_body<PACKED>(n_draft,tree);
        PERIGEE_HIP_CHECK(hipStreamEndCapture(stream_, &graph));
        PERIGEE_HIP_CHECK(hipGraphInstantiate(&exec, graph, nullptr, nullptr, 0));
        PERIGEE_HIP_CHECK(hipGraphDestroy(graph));
        draft_graphs_[PACKED ? 32+n_draft : n_draft + (tree ? 16 : 0)] = exec;
    }

    TokenLookup turn_lookup_;
    hipStream_t stream_ = nullptr;
    std::unordered_map<int, hipGraphExec_t> target_graphs_;
    std::unordered_map<int, hipGraphExec_t> draft_graphs_;

    // Target model weights
    BlockQ4K* d_tok_embd_    = nullptr;
    BlockQ4K* h_tok_embd_    = nullptr;
    Q4KTile*  d_lm_head_     = nullptr;
    float*    d_output_norm_ = nullptr;
    std::vector<MuseLayerWeights> layers_;
    int       n_swa_layers_  = 0;
    int prompt_logits_row_ = 0;
    float* d_turn_logits_ = nullptr;
    int turn_len_ = 0, turn_floor_ = 0, turn_vectors_ = 0, ring_rows_ = 0;
    bool turn_saved_ = false;
    RewindIndex rewind_;
    std::array<KvSnapshot,RewindIndex::max_slots> rewind_frames_;
    std::vector<__half*> ring_addresses_;
    __half** d_ring_rows_ = nullptr;
    uint4* d_turn_ = nullptr;
    KvSnapshot prefill_weights_; // private pinned storage, never in the session pool
    CacheRows*   d_cache_rows_ = nullptr;
    DraftScores* d_tree_scores_ = nullptr;
    __half**  d_swa_k_ptrs_  = nullptr;
    __half**  d_swa_v_ptrs_  = nullptr;

    // DFlash-2 weights
    Q4KTile*  d_df_fc_w_       = nullptr;
    float*    d_df_enc_norm_   = nullptr;
    float*    d_df_out_norm_   = nullptr;
    uint16_t* d_df_sel_hidden_ = nullptr;
    uint16_t* h_sel_prev_      = nullptr;
    uint16_t* h_sel_next_      = nullptr;
    uint16_t* d_df_sel_prev_   = nullptr;
    uint16_t* d_df_sel_next_   = nullptr;
    std::vector<DFlashLayerWeights> df_layer_w_;

    // Reusable scratch buffers
    int32_t*  d_tok_ids_      = nullptr;
    StepMeta* d_step_meta_    = nullptr;
    float*    d_hidden_       = nullptr;
    __half*   d_xnorm_        = nullptr;
    __half*   d_sub_out_      = nullptr;
    __half*   d_qkvg_         = nullptr;
    __half*   d_q_rot_        = nullptr;
    __half*   d_attn_out_     = nullptr;
    __half*   d_ffn_gu_       = nullptr;
    __half*   d_ffn_act_      = nullptr;
    float*    d_xsum_         = nullptr;
    float*    d_attn_pm_      = nullptr;
    float*    d_attn_pl_      = nullptr;
    float*    d_attn_pO_      = nullptr;
    float*    d_logits_       = nullptr;
    TopKPair* d_topk_s1_      = nullptr;
    int32_t*  d_sampled_ids_  = nullptr;

    // DFlash-2 scratch buffers
    __half*   d_df_feats_      = nullptr;
    float*    d_df_hidden_     = nullptr;
    __half*   d_df_xnorm_      = nullptr;
    float*    d_df_conv_dyn_   = nullptr;
    __half*   d_df_conv_out_h_ = nullptr;
    float*    d_df_conv_out_f_ = nullptr;
    int32_t*  d_df_cand_ids_   = nullptr;
    float*    d_df_cand_vals_  = nullptr;
    float*    d_df_about_      = nullptr;
    int32_t*  d_df_draft_out_  = nullptr;
    int32_t*  d_df_draft_len_  = nullptr;
};

} // namespace perigee
