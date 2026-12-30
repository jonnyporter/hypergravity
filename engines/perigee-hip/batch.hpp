#pragma once

#include <algorithm>
#include <cmath>
#include <functional>
#include <cstddef>
#include <type_traits>
#include <cstdint>
#include <numeric>
#include <stdexcept>
#include <vector>

namespace perigee {

// Decode steps take one token per live request. Prefill steps may take
// several consecutive tokens from each of multiple requests.
// Physical addresses may be reused only after a lane finishes a request.
// The absolute position is prefix + seen, including for rotary embeddings.
struct BatchLane {
    int full = 0;
    int local = 0;
    int seen = 0;
    int generated = 0;
    uint64_t seed = 0;
};

struct BatchStep {
    static constexpr int capacity = 256;
    // Reserve a disjoint key for every width and shared-attention tier.
    static constexpr int graph_key(int rows,int prefix) {
        int tier=prefix<1024 ? 0 : prefix<32768 ? 1 : 2;
        return 256+tier*capacity+rows;
    }
    int prefix = 0;
    static constexpr int tile=512;
    static constexpr int forecast_budget(int width,int prefix) {
        if (width<2 || width>=16) return width;
        // At four and five requests, a shared prefix can require 224
        // splits per row, so at most 13 rows fit in 3072 partials.
        return (prefix>=1024 && width>=4 && width<6) ? 13 : 16;
    }
    // A second tile amortizes the helper only on wider short-prefix
    // queues. At most 96 private attention splits then fit per row.
    static constexpr int draft_budget(int width,int prefix) {
        if (width==1) return 16;
        if (width>=6 && width<=8 && prefix<1024) return 32;
        return forecast_budget(width,prefix);
    }
    int ring=2048;
    int rows=0;
    // In pooled batches, negative full offsets encode a page table
    // index. Positive offsets keep addressing the original flat cache.
    static constexpr int page_rows=64,page_count=2048/page_rows;
    int padding=0;
    BatchLane lane[tile]{};
    // Intervals of at most 16 consecutive queries of a single job.
    // A partial interval at every job boundary accounts for at most
    // one extra block per active request.
    struct Interval { uint16_t begin,end; };
    Interval block[tile/16+capacity]{};
    int blocks=0, longest=0;
    uint16_t page[capacity*page_count]{};
    void group() {
        blocks=longest=0;
        for (int i=0;i<rows;) {
            int j=i+1;
            while (j<rows && j<i+16 && lane[j].full==lane[i].full) ++j;
            if (blocks>=tile/16+capacity) { blocks=0; return; }
            block[blocks++]={uint16_t(i),uint16_t(j)};
            longest=std::max(longest,prefix+lane[j-1].seen);
            i=j;
        }
        // Short, fragmented prompts have little staging to amortize.
        if (rows<80 || rows<blocks*8) blocks=0;
    }
    static size_t bytes(int rows) {
        return offsetof(BatchStep,lane)+size_t(rows)*sizeof(BatchLane);
    }
};

struct BatchJob {
    std::vector<int32_t> tokens;
    int limit;
    uint64_t seed;
    // An initial run of token IDs equal to the first job's. Each request
    // can share a different amount without duplicating long documents.
    size_t reused = 0;
    size_t length() const { return tokens.size()+reused; }
    int32_t at(size_t pos, const BatchJob& first) const {
        return pos<reused ? first.tokens[pos] : tokens[pos-reused];
    }
};

struct BatchCancelled {};

// Allocate the worst case for repeated orders that share no prefix.
// The input and output limits apply independently to every lane.
struct BatchLayout {
    int full_rows = 0;
    int local_rows = 0;
    int width = 0;
    int pool = 0;
    void constrain(int budget,int prefix) {
        if (budget && full_rows-prefix>budget) {
            if (budget<4352 || budget>BatchStep::capacity*2048)
                throw std::invalid_argument("Invalid batch pool size");
            pool=budget;
            full_rows=prefix+budget;
            local_rows=budget;
        }
    }
    static BatchLayout reserve(int context,int width) {
        if (context<1 || context>1048576 || width<1 || width>BatchStep::capacity)
            throw std::invalid_argument("invalid queue width or context");
        return {context*width,std::min(2048+BatchStep::tile,context)*width,width};
    }
};

struct BatchPlan {
    static constexpr int window = 2048;
    BatchLayout size{};
    BatchStep first{};
    std::vector<size_t> order;
    // A second pass may process a subset without the forced assistant
    // suffix. Always take the common prefix over the entire original set.
    // A job's private history can only get shorter, so the existing
    // allocation accommodates every subset, including repeated inputs.
    size_t omit=0;
    size_t length(const BatchJob& j) const { return j.length()-omit; }

    BatchPlan(const std::vector<BatchJob>& jobs, int parallel, int context, int ring_stride,
              const std::vector<uint8_t>* selected=nullptr,size_t trim=0) : omit(trim) {
        if (jobs.empty() || parallel<1 || parallel>BatchStep::capacity ||
            context<1 || context>1048576 || ring_stride<window || ring_stride>65536)
            throw std::invalid_argument("invalid parallel batch size or capacity");

        if (jobs.front().reused) throw std::invalid_argument("Invalid batch prefix");
        for (const auto& job : jobs) {
            if (job.tokens.empty() || job.length()<=omit || job.limit<1 || job.limit>context ||
                job.reused>jobs.front().tokens.size() || job.length()>size_t(context-job.limit))
                throw std::invalid_argument("invalid batch prompt or requested output exceeds --ctx");
        }
        // Preserve the final prompt token for a private first-token
        // distribution even when multiple prompts are identical.
        const auto& tokens = jobs.front().tokens;
        size_t common = length(jobs.front())-1;
        for (size_t j=1; j<jobs.size() && common; ++j) {
            const auto& job = jobs[j];
            common = std::min(common,length(job)-1);
            if (common>job.reused)
                common = std::mismatch(tokens.begin()+job.reused,tokens.begin()+common,
                                       job.tokens.begin()).first-tokens.begin();
        }
        first.prefix = int(common);
        // A prefill tile can write up to 512 new positions before it
        // reads the oldest live key. Only long private prompts need the
        // extra ring space. Long answers always write one token at a time.
        for (const auto& job:jobs)
            if (length(job)-common>window) first.ring=window+BatchStep::tile;
        if (selected && selected->size()!=jobs.size()) throw std::invalid_argument("Invalid selection");
        order.reserve(jobs.size());
        for (size_t i=0;i<jobs.size();++i)
            if (!selected || (*selected)[i]) order.push_back(i);
        if (order.empty()) throw std::invalid_argument("Empty selection");
        auto capacity = [&](size_t i) {
            return int(length(jobs[i])-common)+jobs[i].limit-1;
        };
        // Assign the largest jobs first. Any unassigned job then fits
        // whichever of the live lanes becomes free next.
        std::stable_sort(order.begin(),order.end(),[&](size_t a,size_t b) {
            return capacity(a)>capacity(b);
        });
        size.width = int(std::min(size_t(parallel),order.size()));
        first.rows=size.width;
        size.full_rows = first.prefix;
        for (int i=0; i<size.width; ++i) {
            first.lane[i].full = size.full_rows;
            first.lane[i].local = ring_stride+size.local_rows;
            const int n=capacity(order[i]);
            size.full_rows += n;
            size.local_rows += std::min(first.ring,n);
        }
    }
};

// Signals describe the untempered model distribution. Count only
// consumed tokens, including an end token, never predicted padding.
struct TokenSignal {
    float nll,entropy;
};
struct SequenceStats {
    double nll=0,entropy=0,max_nll=0,max_entropy=0;
    int count=0,uncertain=0;
    void add(TokenSignal s) {
        if (!(s.nll>=-1e-4f && s.entropy>=-1e-4f && s.entropy<13 &&
              std::isfinite(s.nll)))
            throw std::runtime_error("Invalid token probability");
        ++count;
        if(s.nll>0.69314718056f) ++uncertain;
        nll+=std::max(0.0f,s.nll);
        entropy+=std::max(0.0f,s.entropy);
        max_nll=std::max(max_nll,double(s.nll));
        max_entropy=std::max(max_entropy,double(s.entropy));
    }
};
struct TokenStatistics {
    TokenSignal rows[BatchStep::capacity]{};
    std::vector<SequenceStats> jobs;
};

struct BatchStats {
    uint64_t steps = 0, input = 0, output = 0, prefilled = 0, chunks = 0;
    uint64_t proposed=0,accepted=0,paused=0;
    uint64_t draft_proposed=0,draft_accepted=0;
    int peak_pages=0;
    int scheduled_width=0;
    int shared = 0;
    int64_t reused = 0;
    double prefix_ms = 0;
};

// Short independent requests can share a pool of FP16 or quantized
// history rows. The common prefix is never paged, so the addressing of
// reusable prompt state stays identical to that of a single request.
// A page owns both K and V, for all layers, until the job completes.
class BatchPages {
    using Step=BatchStep;
    static constexpr int page=Step::page_rows;
    static constexpr int per_slot=Step::page_count;
    std::vector<int> free_;
    int taken_[Step::capacity]{};
    int local_=0, guard_=0, drain_=-1, total_=0;
    void grow(Step& step,int slot) {
        int& n=taken_[slot];
        if (free_.empty() || n>=per_slot)
            throw std::logic_error("Batch history pool overflow");
        step.page[slot*per_slot+n++]=uint16_t(free_.back());
        free_.pop_back();
        peak=std::max(peak,total_-int(free_.size()));
    }
public:
    int peak=0;
    // A narrow queue has room to begin each answer in the same pass
    // as its prompt. On a wide queue let short answers share capacity
    // on demand instead of reserving an extra page for every job.
    static int initial(int prompt,int limit,int width) {
        return prompt+(width<=8 ? std::min(page,limit-1) : 0);
    }
    void allow(int prompt,int limit,int width) {
        // The prompt pages are already owned when a job begins. Only
        // pages beyond that allocation can be needed to finish it.
        const int first=(initial(prompt,limit,width)-1)/page;
        const int last=(prompt+limit-2)/page;
        guard_=std::max(guard_,last-first);
    }
    explicit BatchPages(Step& step,int budget,int longest) {
        if (!budget) return;
        if (budget<2*BatchPlan::window+Step::capacity ||
            budget>Step::capacity*BatchPlan::window || longest<1 || longest>BatchPlan::window)
            throw std::invalid_argument("Pooled jobs require at most 2048 private tokens per request");
        step.padding=step.rows;
        local_=step.lane[0].local;
        total_=(budget-step.padding)/page;
        free_.reserve(total_);
        for(int i=total_-1;i>=0;--i) free_.push_back(i);
    }
    void idle(Step& step,int i,int slot) const {
        // Every padding write has its own scratch row, outside the pool.
        step.lane[i]={step.prefix+slot,local_+slot};
    }
    bool start(Step& step,int i,int slot,int prompt) {
        const int n=(prompt+page-1)/page;
        if (int(free_.size())<n+guard_) return false;
        step.lane[i].full=-1-slot*per_slot;
        step.lane[i].local=local_+step.padding;
        for (int j=0;j<n;++j) grow(step,slot);
        return true;
    }
    bool resume(Step& step,int i,int slot) {
        if(step.lane[i].seen<capacity(slot)) return true;
        // Keep enough pages for one job to finish even when every
        // answer hits its length cap. Under pressure a single grower
        // may spend this reserve. Other jobs keep using their pages.
        // Finishing releases at least as many pages as it borrowed.
        if(int(free_.size())<=guard_) {
            if(drain_>=0 && drain_!=slot) return false;
            drain_=slot;
        }
        grow(step,slot);
        return true;
    }
    void finish(const Step& step,int slot) {
        if(drain_==slot) drain_=-1;
        while(taken_[slot])
            free_.push_back(step.page[slot*per_slot+(--taken_[slot])]);
    }
    int capacity(int slot) const { return taken_[slot]*page; }
};

// Fill idle decode rows from this job's own input or previous output.
// An exact prefix match to a sampled continuation is required before
// consuming another row. Rejected guesses are overwritten on the next
// step, as in single-request verification. No cross-job predictor state.
struct BatchForecast {
    static constexpr int limit=15;
    int32_t tokens[limit]{};
    int strength=0,count=0,used=0,tail=-1,room=0;
    bool assisted=false;

    void build(const BatchJob& job,const BatchJob& first,const BatchLane& lane,int prefix,
               const std::vector<int32_t>& output,int prompt,int ring,int slots) {
        int pos=prefix+lane.seen;
        int cap=std::min({slots,limit,prompt+job.limit-2-pos});
        // Speculative writes must not wrap onto an unconsumed key.
        if(ring==BatchPlan::window) cap=std::min(cap,ring-1-lane.seen);
        if(cap<=0) return;
        room=cap;
        if(pos+1<prompt) {
            strength=64;
            for(int j=pos+1;j<prompt && count<cap;++j) tokens[count++]=job.at(j,first);
            return;
        }
        auto at=[&](int i) {
            return i<prompt ? job.at(i,first) : output[size_t(i-prompt)];
        };
        int source=-1;
        for(int i=pos-1;i>=0 && i>=pos-512;--i) {
            if(at(i)!=at(pos)) continue;
            int matched=1;
            while(matched<32 && matched<=i && at(i-matched)==at(pos-matched)) ++matched;
            if(matched<=strength) continue;
            strength=matched;
            source=i;
            if(matched==32) break;
        }
        if(source<0) return;
        const int period=pos-source;
        // Repeated symbols or a whole repeating phrase may overlap.
        while(count<cap) {
            tokens[count]=at(source+1+count%period);
            ++count;
        }
    }
};

// Share one or two 16-row DFlash tiles. Each interval starts with a
// private anchor and describes at most one job. Lane.generated is
// relative to that anchor only in this temporary draft descriptor.
struct BatchDraft {
    static constexpr int lanes=8;
    BatchStep pack{};
    int owners[lanes]{};
    int32_t tokens[32]{};

    bool prepare(const BatchStep& step,const int32_t* ids,const BatchForecast* guesses,
                 int width,int mask) {
        if(width<1 || width>lanes) throw std::invalid_argument("Invalid draft width");
        int count=0;
        for(int i=0;i<width;++i) {
            const auto& g=guesses[i];
            if(g.room && g.strength<6) owners[count++]=i;
        }
        if(!count) return false;
        pack.prefix=step.prefix;
        pack.ring=step.ring;
        // Draft attention reads the owner's committed KV pages. Predicted
        // rows have their own uncommitted tail, independent of the pool.
        // Keep the original slot numbers when packing just a few owners.
        if (step.padding<0 || step.padding>lanes)
            throw std::invalid_argument("Invalid draft page table");
        pack.padding=step.padding;
        if (step.padding)
            std::copy_n(step.page,step.padding*BatchStep::page_count,pack.page);
        pack.rows=count>=5 && BatchStep::draft_budget(width,step.prefix)==32 ? 32 : 16;
        pack.blocks=count;
        for(int group=0;group<count;++group) {
            int first=pack.rows*group/count,end=pack.rows*(group+1)/count;
            pack.block[group]={uint16_t(first),uint16_t(end)};
            const int i=owners[group];
            for(int r=first;r<end;++r) {
                tokens[r]=r==first ? ids[i] : mask;
                auto& lane=pack.lane[r];
                lane=step.lane[i];
                lane.seen+=r-first;
                lane.generated=r-first;
            }
        }
        return true;
    }

    size_t bytes() const {
        return offsetof(BatchStep,page)+size_t(pack.padding)*BatchStep::page_count*sizeof(pack.page[0]);
    }

    void distribute(BatchForecast* guesses,int vocab) const {
        for(int i=0;i<pack.blocks;++i) {
            auto& g=guesses[owners[i]];
            const auto block=pack.block[i];
            int n=tokens[block.begin];
            if(n<0 || n>=block.end-block.begin) throw std::runtime_error("Invalid batch proposal count");
            g.count=std::min(n,g.room);
            g.strength=6;
            g.assisted=true;
            for(int j=0;j<g.count;++j) {
                int token=tokens[block.begin+j+1];
                if(token<0 || token>=vocab) throw std::runtime_error("Invalid proposed token");
                g.tokens[j]=token;
            }
        }
    }
};

// Each padding lane has a distinct address. Once all jobs have started,
// a wide queue may finish with a single 32-row tile. Move the descriptor
// with its job so the KV stays in place and the RNG stream follows it.
using BatchProposer=std::function<void(const BatchStep&,const int32_t*,BatchForecast*,int)>;

template<class Next, class End, class Complete, class Prefill=std::nullptr_t>
inline BatchStats run_batch(const BatchPlan& plan, const std::vector<BatchJob>& jobs,
                            Next next, End end, Complete complete, Prefill prefill=nullptr,bool lookahead=false,
                            TokenStatistics* info=nullptr,int pool=0,bool expand=true,
                            const BatchProposer& propose={}) {
    if(info) info->jobs.assign(jobs.size(),SequenceStats{});
    struct Pending {
        int slot=0;
        size_t index = 0;
        std::vector<int32_t> output;
    };
    Pending active[BatchStep::capacity];
    BatchStep step=plan.first;
    int32_t input[BatchStep::capacity]{}, sampled[BatchStep::capacity]{};
    BatchStats stats{};
    stats.shared=step.prefix;
    size_t cursor=0;
    int width=plan.size.width;
    const auto& longest=jobs[plan.order.front()];
    BatchPages pages(step,pool,int(plan.length(longest))-step.prefix+longest.limit-1);
    if (pool) for (size_t i : plan.order) {
        const auto& job=jobs[i];
        pages.allow(int(plan.length(job))-step.prefix,job.limit,width);
    }
    // When prompts alone fill a wide pool the entire queue can stall
    // a few tokens into generation. Price two more pages of output per
    // request for admission only. Real pages are still taken on demand.
    // Round up to a matrix tile. All jobs keep their full output limit.
    if(pool && width>16) {
        int left=(pool-step.padding)/BatchStep::page_rows;
        int fits=0;
        for(;fits<width;++fits) {
            const auto& job=jobs[plan.order[fits]];
            const int rows=int(plan.length(job))-step.prefix+
                           std::min(2*BatchStep::page_rows,job.limit-1);
            left-=(rows+BatchStep::page_rows-1)/BatchStep::page_rows;
            if(left<0) break;
        }
        // Keep the original scratch rows and page array indexing. A
        // narrower dispatch must not change the physical cache offsets.
        const int slots=fits<=16 ? 16 : ((fits+31)/32)*32;
        width=step.rows=std::min(slots,width);
    }
    stats.scheduled_width=width;
    auto opening = [&](size_t i) {
        const auto& job=jobs[i];
        return BatchPages::initial(int(plan.length(job))-step.prefix,job.limit,plan.size.width);
    };
    auto assign = [&](int i) {
        auto& state=active[i];
        auto& lane=step.lane[i];
        lane.seen=0;
        lane.generated=0;
        state.output.clear();
        if (cursor==plan.order.size() || (pool && !pages.start(step,i,state.slot,
                opening(plan.order[cursor])))) {
            if(pool) pages.idle(step,i,state.slot);
            state.index=jobs.size();
            input[i]=0;
            return;
        }
        state.index=plan.order[cursor++];
        const auto& job=jobs[state.index];
        stats.input+=plan.length(job);
        lane.seed=job.seed;
        input[i]=job.at(step.prefix,jobs.front());
    };
    for (int i=0; i<width; ++i) {
        active[i].slot=i;
        assign(i);
    }
    size_t remaining=plan.order.size();
    bool new_jobs=true;
    while (remaining) {
        if(pool && new_jobs)
            for (int i=0;i<width && cursor<plan.order.size();++i)
                if (active[i].index==jobs.size()) assign(i);
        if constexpr (!std::is_same_v<Prefill,std::nullptr_t>) {
            if (new_jobs) {
                int total=0,peak=0,fresh=0;
                int pending[BatchStep::capacity]{};
                for (int i=0;i<width;++i) {
                    if (active[i].index==jobs.size() || step.lane[i].seen) continue;
                    int n=int(plan.length(jobs[active[i].index]))-step.prefix-1;
                    pending[i]=n;
                    total+=n;
                    peak=std::max(peak,n);
                    ++fresh;
                }
                // Pack teacher-forced tokens across requests. A short
                // refill can ride along with ongoing decode for free.
                if ((fresh==width && peak>=4) || peak>=96 || (total>=96 && fresh*2>=width)) {
                    BatchStep packed;
                    packed.prefix=step.prefix;
                    packed.ring=step.ring;
                    if(pool) {
                        packed.padding=step.padding;
                        std::copy_n(step.page,BatchStep::capacity*BatchStep::page_count,packed.page);
                    }
                    int32_t ids[BatchStep::tile];
                    int rows=0;
                    auto flush=[&] {
                        packed.rows=rows;
                        packed.group();
                        prefill(packed,ids,rows);
                        stats.prefilled+=rows;
                        ++stats.chunks;
                        rows=0;
                    };
                    for (int i=0;i<width;++i) {
                        if (!pending[i]) continue;
                        auto& lane=step.lane[i];
                        const auto& job=jobs[active[i].index];
                        for (int j=0;j<pending[i];++j) {
                            ids[rows]=input[i];
                            packed.lane[rows++]=lane;
                            input[i]=job.at(step.prefix+(++lane.seen),jobs.front());
                            if (rows==BatchStep::tile) flush();
                        }
                    }
                    if (rows) flush();
                }
                new_jobs=false;
            }
        }
        const int compact=lookahead && remaining<=16 ? 16 :
                          remaining<=32 ? 32 : remaining<=64 ? 64 : remaining<=128 ? 128 : width;
        if (width>compact && remaining<=size_t(compact)) {
            int dest=0;
            for (int i=0;i<width;++i) {
                if (active[i].index==jobs.size()) continue;
                if (dest!=i) {
                    std::swap(active[dest],active[i]);
                    std::swap(step.lane[dest],step.lane[i]);
                    std::swap(input[dest],input[i]);
                }
                ++dest;
            }
            width=step.rows=compact;
        }
        constexpr int capacity=BatchStep::capacity;
        int link[capacity];
        std::fill_n(link,capacity,-1);
        int32_t sent[capacity];
        std::copy_n(input,width,sent);
        bool pause[capacity]{},assisted[capacity]{};
        bool pressure=false;
        int runnable=0;
        if(pool) {
            for(int i=0;i<width;++i) if(active[i].index!=jobs.size()) {
                if(!pages.resume(step,i,active[i].slot)) {
                    pause[i]=pressure=true;
                    ++stats.paused;
                } else ++runnable;
            }
            stats.peak_pages=pages.peak;
        }
        // Two to fifteen requests already pay for a 16-row matrix tile.
        // Other positions in the tile can verify predictions from those
        // same requests. Use only real KV destinations. Bound the number
        // of shared-prefix partials to the 3072-row attention workspace.
        const int budget=propose ? BatchStep::draft_budget(width,step.prefix) : expand ? BatchStep::forecast_budget(width,step.prefix) : width;
        if(pressure || (pool && width>16 && remaining>=size_t(width) && runnable*2<=width)) {
            if(runnable<=0) throw std::logic_error("Pooled queue cannot advance");
            BatchStep packed=step;
            // Keep the page table and the physical slot of every job.
            // Empty and blocked lanes need no attention or matrix rows.
            // Reuse the same shapes as a queue that is winding down.
            const int tile=runnable<=16 ? 16 : runnable<=32 ? 32 : runnable<=64 ? 64 :
                           runnable<=128 ? 128 : width;
            packed.rows=std::min(width,tile);
            int dest[capacity], n=0;
            for(int i=0;i<width;++i) {
                if(pause[i] || active[i].index==jobs.size()) continue;
                packed.lane[n]=step.lane[i];
                sent[n]=input[i];
                dest[n++]=i;
            }
            for(int j=n;j<packed.rows;++j) {
                pages.idle(packed,j,j);
                sent[j]=0;
            }
            next(packed,sent,sampled);
            // dest[j] >= j. Scatter backwards so no result is lost.
            for(int j=n-1;j>=0;--j) {
                sampled[dest[j]]=sampled[j];
                if(info) info->rows[dest[j]]=info->rows[j];
            }
        } else if(lookahead && (remaining<size_t(width) || budget>width)) {
            BatchStep packed=step;
            BatchForecast guesses[capacity];
            for(int i=0;i<width;++i) if(active[i].index!=jobs.size()) {
                const auto& job=jobs[active[i].index];
                guesses[i].tail=i;
                int spare=budget-std::min(width,int(remaining));
                if(pool) spare=std::min(spare,pages.capacity(active[i].slot)-step.lane[i].seen-1);
                guesses[i].build(job,jobs.front(),step.lane[i],step.prefix,active[i].output,
                                 int(plan.length(job)),step.ring,spare);
            }
            if(propose) propose(step,input,guesses,width);
            for(int j=0;j<budget;++j) if(j>=width || active[j].index==jobs.size()) {
                int winner=-1,best=-1;
                for(int i=0;i<width;++i) {
                    const auto& g=guesses[i];
                    if(g.used==g.count) continue;
                    const int score=std::min(g.strength,8)*8-g.used*9;
                    if(winner<0 || score>best) { winner=i; best=score; }
                }
                if(winner<0) break;
                auto& g=guesses[winner];
                packed.rows=std::max(packed.rows,j+1);
                link[g.tail]=j;
                g.tail=j;
                sent[j]=g.tokens[g.used++];
                auto& lane=packed.lane[j];
                lane=step.lane[winner];
                lane.seen+=g.used;
                lane.generated=std::max(0,step.prefix+lane.seen+1-
                                        int(plan.length(jobs[active[winner].index])));
                ++stats.proposed;
                if(g.assisted) {
                    ++stats.draft_proposed;
                    assisted[j]=true;
                }
            }
            next(packed,sent,sampled);
        } else {
            next(step,sent,sampled);
        }
        ++stats.steps;
        for(int i=0;i<width;++i) {
            auto& state=active[i];
            if(pause[i] || state.index==jobs.size()) continue;
            auto& lane=step.lane[i];
            const auto& job=jobs[state.index];
            for(int row=i;;) {
                const size_t pos=step.prefix+(++lane.seen);
                if(pos<plan.length(job)) {
                    input[i]=job.at(pos,jobs.front());
                } else {
                    input[i]=sampled[row];
                    state.output.push_back(input[i]);
                    if(info) info->jobs[state.index].add(info->rows[row]);
                    ++stats.output;
                    ++lane.generated;
                    if(end(input[i]) || lane.generated==job.limit) {
                        complete(state.index,state.output);
                        --remaining;
                        if(pool) pages.finish(step,state.slot);
                        assign(i);
                        new_jobs=true;
                        break;
                    }
                }
                row=link[row];
                if(row<0 || sent[row]!=input[i]) break;
                ++stats.accepted;
                stats.draft_accepted+=assisted[row];
            }
        }
    }
    return stats;
}

} // namespace perigee
