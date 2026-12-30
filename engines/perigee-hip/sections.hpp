#pragma once

#include <algorithm>
#include <cstdint>
#include <deque>
#include <stdexcept>
#include <unordered_map>
#include <vector>

namespace perigee {

// A section has its own causal state. Only its body enters the global
// attention cache. Later sections replay the chat header and the end of
// the preceding text. No generated tokens participate in segmentation.
struct SectionPlan {
    static constexpr int overlap=512;
    static constexpr int header=64;
    // The suffix runs with normal, document-wide causal attention. It
    // reconnects earlier pages before the question is processed.
    static constexpr int suffix=3072;
    int independent=0;
    static int body(int n,int target) { return n>target+suffix ? n-suffix : n; }
    static constexpr int minimum=4096, maximum=65536;
    struct Span {
        int begin,end,source=-1;
        bool hit() const { return source>=0; }
        int size() const { return end-begin; }
        int floor() const { return begin ? begin-overlap : 0; }
    };
    struct Copy { int source,begin,count; };
    std::vector<Span> work;
    std::vector<Copy> copies;
    int kept=0,read=0,replayed=0,moved=0;
    bool keep_rings=false;

    static bool valid(int target) {
        return target>=minimum && target<=maximum && !(target%512);
    }
    // The encoding must change if the boundaries or attention policy do.
    static uint32_t encoding(int target) {
        if(!valid(target)) throw std::invalid_argument("invalid section size");
        return 0x30000000u | (uint32_t(target/512)<<16);
    }

    // Anchor cuts on local minima of short token sequences. Inserting a
    // sentence should not renumber every cut that follows it. Ties keep
    // the earliest occurrence. Cap gaps even in entirely repetitive text.
    static uint64_t rank(const int32_t* end) {
        uint64_t x=0;
        for(int j=4;j>0;--j) x=x*0x9e3779b185ebca87ull+uint32_t(end[-j]);
        x=(x^(x>>30))*0xbf58476d1ce4e5b9ull;
        x=(x^(x>>27))*0x94d049bb133111ebull;
        return x^(x>>31);
    }
    static std::vector<Span> split(const std::vector<int32_t>& ids,int target) {
        if(!valid(target) || ids.empty() || ids.size()>1048576)
            throw std::invalid_argument("invalid document sections");
        const int n=body(int(ids.size()),target), radius=target/2-1;
        std::vector<Span> spans;
        int start=0;
        auto cut=[&](int end) {
            while(end-start>target*2) {
                spans.push_back({start,start+target});
                start+=target;
            }
            spans.push_back({start,end});
            start=end;
        };
        std::deque<std::pair<uint64_t,int>> q;
        if(n>target) {
            for(int pos=4;pos<n;++pos) {
                const uint64_t h=rank(ids.data()+pos);
                while(!q.empty() && q.front().second<pos-2*radius) q.pop_front();
                while(!q.empty() && q.back().first>h) q.pop_back();
                q.emplace_back(h,pos);
                const int center=pos-radius;
                if(center>radius && q.front().second==center) cut(center);
            }
        }
        cut(n);
        return spans;
    }

    explicit SectionPlan(const std::vector<int32_t>& ids,int target,
                         const std::vector<int32_t>* previous=nullptr) : work(split(ids,target)) {
        independent=work.back().end;
        const int connected=int(ids.size())-independent;
        const bool unchanged=previous && *previous==ids;
        const int prior_body=previous ? body(int(previous->size()),target) : 0;
        using Group=std::vector<Span>;
        std::unordered_map<uint64_t,Group> index;
        auto key=[](const std::vector<int32_t>& v,Span s) {
            return s.size()<4 ? uint64_t(s.size()) : rank(v.data()+s.end)^uint64_t(s.size());
        };
        if(previous && !previous->empty()) {
            for(const auto& old:split(*previous,target)) index[key(*previous,old)].push_back(old);
        }
        const bool same_header=previous && previous->size()>=header && ids.size()>=header &&
            std::equal(ids.begin(),ids.begin()+header,previous->begin());
        for(auto& dst:work) {
            const bool tail=dst.end==independent;
            auto match=index.find(key(ids,dst));
            if(match!=index.end()) for(const auto& src:match->second) {
                // The tail supplies absolute RoPE positions to subsequent
                // questions. Full-cache values from interior pages have no
                // absolute position and may be reused at a different offset.
                if(src.size()!=dst.size() || bool(src.begin)!=bool(dst.begin) ||
                   tail!=(src.end==prior_body) || (tail && (!unchanged || src.end!=dst.end))) continue;
                if(dst.begin && !same_header) continue;
                const int extra=dst.begin ? overlap-header : 0;
                // The rank is only an index. Check every input ID, including
                // the overlap, before copying anything off the previous page.
                if(!std::equal(ids.begin()+dst.begin-extra,ids.begin()+dst.end,
                               previous->begin()+src.begin-extra)) continue;
                dst.source=src.begin;
                if(src.begin==dst.begin) break;
            }
            if(!dst.hit()) {
                read+=dst.size();
                if(dst.begin) replayed+=overlap;
                continue;
            }
            kept+=dst.size();
            if(dst.source!=dst.begin) moved+=dst.size();
            if(tail) keep_rings=true;
            if(!copies.empty() && copies.back().begin+copies.back().count==dst.begin &&
               copies.back().source+copies.back().count==dst.source)
                copies.back().count+=dst.size();
            else copies.push_back({dst.source,dst.begin,dst.size()});
        }
        // An edited document always needs the last independent page to
        // restore live SWA history for the new globally conditioned suffix.
        if(keep_rings) {
            copies.back().count+=connected;
            kept+=connected;
        } else read+=connected;
    }

    static std::vector<int32_t> inputs(const std::vector<int32_t>& ids,Span page) {
        std::vector<int32_t> tokens;
        tokens.reserve(page.end-page.floor());
        if(page.begin) tokens.insert(tokens.end(),ids.begin(),ids.begin()+header);
        tokens.insert(tokens.end(),ids.begin()+page.floor()+(page.begin?header:0),ids.begin()+page.end);
        return tokens;
    }
};

} // namespace perigee
