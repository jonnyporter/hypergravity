#pragma once
// Offline evaluation, never linked into the chat executable.
#include "muse_engine.hip"
#include <stdexcept>

namespace perigee {

struct ScorePart {
    double partition;
    float best, truth;
    int arg;
};

// Muse caps logits at 20, so sums of exponentials fit comfortably in
// double precision. Sum only other labels and use log1p on their odds.
// Subtracting a large true logit from log(sum) can produce a negative
// loss for very confident predictions due to rounding of expf(truth).
__global__ void score_block(const float* logits, int vocab, float scale, float cap,
                            const int32_t* labels, ScorePart* parts) {
    constexpr int N=256;
    __shared__ ScorePart buf[N];
    const int row=blockIdx.y, lane=threadIdx.x;
    ScorePart acc{0.,-INFINITY,0.f,INT_MAX};
    for (int id=lane+blockIdx.x*N; id<vocab; id+=gridDim.x*N) {
        float raw=logits[row*vocab+id]*scale;
        float v=cap*tanhf(raw/cap);
        if (id!=labels[row]) acc.partition+=exp(double(v));
        if (v>acc.best) { acc.best=v; acc.arg=id; }
        if (id==labels[row]) acc.truth=v;
    }
    buf[lane]=acc;
    __syncthreads();
    for (int step=N/2; step; step>>=1) {
        if (lane<step) {
            const auto& other=buf[lane+step];
            auto& x=buf[lane];
            x.partition+=other.partition;
            x.truth+=other.truth;
            if (other.best>x.best || (other.best==x.best && other.arg<x.arg)) {
                x.best=other.best;
                x.arg=other.arg;
            }
        }
        __syncthreads();
    }
    if (!lane) parts[row*gridDim.x+blockIdx.x]=buf[0];
}

struct TeacherForcing {
    static JsonVal score(PerigeeEngine& eng, const std::vector<int32_t>& ids, int tail, bool report_gap = false) {
        const int length=int(ids.size())-1;
        if (length<1 || length>eng.max_ctx || tail<1 || tail>eng.prefill_chunk)
            throw std::invalid_argument("invalid evaluation shape");
        constexpr int blocks=32;
        const int chunk=eng.prefill_chunk;
        auto stream=eng.stream_;
        eng.reset_kv();
        auto losses=JsonVal::make_array(), choices=JsonVal::make_array();
        auto gaps=JsonVal::make_array();
        std::vector<ScorePart> parts(tail*blocks);
        ScorePart* device;
        int32_t* labels;
        PERIGEE_HIP_CHECK(hipMalloc(&device,parts.size()*sizeof(ScorePart)));
        PERIGEE_HIP_CHECK(hipMalloc(&labels,chunk*sizeof(int32_t)));
        for (int pos=0; pos<length; pos+=chunk) {
            const int m=std::min(chunk,length-pos);
            StepMeta meta{pos,pos,pos+m,0,0};
            PERIGEE_HIP_CHECK(hipMemcpyAsync(eng.d_step_meta_,&meta,sizeof(meta),hipMemcpyHostToDevice,stream));
            PERIGEE_HIP_CHECK(hipMemcpyAsync(eng.d_tok_ids_,ids.data()+pos,m*4,hipMemcpyHostToDevice,stream));
            PERIGEE_HIP_CHECK(hipMemcpyAsync(labels,ids.data()+pos+1,m*4,hipMemcpyHostToDevice,stream));
            eng.run_target_layers(m,pos,false,false,m==1);
            const int count=std::min(tail,m), start=m-count;
            for (int i=start; i<m; i+=32) {
                int n=std::min(32,m-i);
                auto* x=eng.d_xnorm_+(size_t)i*eng.n_embd;
                if (n==1) kernel_compute_xsum<<<(eng.n_embd/32+255)/256,256,0,stream>>>(
                    x,eng.d_xsum_,1,eng.n_embd);
                launch_q4k_linear<float>(eng.d_lm_head_,x,eng.d_logits_,n,eng.n_vocab,eng.n_embd,
                                         n==1 ? eng.d_xsum_ : nullptr,nullptr,stream);
                score_block<<<dim3(blocks,n),256,0,stream>>>(
                    eng.d_logits_,eng.n_vocab,eng.logit_scale,eng.logit_softcap,labels+i,device+(i-start)*blocks);
            }
            PERIGEE_HIP_CHECK(hipMemcpyAsync(parts.data(),device,(size_t)count*blocks*sizeof(ScorePart),
                                              hipMemcpyDeviceToHost,stream));
            PERIGEE_HIP_CHECK(hipStreamSynchronize(stream));
            for (int i=0; i<count; ++i) {
                ScorePart total{0.,-INFINITY,0.f,INT_MAX};
                for (int j=0; j<blocks; ++j) {
                    const auto& part=parts[i*blocks+j];
                    total.partition+=part.partition;
                    total.truth+=part.truth;
                    if (part.best>total.best || (part.best==total.best && part.arg<total.arg)) {
                        total.best=part.best;
                        total.arg=part.arg;
                    }
                }
                losses.arr.push_back(JsonVal::make_double(std::log1p(total.partition*std::exp(-double(total.truth)))));
                choices.arr.push_back(JsonVal::make_int(total.arg));
                if (report_gap) gaps.arr.push_back(JsonVal::make_double(double(total.best)-total.truth));
            }
        }
        PERIGEE_HIP_CHECK(hipFree(labels));
        PERIGEE_HIP_CHECK(hipFree(device));
        eng.reset_kv();
        auto result=JsonVal::make_object();
        result.set("nll",std::move(losses));
        result.set("top1",std::move(choices));
        if (report_gap) result.set("gap",std::move(gaps));
        return result;
    }
};

} // namespace perigee
