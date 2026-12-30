#pragma once

#include "gguf.hpp"
#include <algorithm>
#include <cstdint>
#include <cstdlib>

namespace perigee {

enum class CacheFormat { Fp16, Q8, Q6, Q4 };

constexpr bool valid_prefill_chunk(int rows) {
    return rows==512 || rows==1024 || rows==2048;
}

constexpr CacheFormat default_cache(int context) {
    if (context > 524288) return CacheFormat::Q4;
    if (context > 262144) return CacheFormat::Q6;
    if (context > 131072) return CacheFormat::Q8;
    return CacheFormat::Fp16;
}

constexpr int cache_row_bytes(CacheFormat f) {
    switch (f) {
        case CacheFormat::Q4: return 72;
        case CacheFormat::Q6: return 104;
        case CacheFormat::Q8: return 144;
        default: return 256;
    }
}

constexpr const char* cache_name(CacheFormat f) {
    switch (f) {
        case CacheFormat::Q4: return "Q4";
        case CacheFormat::Q6: return "Q6";
        case CacheFormat::Q8: return "Q8_0";
        default: return "FP16";
    }
}

// Assumes check_muse_layout has validated the fixed model geometry. Q4_K
// repacking is byte-neutral. Round workspace up to include the upload stage,
// reduction buffers and per-graph arguments. Excludes the driver, graph
// instances and any lazily allocated checkpoints.
// A long input can temporarily reuse the output projection. The
// projection is immutable. Preserve its repacked bytes on the host,
// then restore once before generation. 513 MiB covers a half-band
// of a 1M-token prompt plus the staggered tile boundaries.
constexpr uint64_t prefill_backup(int context) {
    return context<=32768 ? 0 :
        std::min<uint64_t>(uint64_t(context+15)/16*16384,513ull*1024*1024);
}

struct ContextPlan {
    static constexpr uint64_t MiB = 1024 * 1024;
    uint64_t weights = 0, mapped = 0, full = 0, sliding = 0, workspace = 0;
    uint64_t device_bytes() const { return weights + full + sliding + workspace; }

    ContextPlan(const GgufFile& target, const GgufFile* draft, int context,
                CacheFormat cache, bool host_embeddings, unsigned stride, int parallel = 0, int feature_layers=0, int chunk=512) {
        auto add_weights = [&](const GgufFile& file) {
            for (const auto& t : file.tensors()) {
                if (feature_layers) {
                    if (t.name=="output.weight") continue;
                    if (t.name.starts_with("blk.") && std::atoi(t.name.c_str()+4)>=feature_layers) continue;
                }
                bool sparse = t.name == "token_embd.weight" ||
                              t.name == "selector_predecessor.weight" ||
                              t.name == "selector_successor.weight";
                (host_embeddings && sparse ? mapped : weights) += t.n_bytes();
            }
        };
        add_weights(target);
        if (draft) add_weights(*draft);
        const uint64_t groups=feature_layers ? feature_layers/4 : 13;
        full = groups * 2 * 2 * context * cache_row_bytes(cache);
        sliding = (groups * 3 * 2 + (draft ? 5 * 8 : 0)) * 2 * stride * 256;
        // 48 MiB shared by attention, FFN and logits. Add the independent
        // 32.5 MiB of target feature taps only when the draft model is loaded.
        workspace = (draft ? 192 : 160) * MiB;
        // Logits share the attention workspace. The 99 top-k partitions
        // also need 64 score-ID pairs each, for every additional row.
        parallel=std::max(64,parallel);
        if (parallel>32) {
            const uint64_t logits=uint64_t(parallel)*202048*4;
            if(logits>48*MiB) workspace+=logits-48*MiB;
            workspace+=(uint64_t(parallel-32)*99*64*8+MiB-1)/MiB*MiB;
        }
        // Each 512-row increment adds activation and attention workspace.
        if (chunk>512) workspace += (chunk/512-1)*(draft ? 148 : 116)*MiB;
    }
};

} // namespace perigee
