// Native target-only control for the local, pinned llama.cpp b13741 build.
// Feed the same pre-tokenized instructions as the Perigee comparisons.
// Evaluate the common prefix once and restrict direct choices only after
// reading the full logit vector. No server, grammar, HTTP or helper.
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <llama.h>
#include <algorithm>
#include <chrono>
#include <immintrin.h>
#include <bit>
#include <cmath>
#include <filesystem>
#include <iostream>
#include <iomanip>
#include <stdexcept>
#include <vector>
#include <string>
#include <cstdint>

namespace {
using Timer=std::chrono::steady_clock;
double elapsed(Timer::time_point start) {
    return std::chrono::duration<double,std::milli>(Timer::now()-start).count();
}
void require(bool test,const std::string& message) {
    if (!test) throw std::runtime_error(message);
}
std::string utf8(const std::filesystem::path& path) {
    auto data=path.u8string();
    return {data.begin(),data.end()};
}
struct Library {
    HMODULE llama, ggml, base;
    static HMODULE open(const std::filesystem::path& p) {
        HMODULE h=LoadLibraryExW(p.c_str(),nullptr,LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR|LOAD_LIBRARY_SEARCH_DEFAULT_DIRS);
        if (!h) throw std::runtime_error("could not load "+utf8(p)+" error "+std::to_string(GetLastError()));
        return h;
    }
    explicit Library(const std::filesystem::path& dir) :
        llama(open(dir/"llama.dll")),ggml(open(dir/"ggml.dll")),base(open(dir/"ggml-base.dll")) {}
    template<class T> T symbol(const char* name) {
        for (HMODULE handle:{llama,ggml,base})
            if (auto fn=GetProcAddress(handle,name)) return reinterpret_cast<T>(fn);
        throw std::runtime_error(std::string("missing symbol ")+name);
    }
};

// Find the peak while the full vocabulary is streamed from host
// memory. Scan the hot buffer for its first occurrence. SSE2 is
// available on the x64 CPU baseline and preserves first-index ties.
int greedy_id(const float* scores) {
    constexpr int n=202048;
    static_assert(n%16==0);
    __m128 a=_mm_loadu_ps(scores),b=_mm_loadu_ps(scores+4);
    __m128 c=_mm_loadu_ps(scores+8),d=_mm_loadu_ps(scores+12);
    for(int j=16;j<n;j+=16) {
        a=_mm_max_ps(a,_mm_loadu_ps(scores+j));
        b=_mm_max_ps(b,_mm_loadu_ps(scores+j+4));
        c=_mm_max_ps(c,_mm_loadu_ps(scores+j+8));
        d=_mm_max_ps(d,_mm_loadu_ps(scores+j+12));
    }
    a=_mm_max_ps(_mm_max_ps(a,b),_mm_max_ps(c,d));
    a=_mm_max_ps(a,_mm_shuffle_ps(a,a,_MM_SHUFFLE(1,0,3,2)));
    a=_mm_max_ps(a,_mm_shuffle_ps(a,a,_MM_SHUFFLE(2,3,0,1)));
    for(int j=0;j<n;j+=4) {
        unsigned mask=_mm_movemask_ps(_mm_cmpeq_ps(a,_mm_loadu_ps(scores+j)));
        if(mask) return j+std::countr_zero(mask);
    }
    return -1;
}

void test_greedy() {
    std::vector<float> logits(202048,-1.f);
    auto test=[&] {
        require(greedy_id(logits.data())==std::max_element(logits.begin(),logits.end())-logits.begin(),
                "greedy tie mismatch");
    };
    test();
    for(int end:{202047,12448,6111,113,32,31,1}) {
        logits[end]=3.f;
        test();
    }
    for(int i=0;i<8;++i) {
        for(unsigned j=0;j<logits.size();++j)
            logits[j]=float((j*2654435761u>>(i+1))%31973);
        test();
    }
}

struct Job {
    int limit;
    std::vector<int> tokens;
    std::vector<int> output;
    double finished=0;
};
int number(int lo,int hi) {
    int value;
    require(bool(std::cin>>value) && value>=lo && value<=hi,"unexpected bench input");
    return value;
}
template<class T> void array(const std::vector<T>& v) {
    std::cout<<"[";
    for (size_t i=0;i<v.size();++i) std::cout<<(i?",":"")<<v[i];
    std::cout<<"]";
}
} // namespace

int wmain(int argc, wchar_t** argv) try {
    if (argc!=8 && argc!=3) throw std::runtime_error("DLLdir GGUF backend width ubatch host_embeddings backend_sampler");
    const auto dir=std::filesystem::absolute(argv[1]);
    Library lib(dir);
#define API(name) auto name=lib.symbol<decltype(&::name)>(#name)
    API(ggml_backend_load_all_from_path);
    API(ggml_backend_dev_by_name);
    API(ggml_backend_dev_buffer_type);
    API(ggml_backend_dev_by_type);
    API(ggml_backend_dev_description);
    API(llama_backend_init);
    API(llama_model_default_params);
    API(llama_model_load_from_file);
    API(llama_model_get_vocab);
    API(llama_vocab_n_tokens);
    API(llama_vocab_is_eog);
    API(llama_context_default_params);
    API(llama_init_from_model);
    API(llama_get_memory);
    API(llama_memory_seq_rm);
    API(llama_memory_clear);
    API(llama_synchronize);
    API(llama_sampler_chain_default_params);
    API(llama_sampler_chain_init);
    API(llama_sampler_init_greedy);
    API(llama_sampler_chain_add);
    API(llama_sampler_free);
    API(llama_get_sampled_token_ith);
    API(llama_batch_ext_init);
    API(llama_batch_ext_clear);
    API(llama_batch_ext_add_token);
    API(llama_batch_ext_add_seq);
    API(llama_batch_ext_set_pos);
    API(llama_batch_ext_set_output_logits);
    API(llama_process);
    API(llama_get_logits_ith);
    API(llama_batch_ext_free);
    API(llama_free);
    API(llama_model_free);
    API(llama_backend_free);
#undef API
    if (argc==3) {
        require(std::wstring(argv[2])==L"--symbols","expected --symbols");
        test_greedy();
        std::cout<<"b13741 symbols present\n";
        return 0;
    }
    int width=std::stoi(argv[4]),block=std::stoi(argv[5]);
    bool host=std::stoi(argv[6])==1;
    require(width>=1 && width<=64 && block>=128 && block<=1024,"invalid width or microbatch");
    bool sampler=std::stoi(argv[7])==1;
    int job_count=number(1,4096),label_count=number(0,26);
    require(!sampler || !label_count,"backend sampler does not constrain labels");
    std::vector<int> choices(label_count);
    for (int& c:choices) c=number(0,202047);
    std::vector<Job> jobs(job_count);
    int max_length=0;
    int64_t positions=0;
    for (auto& j : jobs) {
        j.limit=number(1,4096);
        j.tokens.resize(number(1,16384));
        positions+=j.tokens.size();
        require(positions<=8*1024*1024 && (!label_count || j.limit==1),"invalid total or output length");
        for(int& id:j.tokens) id=number(0,202047);
        max_length=std::max(max_length,int(j.tokens.size()+j.limit));
    }
    int prefix=int(jobs[0].tokens.size())-1;
    for(const auto& j:jobs) {
        prefix=std::min(prefix,int(j.tokens.size())-1);
        prefix=int(std::mismatch(jobs[0].tokens.begin(),jobs[0].tokens.begin()+prefix,
                                 j.tokens.begin()).first-jobs[0].tokens.begin());
    }
    width=std::min(width,job_count);
    int capacity=std::max(2048,((prefix+width*(max_length-prefix)+255)/256)*256);
    require(capacity<=131072,"control needs a smaller queue");
    const auto load=Timer::now();
    ggml_backend_load_all_from_path(utf8(dir).c_str());
    llama_backend_init();
    std::string backend=utf8(argv[3]);
    auto gpu=ggml_backend_dev_by_name(backend.c_str());
    auto cpu=ggml_backend_dev_by_type(GGML_BACKEND_DEVICE_TYPE_CPU);
    require(gpu && cpu,"backend not loaded");
    std::string desc=ggml_backend_dev_description(gpu);
    require(desc.find("7900 XTX")!=std::string::npos,"unexpected GPU "+desc);
    auto mp=llama_model_default_params();
    ggml_backend_dev_t devices[]={gpu,nullptr};
    mp.devices=devices;
    mp.n_gpu_layers=999;
    mp.split_mode=LLAMA_SPLIT_MODE_NONE;
    llama_model_tensor_buft_override override[]={{"token_embd.weight",ggml_backend_dev_buffer_type(cpu)},
                                               {nullptr,nullptr}};
    if(host) mp.tensor_buft_overrides=override;
    auto* model=llama_model_load_from_file(utf8(argv[2]).c_str(),mp);
    require(model,"could not load target");
    auto* vocab=llama_model_get_vocab(model);
    require(llama_vocab_n_tokens(vocab)==202048,"unexpected vocabulary");
    auto cp=llama_context_default_params();
    cp.n_ctx=capacity;
    cp.n_batch=block;
    cp.n_ubatch=block;
    cp.n_seq_max=width;
    cp.n_threads=cp.n_threads_batch=8;
    cp.flash_attn_type=LLAMA_FLASH_ATTN_TYPE_ENABLED;
    cp.type_k=cp.type_v=GGML_TYPE_F16;
    cp.kv_unified=true;
    cp.swa_full=true;
    cp.offload_kqv=true;
    std::vector<llama_sampler_seq_config> samplers;
    if(sampler) {
        for(int i=0;i<width;i++) {
            auto* chain=llama_sampler_chain_init(llama_sampler_chain_default_params());
            require(chain,"could not initialize backend sampler");
            llama_sampler_chain_add(chain,llama_sampler_init_greedy());
            samplers.push_back({i,chain});
        }
        cp.samplers=samplers.data();
        cp.n_samplers=samplers.size();
    }
    auto* ctx=llama_init_from_model(model,cp);
    require(ctx,"could not create native control context");
    auto* mem=llama_get_memory(ctx);
    auto* batch=llama_batch_ext_init(ctx);
    require(mem && batch,"control cache setup failed");
    struct Last {int row, job;};
    std::vector<Last> last;
    llama_synchronize(ctx);
    double ready=elapsed(load);
    int size=0,steps=0;
    std::vector<int> slots(width,-1);
    std::vector<bool> fresh(width,true);
    int next=0;
    const auto start=Timer::now();
    auto flush=[&] {
        if(!size) return;
        require(llama_process(ctx,LLAMA_PROCESS_TYPE_DECODE,batch)==0,"batch evaluation failed");
        llama_synchronize(ctx);
        ++steps;
        for(auto [row,index]:last) {
            if(sampler) {
                int id=llama_get_sampled_token_ith(ctx,row);
                require(id>=0 && id<202048,"backend did not return a sampled token");
                jobs[index].output.push_back(id);
                jobs[index].finished=elapsed(start);
                continue;
            }
            const auto* logits=llama_get_logits_ith(ctx,row);
            require(logits,"missing logits");
            int best=-1;
            if(choices.empty()) best=greedy_id(logits);
            else for(int c:choices) {
                require(std::isfinite(logits[c]),"bad label logit");
                if(best<0 || logits[c]>logits[best]) best=c;
            }
            require(best>=0 && std::isfinite(logits[best]),"bad next token");
            jobs[index].output.push_back(best);
            jobs[index].finished=elapsed(start);
        }
        last.clear();
        llama_batch_ext_clear(batch);
        size=0;
    };
    auto add=[&](int seq,int token,int pos,int last_job) {
        if (size==block) flush();
        int row=llama_batch_ext_add_token(batch,std::max(seq,0),token);
        require(row==size,"bad token placement");
        ++size;
        if (seq<0)
            for(int s=1;s<width;++s)
                require(llama_batch_ext_add_seq(batch,row,s),"failed to share prompt");
        require(llama_batch_ext_set_pos(batch,row,&pos),"failed to assign token position");
        require(llama_batch_ext_set_output_logits(batch,row,last_job>=0),"failed to select output");
        if (last_job>=0) last.push_back({row,last_job});
    };
    llama_memory_clear(mem,false);
    for(int i=0;i<prefix;++i) add(-1,jobs.front().tokens[i],i,-1);
    flush();
    for(;;) {
        bool any=false;
        for(int s=0;s<width;++s) {
            if(slots[s]<0 && next<job_count) {
                if(!fresh[s]) require(llama_memory_seq_rm(mem,s,prefix,-1),"slot recycle failed");
                fresh[s]=false;
                slots[s]=next++;
            }
            if(slots[s]<0) continue;
            any=true;
            auto& j=jobs[slots[s]];
            if(j.output.empty()) {
                for(int pos=prefix;pos<int(j.tokens.size());++pos)
                    add(s,j.tokens[pos],pos,pos==int(j.tokens.size())-1?slots[s]:-1);
            } else {
                add(s,j.output.back(),int(j.tokens.size()+j.output.size())-1,slots[s]);
            }
        }
        if(!any) break;
        flush();
        for(int s=0;s<width;++s) if(slots[s]>=0) {
            auto& j=jobs[slots[s]];
            if (j.output.size()==size_t(j.limit) || llama_vocab_is_eog(vocab,j.output.back())) slots[s]=-1;
        }
    }
    double total=elapsed(start);
    std::cout<<std::setprecision(12)<<"{\"ready_ms\":"<<ready<<",\"queue_ms\":"<<total
             <<",\"shared\":"<<prefix<<",\"capacity\":"<<capacity<<",\"width\":"<<width
             <<",\"steps\":"<<steps<<",\"tokens\":[";
    for(int i=0;i<job_count;++i) {
        if(i) std::cout<<",";
        array(jobs[i].output);
    }
    std::cout<<"],\"finished\":[";
    for(int i=0;i<job_count;++i) std::cout<<(i?",":"")<<jobs[i].finished;
    std::cout<<"]}\n"<<std::flush;
    llama_batch_ext_free(batch);
    llama_free(ctx);
    for(auto& config:samplers) llama_sampler_free(config.sampler);
    llama_model_free(model);
    llama_backend_free();
    return 0;
} catch(const std::exception& ex) {
    std::cerr<<"Reference failure: "<<ex.what()<<"\n";
    return 1;
}
