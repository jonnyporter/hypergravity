// Offline benchmark adapter. The same source builds against the original
// engine and the candidate. Input IDs bypass all model-specific templating.
// The production server deliberately does not take arbitrary token IDs.
#include "muse_engine.hip"
#ifdef PERIGEE_DRAFT_TREE
#include "quality.hip"
#endif
#include <iostream>
#include <stdexcept>

using namespace perigee;
using Clock = std::chrono::steady_clock;

static double elapsed(Clock::time_point t) {
    return std::chrono::duration<double, std::milli>(Clock::now() - t).count();
}

static void respond(const JsonVal& j) {
    std::cout << j.dump() << '\n' << std::flush;
}

static JsonVal integers(const std::vector<int32_t>& ids) {
    auto out = JsonVal::make_array();
    out.arr.reserve(ids.size());
    for (int32_t id : ids) out.arr.push_back(JsonVal::make_int(id));
    return out;
}

static JsonVal run(PerigeeEngine& eng, const JsonVal& q, bool tokenizer_only) {
    auto r = JsonVal::make_object();
    auto cmd = q.get_str("cmd", "run");
    if (cmd == "encode") {
        auto text = q.get_str("text");
        if (q.get_bool("chat")) text = eng.tokenizer.format_muse_prompt(text,"medium","2026-12-28");
        auto start = Clock::now();
        auto ids = eng.tokenizer.encode(text, false, q.get_bool("special",true));
        r.set("encode_ms", JsonVal::make_double(elapsed(start)));
        r.set("roundtrip", JsonVal::make_bool(eng.tokenizer.decode(ids) == text));
        r.set("ids", integers(ids));
        return r;
    }
    if (tokenizer_only) throw std::runtime_error("tokenizer only");
    if (cmd == "reset") {
        eng.reset_kv();
        eng.kv_pool.clear();
        eng.step_costs = StepCosts{};
        return r;
    }
#ifdef PERIGEE_DRAFT_TREE
    if (cmd == "persist") {
        // Only write an exact question boundary. Never fall back to a
        // snapshot that includes generated tokens for this experiment.
        const auto start=Clock::now();
        KvSnapshot s;
        if (eng.kv_pool.disk_dir.empty() ||
            eng.save_snapshot("trial",false,true,&s)<0 ||
            s.kv_len!=q.get_i64("length",-1) || s.turn_logits.empty())
            throw std::runtime_error("no exact question boundary");
        int kept=s.kv_len;
        eng.kv_pool.put(std::move(s));
        if (eng.persist_snapshot("trial")<0)
            throw std::runtime_error("cannot persist trial snapshot");
        r.set("ms",JsonVal::make_double(elapsed(start)));
        r.set("bytes",JsonVal::make_int(eng.kv_pool.ram_used_bytes()));
        r.set("kept",JsonVal::make_int(kept));
        return r;
    }
#endif
    if (cmd == "save" || cmd == "restore") {
        double ms = cmd == "save" ? eng.save_snapshot("trial") : eng.restore_snapshot("trial");
        if (ms < 0) throw std::runtime_error("snapshot failed");
        r.set("ms",JsonVal::make_double(ms));
        r.set("bytes",JsonVal::make_int(eng.kv_pool.ram_used_bytes()));
        r.set("kept",JsonVal::make_int(eng.kv_len));
        return r;
    }
#ifdef PERIGEE_BATCH_LOOKAHEAD
    if(cmd=="queue") {
        auto* items=q.get("jobs");
        if(!items || !items->is_array() || items->arr.empty() || items->arr.size()>4096)
            throw std::runtime_error("invalid comparison queue");
        std::vector<BatchJob> jobs;
        for(const auto& item:items->arr) {
            auto* ids=item.get("ids");
            const int64_t limit=item.get_i64("limit",0);
            if(!ids || !ids->is_array() || ids->arr.empty() || limit<1 || limit>8192 ||
               ids->arr.size()+limit>size_t(eng.max_ctx)) throw std::runtime_error("bad queue input");
            BatchJob job{{},int(limit),uint64_t(item.get_i64("seed",0))};
            for(const auto& id:ids->arr) {
                if(id.type!=JsonVal::JInt || id.ival<0 || id.ival>=eng.n_vocab)
                    throw std::runtime_error("bad queue token");
                job.tokens.push_back(int(id.ival));
            }
            jobs.push_back(std::move(job));
        }
        SamplingParams params;
        params.temperature=float(q.get_f64("temperature",0));
        params.top_k=32;
        params.top_p=.95f;
        if(!(params.temperature>=0 && params.temperature<=10)) throw std::runtime_error("bad temperature");
        std::vector<std::vector<int32_t>> outputs(jobs.size());
        auto finish=[&](size_t i,const std::vector<int32_t>& out) {
            if(!outputs.at(i).empty()) throw std::runtime_error("duplicate result");
            outputs[i]=out;
        };
        eng.reset_kv();
        const auto start=Clock::now();
        auto stats=eng.generate_batch(jobs,params,finish,false,{},nullptr,0,nullptr,q.get_bool("lookahead",true));
        r.set("ms",JsonVal::make_double(elapsed(start)));
        auto rows=JsonVal::make_array();
        for(const auto& out:outputs) {
            if(out.empty()) throw std::runtime_error("missing queue result");
            rows.arr.push_back(integers(out));
        }
        r.set("tokens",std::move(rows));
        r.set("steps",JsonVal::make_int(stats.steps));
        r.set("peak_pages",JsonVal::make_int(stats.peak_pages));
        r.set("paused_rows",JsonVal::make_int(stats.paused));
        r.set("output",JsonVal::make_int(stats.output));
        r.set("draft_proposed",JsonVal::make_int(stats.draft_proposed));
        r.set("draft_accepted",JsonVal::make_int(stats.draft_accepted));
        r.set("proposed",JsonVal::make_int(stats.proposed));
        r.set("accepted",JsonVal::make_int(stats.accepted));
        return r;
    }
#endif
    const auto* raw = q.get("ids");
    if ((cmd != "run" && cmd != "score" && cmd != "sections") || !raw || !raw->is_array() || raw->arr.empty() ||
        raw->arr.size() >= (size_t)eng.max_ctx) throw std::runtime_error("invalid input length");
    std::vector<int32_t> ids;
    for (const auto& v : raw->arr) {
        if (v.type != JsonVal::JInt || v.ival < 0 || v.ival >= eng.n_vocab)
            throw std::runtime_error("invalid token ID");
        ids.push_back((int32_t)v.ival);
    }
#ifdef PERIGEE_SECTIONS
    if(cmd=="sections") {
        const int target=int(q.get_i64("section_tokens",8192));
        const auto begin=Clock::now();
        const auto enc=SectionPlan::encoding(target);
        if(q.get_bool("fresh") || eng.kv_pool.section_encoding!=enc) eng.kv_pool.clear();
        eng.kv_pool.section_encoding=enc;
        const auto* saved=eng.kv_pool.find("sections");
        auto event=[&](int kept,int done,int total,double seconds) {
            if(!q.get_bool("progress")) return;
            auto v=JsonVal::make_object();
            v.set("event",JsonVal::make_str("reading"));
            v.set("kept",JsonVal::make_int(kept));
            v.set("done",JsonVal::make_int(done));
            v.set("total",JsonVal::make_int(total));
            v.set("seconds",JsonVal::make_double(seconds));
            respond(v);
        };
        auto plan=eng.read_sections(ids,target,saved,event);
        double ms=elapsed(begin);
        eng.kv_pool.clear();
        double save=q.get_bool("snapshot",true) ? eng.save_snapshot("sections") : 0;
        if(save<0) throw std::runtime_error("section snapshot failed");
        r.set("ms",JsonVal::make_double(ms));
        r.set("save_ms",JsonVal::make_double(save));
        r.set("kept",JsonVal::make_int(plan.kept));
        r.set("read",JsonVal::make_int(plan.read));
        r.set("replay",JsonVal::make_int(plan.replayed));
        r.set("moved",JsonVal::make_int(plan.moved));
        r.set("count",JsonVal::make_int(plan.work.size()));
        if(auto* s=eng.kv_pool.find("sections")) {
            r.set("checksum",JsonVal::make_int(crc32c(0,s->pinned_buf,s->total_bytes)));
            r.set("bytes",JsonVal::make_int(s->total_bytes));
        }
        return r;
    }
#endif
    if (cmd=="score") {
#ifdef PERIGEE_DRAFT_TREE
        return TeacherForcing::score(eng,ids,(int)q.get_i64("tail",eng.prefill_chunk),
                                      q.get_bool("gap",false));
#else
        throw std::runtime_error("evaluation requires a current build");
#endif
    }
    int limit = (int)q.get_i64("limit", 512);
    GenerateOptions opt;
    opt.n_draft = (int)q.get_i64("draft", opt.n_draft);
    opt.use_hybrid_guesser = q.get_bool("hybrid", opt.n_draft > 0);
    opt.p_min = (float)q.get_f64("cutoff", 0.25);
#ifdef PERIGEE_DRAFT_TREE
    opt.use_tree = q.get_bool("tree",true);
    const auto rows=q.get_i64("series_rows",opt.series_rows);
    if (rows!=0 && rows!=32 && rows!=64 && rows!=128 && rows!=256 && rows!=512)
        throw std::runtime_error("invalid series verifier");
    opt.series_rows=int(rows);
    opt.rewrite=q.get_bool("rewrite",true);
    const auto copies=q.get_i64("copy_rows",opt.copy_rows);
    if (copies!=32 && copies!=64 && copies!=128 && copies!=256)
        throw std::runtime_error("invalid copy verifier");
    opt.copy_rows=int(copies);
    opt.tree_temperature = (float)q.get_f64("tree_temp",opt.tree_temperature);
    if (!(opt.tree_temperature > 0 && opt.tree_temperature <= 4))
        throw std::runtime_error("invalid tree temperature");
#endif
    opt.reuse_prefix = q.get_bool("reuse",false);
    opt.save_turn_ckpt = q.get_bool("checkpoint",false);
    std::atomic<bool> interrupted{false};
    int cancel_after = (int)q.get_i64("cancel_after",0);
    if (cancel_after > 0) {
        opt.stop_flag = &interrupted;
        opt.on_reading = [&](int,int done,int,double) {
            if (done >= cancel_after) interrupted = true;
        };
    } else if (q.get_bool("progress",false)) {
        opt.on_reading = [](int kept,int done,int total,double seconds) {
            if (done!=total && done%8192) return;
            auto ev=JsonVal::make_object();
            ev.set("event",JsonVal::make_str("reading"));
            ev.set("kept",JsonVal::make_int(kept));
            ev.set("done",JsonVal::make_int(done));
            ev.set("seconds",JsonVal::make_double(seconds));
            respond(ev);
        };
    }
    if (limit < 1 || limit > eng.max_ctx - (int)ids.size() || opt.n_draft < 0 ||
        opt.n_draft > 15 || opt.p_min < 0 || opt.p_min > 1) throw std::runtime_error("invalid settings");
    SamplingParams params;
    params.temperature = (float)q.get_f64("temperature", 0);
    const int64_t topk=q.get_i64("top_k",params.top_k);
    params.top_p=(float)q.get_f64("top_p",params.top_p);
    if(topk<1 || topk>64 || !(params.temperature>=0 && params.temperature<=10) ||
       !(params.top_p>0 && params.top_p<=1)) throw std::runtime_error("invalid sampler");
    params.top_k=int(topk);
#ifdef PERIGEE_DRAFT_TREE
    params.gumbel=q.get_bool("gumbel",false);
    params.proposal_noise=float(q.get_f64("noise",.7));
    if(!(params.proposal_noise>=0 && params.proposal_noise<=10)) throw std::runtime_error("bad noise");
#else
    if (q.get_bool("gumbel",false) || q.has("noise"))
        throw std::runtime_error("reference engine has no shared sampler");
#endif
    params.seed = (uint64_t)q.get_i64("seed",19770423);
    GenStats st;
    auto start = Clock::now();
    auto tokens = eng.generate_ex(ids,limit,params,opt,&st);
    PERIGEE_HIP_CHECK(hipDeviceSynchronize());
    r.set("wall_ms",JsonVal::make_double(elapsed(start)));
    r.set("tokens",integers(tokens));
    r.set("eog",JsonVal::make_bool(!tokens.empty() && eng.tokenizer.is_eog(tokens.back())));
    r.set("kept",JsonVal::make_int(st.kept_tokens));
    r.set("read",JsonVal::make_int(st.read_tokens));
    r.set("stopped",JsonVal::make_bool(st.stopped));
    r.set("ttft_ms",JsonVal::make_double(st.ttft_ms));
    r.set("prefill_ms",JsonVal::make_double(st.prefill_ms));
    r.set("restore_ms",JsonVal::make_double(st.restore_ms));
    r.set("decode_ms",JsonVal::make_double(st.decode_ms));
    r.set("draft_ms",JsonVal::make_double(st.draft_time_ms));
    r.set("verify_ms",JsonVal::make_double(st.verify_time_ms));
    r.set("steps",JsonVal::make_int(st.verify_steps));
#ifdef PERIGEE_DRAFT_TREE
    r.set("tree_steps",JsonVal::make_int(st.tree_steps));
    r.set("rewrite_proposed",JsonVal::make_int(st.rewrite_proposed));
    r.set("rewrite_accepted",JsonVal::make_int(st.rewrite_accepted));
    r.set("series_proposed",JsonVal::make_int(st.series_proposed));
    r.set("series_accepted",JsonVal::make_int(st.series_accepted));
    r.set("branch_hits",JsonVal::make_int(st.branch_hits));
    r.set("rewind_bytes",JsonVal::make_int(eng.rewind_bytes()));
#endif
    r.set("drafted",JsonVal::make_int(st.draft_proposed));
    r.set("accepted",JsonVal::make_int(st.draft_accepted));
    r.set("lookup",JsonVal::make_int(st.lookup_proposed));
    r.set("copies",JsonVal::make_int(st.lookup_accepted));
    r.set("live",JsonVal::make_int(eng.kv_len));
    return r;
}

int main(int argc, char** argv) try {
    std::ios::sync_with_stdio(false);
    if (argc < 3) {
        std::cerr << "usage: perigee_trial.exe <target> <draft|none|tokenizer> [context] [q8|q6|q4] [host-embeddings] [checkpoint-dir=PATH]\n";
        return 2;
    }
    auto start = Clock::now();
    PerigeeEngine eng;
    const std::string mode = argv[2];
    const int ctx = argc > 3 ? std::stoi(argv[3]) : 32768;
    if (ctx < 1024 || ctx > 1048576) return 2;
    if (mode == "tokenizer") {
        GgufFile gf;
        if (!gf.open(argv[1],true) || !eng.tokenizer.load(gf)) return 1;
    } else {
#ifdef PERIGEE_DRAFT_TREE
#ifdef PERIGEE_BATCH_LOOKAHEAD
        int width=0,pool=0;
#endif
        for (int i=4; i<argc; ++i) {
            std::string flag=argv[i];
            if (flag=="q8") eng.cache_format=PerigeeEngine::CacheFormat::Q8;
            else if (flag=="q6") eng.cache_format=PerigeeEngine::CacheFormat::Q6;
            else if (flag=="q4") eng.cache_format=PerigeeEngine::CacheFormat::Q4;
            else if (flag=="host-embeddings") eng.host_embeddings=true;
#ifdef PERIGEE_BATCH_LOOKAHEAD
            else if (flag.starts_with("pool=")) {
                pool=std::stoi(flag.substr(5));
                if(pool<4352 || pool>524288) return 2;
            }
            else if (flag.starts_with("batch=")) {
                width=std::stoi(flag.substr(6));
                if(width<1 || width>BatchStep::capacity || (mode!="none" && width>8)) return 2;
            }
#endif
            else if (flag=="no-graph") eng.use_hip_graph=false;
            else if (flag.starts_with("chunk=")) {
                const auto rows=flag.substr(6);
                if (rows!="512" && rows!="1024" && rows!="2048") return 2;
                if (!eng.set_prefill_chunk(std::stoi(rows)) || eng.prefill_chunk>ctx) return 2;
            }
            else if (flag.starts_with("checkpoint-dir=") && flag.size()>15)
                eng.kv_pool.disk_dir=flag.substr(15);
            else if (flag.starts_with("rewind=")) {
                eng.rewind_slots = std::stoi(flag.substr(7));
                if (eng.rewind_slots<0 || eng.rewind_slots>RewindIndex::max_slots) return 2;
            }
            else return 2;
        }
#else
        if (ctx>131072) return 2;
        eng.use_kv_q8 = argc>4 && std::string(argv[4])=="q8";
#endif
#ifdef PERIGEE_BATCH_LOOKAHEAD
        if(width) {
            auto layout=BatchLayout::reserve(ctx,width);
            layout.constrain(pool,0);
            if(layout.pool) layout.full_rows=std::min(ctx*width,ctx+pool);
            if(!eng.load(argv[1],mode=="none"?"":mode,ctx,{},layout)) return 1;
        } else
#endif
        {
            if (!eng.load(argv[1],mode == "none" ? "" : mode,ctx)) return 1;
            eng.warmup_graphs();
        }
    }
    auto ready = JsonVal::make_object();
    ready.set("ready_ms",JsonVal::make_double(elapsed(start)));
    ready.set("vram_mib",JsonVal::make_double(eng.loaded_vram_mib));
    ready.set("gpu",JsonVal::make_str(eng.gpu_name));
    respond(ready);
    std::string line;
    while (std::getline(std::cin,line)) {
        JsonVal q;
        if (!JsonParser::parse(line,q) || !q.is_object()) return 2;
        respond(run(eng,q,mode=="tokenizer"));
    }
    return 0;
} catch (const std::exception& e) {
    std::cerr << e.what() << '\n';
    return 1;
}
