#pragma once

#include "gguf.hpp"
#include <cmath>
#include <initializer_list>

namespace perigee {

// These kernels have compile-time head sizes, fused strides and selector
// geometry. Reject mismatches before staging a single tensor onto the GPU.
inline bool check_muse_layout(const GgufFile& file, bool draft, int context) {
    const std::string arch = draft ? "dflash" : "muse-glimmer";
    auto bad = [&](const std::string& what) {
        std::fprintf(stderr,"Perigee: unsupported %s model or tensor: %s\n",arch.c_str(),what.c_str());
        return false;
    };
    auto key = [&](const std::string& name) { return arch+"."+name; };
    if (file.get_str("general.architecture") != arch) return bad("general.architecture");
    if (context < 1 || file.get_u32(key("context_length")) < (uint32_t)context)
        return bad("context_length");
    const int blocks = draft ? 5 : 52;
    const int kv = draft ? 8 : 2;
    auto dim = [&](const char* name,uint32_t size) { return file.get_u32(key(name)) == size; };
    if (!dim("embedding_length",6656) || !dim("feed_forward_length",19968) ||
        !dim("block_count",blocks) || !dim("attention.head_count",32) ||
        !dim("attention.head_count_kv",kv) || !dim("attention.key_length",128) ||
        !dim("attention.value_length",128) || !dim("attention.sliding_window",2048))
        return bad("attention or feedforward dimensions");
    auto positive = [&](const std::string& k) {
        float x=file.get_f32(key(k));
        return std::isfinite(x) && x>0;
    };
    if (!positive("attention.layer_norm_rms_epsilon") || !positive("rope.freq_base"))
        return bad("normalization or rotary constants");
    if (file.has_kv(key("attention.sliding_window_pattern"))) {
        const auto& pattern=file.kv(key("attention.sliding_window_pattern")).arr_bool;
        if (pattern.size() != (size_t)blocks) return bad("sliding window layer count");
        for (int i=0; i<blocks; ++i)
            if (bool(pattern[i]) != (draft || i%4 != 3)) return bad("sliding window pattern");
    }
    auto tensor = [&](const std::string& name,GgmlType type,std::initializer_list<uint64_t> dims) {
        auto p=file.find_tensor(name);
        return (p && p->type==type && p->n_dims==dims.size() &&
                std::equal(dims.begin(),dims.end(),p->ne)) || bad(name);
    };
    constexpr auto q=GgmlType::Q4_K, f=GgmlType::F32, b=GgmlType::BF16;
    if (!tensor("output_norm.weight",f,{6656})) return false;
    if (draft) {
        if (!dim("block_size",16) || !dim("selector_rank",256) || !dim("selector_top_k",16) ||
            !dim("conv_group_size",16) || !dim("conv_kernel_size",2) ||
            file.get_u32("tokenizer.ggml.mask_token_id")>=202048 ||
            !file.has_kv(key("target_layers"))) return bad("DFlash configuration");
        const auto& taps=file.kv(key("target_layers"));
        if (taps.arr_u64.size()!=5 && taps.arr_i64.size()!=5) return bad("target_layers");
        for (int i=0; i<5; ++i) {
            auto layer=taps.arr_u64.empty() ? (uint64_t)taps.arr_i64[i] : taps.arr_u64[i];
            if (layer!=2+12u*i) return bad("target_layers");
        }
        if (!tensor("fc.weight",q,{33280,6656}) || !tensor("enc.output_norm.weight",f,{6656}) ||
            !tensor("selector_hidden.weight",b,{6656,256}) ||
            !tensor("selector_predecessor.weight",b,{256,202048}) ||
            !tensor("selector_successor.weight",b,{256,202048})) return false;
    } else {
        if (!dim("vocab_size",202048) || file.get_str("tokenizer.ggml.pre")!="inkling2" ||
            !file.has_kv("tokenizer.ggml.tokens") || file.kv("tokenizer.ggml.tokens").arr_str.size()!=202048 ||
            file.get_u32("tokenizer.ggml.bos_token_id")!=200000 ||
            file.get_u32("tokenizer.ggml.eos_token_id")!=200001 ||
            file.get_u32("tokenizer.ggml.eot_token_id")!=200008)
            return bad("Inkling2 vocabulary");
        if (!positive("logit_scale") || !positive("final_logit_softcapping")) return bad("logit constants");
        if (!tensor("token_embd.weight",q,{6656,202048}) || !tensor("output.weight",q,{6656,202048}))
            return false;
    }
    for (int i=0; i<blocks; ++i) {
        auto p="blk."+std::to_string(i)+".";
        for (const auto* name : {"attn_norm.weight","ffn_norm.weight"})
            if (!tensor(p+name,f,{6656})) return false;
        for (const auto* name : {"attn_q_norm.weight","attn_k_norm.weight"})
            if (!tensor(p+name,f,{128})) return false;
        for (const auto* name : {"attn_k.weight","attn_v.weight"})
            if (!tensor(p+name,q,{6656,uint64_t(kv*128)})) return false;
        for (const auto* name : {"ffn_gate.weight","ffn_up.weight"})
            if (!tensor(p+name,q,{6656,19968})) return false;
        if (!tensor(p+"attn_q.weight",q,{6656,4096}) ||
            !tensor(p+"attn_output.weight",q,{4096,6656}) ||
            !tensor(p+"ffn_down.weight",q,{19968,6656})) return false;
        if (draft) {
            for (const auto* name : {"attn","ffn"})
                if (!tensor(p+name+"_conv_base",f,{6656,2,2}) ||
                    !tensor(p+name+"_conv_proj.weight",b,{6656,1664})) return false;
        } else if (!tensor(p+"attn_gate.weight",q,{6656,4096}) ||
                   !tensor(p+"post_attention_norm.weight",f,{6656}) ||
                   !tensor(p+"post_ffw_norm.weight",f,{6656})) return false;
    }
    return true;
}

} // namespace perigee
