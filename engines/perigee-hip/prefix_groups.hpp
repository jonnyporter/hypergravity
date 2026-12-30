#pragma once

#include "batch.hpp"
#include <atomic>
#include <limits>

namespace perigee {

// Split on verified prompt prefixes before allocating private KV. The
// first pass estimates savings in input rows only. Smaller queues may
// reduce decode throughput, so grouping is opt-in and has a tunable cost.
struct PrefixGroups {
    struct Slice {
        std::vector<size_t> jobs;
        int prefix=0;
    };
    std::vector<Slice> slices;
    BatchLayout size{};
    int shared=0;
    int64_t saved=0;

    // Build one compact job list at a time. The chosen leader has the
    // longest prefix in common with the original first job. Therefore a
    // slice never expands repeated private inputs into full copies.
    static std::vector<BatchJob> materialize(const std::vector<BatchJob>& src,const Slice& s) {
        std::vector<BatchJob> out;
        out.reserve(s.jobs.size());
        for(size_t i:s.jobs) {
            const auto& job=src[i];
            const size_t reuse=out.empty()?0:std::max(job.reused,size_t(s.prefix));
            BatchJob part{{},job.limit,job.seed,reuse};
            part.tokens.reserve(job.length()-reuse);
            if(reuse<job.reused)
                part.tokens.insert(part.tokens.end(),src.front().tokens.begin()+reuse,
                                   src.front().tokens.begin()+job.reused);
            part.tokens.insert(part.tokens.end(),job.tokens.begin()+(std::max(reuse,job.reused)-job.reused),
                               job.tokens.end());
            out.push_back(std::move(part));
        }
        return out;
    }

    PrefixGroups()=default;
    PrefixGroups(const std::vector<BatchJob>& jobs,int width,int context,int stride,int threshold,
                 const std::atomic<bool>* stop=nullptr) {
        BatchPlan flat(jobs,width,context,stride);
        size=flat.size;
        shared=flat.first.prefix;
        if(!threshold || jobs.size()<3) return;
        if(threshold<0 || threshold>1048576 || jobs.size()>size_t(std::numeric_limits<int>::max()))
            throw std::invalid_argument("invalid grouping cost or job count");

        auto check=[&] {
            if(stop && stop->load(std::memory_order_relaxed)) throw BatchCancelled{};
        };
        const int n=int(jobs.size());
        auto known=[&](size_t i){ return i?jobs[i].reused:jobs[0].length(); };
        auto prefix=[&](size_t i,size_t j) {
            size_t end=std::min(jobs[i].length(),jobs[j].length())-1;
            size_t k=std::max(size_t(shared),std::min(known(i),known(j)));
            if(k>=end) return end;
            while(k<end && jobs[i].at(k,jobs[0])==jobs[j].at(k,jobs[0])) ++k;
            return k;
        };
        std::vector<size_t> order(n);
        std::iota(order.begin(),order.end(),0);
        std::sort(order.begin(),order.end(),[&](size_t i,size_t j) {
            check();
            size_t k=prefix(i,j);
            size_t x=jobs[i].length()-1,y=jobs[j].length()-1;
            if(k<std::min(x,y)) return jobs[i].at(k,jobs.front())<jobs[j].at(k,jobs.front());
            return x==y ? i<j : x<y;
        });
        // The shortest adjacent LCP splits a lexicographic range. A
        // Cartesian tree represents all candidate subranges in O(n)
        // nodes, including very deep, unbalanced prefix chains.
        struct Gap {
            int length=0,left=-1,right=-1,begin=0,end=0;
            int64_t value=0;
            bool take=false;
        };
        std::vector<Gap> gaps(n-1);
        std::vector<int> stack;
        for(int j=0;j<n-1;++j) {
            check();
            auto& g=gaps[j];
            g.length=int(prefix(order[j],order[j+1]));
            while(!stack.empty() && gaps[stack.back()].length>g.length) {
                g.left=stack.back();
                stack.pop_back();
            }
            if(!stack.empty()) gaps[stack.back()].right=j;
            stack.push_back(j);
        }
        const int root=stack.front();
        std::vector<int> walk{root};
        for(size_t i=0;i<walk.size();++i) {
            const auto& g=gaps[walk[i]];
            if(g.left>=0) walk.push_back(g.left);
            if(g.right>=0) walk.push_back(g.right);
        }
        // Choose a joint prefix, two finer partitions, or the fallback
        // queue. Charge every additional group for rereading the base
        // prefix even when the worker might still have it in the ring.
        for(auto it=walk.rbegin();it!=walk.rend();++it) {
            auto& g=gaps[*it];
            g.begin=g.left<0 ? *it : gaps[g.left].begin;
            g.end=g.right<0 ? *it+2 : gaps[g.right].end;
            int64_t separate=(g.left<0?0:gaps[g.left].value)+(g.right<0?0:gaps[g.right].value);
            int64_t joint=int64_t(g.end-g.begin-1)*(g.length-shared)-shared-threshold;
            g.take=joint>0 && joint>=separate;
            g.value=std::max(joint,separate);
        }
        if(gaps[root].value<=0) return;
        std::vector<bool> grouped(n);
        stack.assign(1,root);
        while(!stack.empty()) {
            int j=stack.back();
            stack.pop_back();
            const auto& g=gaps[j];
            if(g.take) {
                slices.push_back({{order.begin()+g.begin,order.begin()+g.end},g.length});
                for(auto i:slices.back().jobs) grouped[i]=true;
            } else {
                if(g.right>=0) stack.push_back(g.right);
                if(g.left>=0) stack.push_back(g.left);
            }
        }
        Slice rest;
        rest.prefix=shared;
        for(int i=0;i<n;++i) if(!grouped[i]) rest.jobs.push_back(i);
        if(!rest.jobs.empty()) slices.push_back(std::move(rest));
        size={};
        saved=-int64_t(n-1)*shared;
        for(auto& s:slices) {
            check();
            auto first=std::max_element(s.jobs.begin(),s.jobs.end(),
                [&](size_t i,size_t j){return known(i)<known(j);});
            std::iter_swap(first,s.jobs.begin());
            auto part=materialize(jobs,s);
            const BatchPlan plan(part,width,context,stride);
            size.width=std::max(size.width,plan.size.width);
            size.local_rows=std::max(size.local_rows,plan.size.local_rows);
            size.full_rows=std::max(size.full_rows,plan.size.full_rows);
            saved+=int64_t(part.size()-1)*plan.first.prefix;
        }
        if(saved<=0 || slices.size()<2) throw std::logic_error("invalid grouping savings");
    }
};
} // namespace perigee
