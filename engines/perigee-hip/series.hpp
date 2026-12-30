#pragma once
#include <algorithm>
#include <array>
#include <cstdint>
#include <string>
#include <string_view>
#include <vector>

namespace perigee {

// A decimal piece can have leading zeroes. Keep a separate key for each
// spelling. Ignore pieces containing spaces, punctuation or control bytes.
class DecimalPieces {
    std::vector<uint16_t> index_;
    std::array<int32_t,1111> back_{};
    int32_t message_=-1;

    static int key(std::string_view s) {
        if (s.empty() || s.size()>3) return 0;
        int value=s.size()==1 ? 0 : s.size()==2 ? 10 : 110;
        int x=0;
        for(char c:s) {
            if (c<'0' || c>'9') return 0;
            x=x*10+c-'0';
        }
        return value+x+1;
    }
public:
    template<class Tokenizer> void load(const Tokenizer& t) {
        index_.assign(t.vocab_size(),0);
        back_.fill(-1);
        message_=-1;
        for (int32_t i=0;i<int32_t(index_.size());++i) {
            const auto token=t.decode_token(i);
            if (token=="<|message|>") message_=i;
            int k=key(token);
            if (!k) continue;
            index_[i]=uint16_t(k);
            back_[k]=i;
        }
    }
    bool number(int32_t id,int& len,int& v) const {
        if (uint32_t(id)>=index_.size()) return false;
        const int k=index_[id];
        if (!k) return false;
        len=k<=10 ? 1 : k<=110 ? 2 : 3;
        v=k-(len==1 ? 1 : len==2 ? 11 : 111);
        return true;
    }
    int32_t message() const { return message_; }
    int32_t find(std::string_view s) const {
        int k=key(s);
        return k ? back_[k] : -1;
    }
};

// Learn a repeating template entirely from already emitted tokens of this
// reply. Columns may be literal, cyclic, or decimal counters of either sign.
// These are speculative proposals only. Normal target verification and the
// caller's sampler still decide every token, including each change of digit.
class SeriesDraft {
    struct Atom {
        int32_t value;
        int digits;
        bool operator==(const Atom&) const = default;
    };
    static constexpr int longest=128;
    const DecimalPieces* pieces_;
    std::vector<Atom> seq_;
    std::vector<Atom> hints_;
    bool near_end_=false;
    int pause_=0;
    int backoff_=1;
    int previous_=0;

    // Require the same layout in three repetitions. Try shorter periods
    // first. Reject coincidences with many differing codes or words.
    bool matches(int d) const {
        const int n=int(seq_.size());
        if (d<4 || n<3*d) return false;
        int fixed=0, variable=0, numbers=0, advancing=0;
        for(int j=n-1;j>=n-d;--j) {
            Atom a=seq_[j], b=seq_[j-d], c=seq_[j-2*d];
            if (a.digits && b.digits && c.digits) {
                ++numbers;
                if (a.value!=b.value && a.value-b.value==b.value-c.value) ++advancing;
            } else if (a==b && b==c) ++fixed;
            else if (++variable*6>d) return false;
        }
        // A constant date or a single changing field is common in
        // prose. Ask for a fourth period in the absence of progression.
        return fixed*2>=d && (advancing || (n>=4*d && fixed*5>=4*d && numbers+variable>0));
    }

    Atom project(const std::vector<Atom>& data,int d) const {
        const int n=int(data.size());
        const Atom a=data[n-d], b=data[n-2*d], c=data[n-3*d];
        if (a.digits && b.digits && c.digits && a.value-b.value==b.value-c.value && a.value!=b.value) {
            const int next=a.value+(a.value-b.value);
            if (next>=0 && next<=999999999) {
                int w=int(std::to_string(next).size());
                if (a.digits==b.digits && int(std::to_string(a.value).size())<a.digits) w=std::max(w,a.digits);
                // Preserve a descending fixed-width counter through a
                // power of ten if the prompt also used a padded endpoint.
                if (w<a.digits && a.digits==b.digits)
                    for (auto x:hints_)
                        if (x.digits==a.digits && x.value<=next) w=x.digits;
                return {next,w};
            }
        }
        // Reuse the smallest cycle with a matching recent history. A
        // repeated column can change every other row or every few rows.
        for (int k=1;k<=8 && (k+2)*d<=n;++k)
            if (a==data[n-(k+1)*d] && b==data[n-(k+2)*d]) return data[n-k*d];
        return a;
    }

    static std::string spelling(Atom x) {
        auto s=std::to_string(x.value);
        if (int(s.size())<x.digits) s.insert(0,x.digits-s.size(),'0');
        return s;
    }

public:
    explicit SeriesDraft(const DecimalPieces* p=nullptr,const std::vector<int32_t>* request=nullptr):pieces_(p) {
        if (!pieces_ || !request) return;
        // Only consult a short, recent message with a few numeric fields.
        // Hints can shorten a speculative block. The target model always
        // decides where the answer ends and which tokens are committed.
        auto begin=request->end()-std::min<size_t>(request->size(),512);
        auto i=request->end();
        while(i!=begin && i[-1]!=pieces_->message()) --i;
        said(std::vector<int32_t>(i,request->end()));
        for(auto x:seq_) if(x.digits) {
            if(hints_.size()>=16) { hints_.clear(); break; }
            hints_.push_back(x);
        }
        seq_.clear();
    }
    void said(const std::vector<int32_t>& ids) {
        if (!pieces_) return;
        for(int32_t id:ids) {
            int len=0,v=0;
            if (!pieces_->number(id,len,v)) seq_.push_back({id,0});
            else if (!seq_.empty() && (seq_.back().digits==3 || seq_.back().digits==6)) {
                auto& a=seq_.back();
                a.value=a.value*(len==3 ? 1000 : len==2 ? 100 : 10)+v;
                a.digits+=len;
            } else seq_.push_back({v,len});
        }
        if (seq_.size()>12*longest) seq_.erase(seq_.begin(),seq_.end()-10*longest);
    }

    std::vector<int32_t> guess(int cap) {
        std::vector<int32_t> out;
        if (!pieces_ || cap<4 || seq_.size()<12) return out;
        if (pause_) { --pause_; return out; }
        int stride=previous_;
        if (!matches(stride)) {
            for (stride=4;stride<=longest && !matches(stride);++stride) {}
            if (stride>longest) return out;
        }
        previous_=stride;
        if (near_end_) cap=std::min(cap,31);
        near_end_=false;
        auto temp=seq_;
        int trim=0;
        // A verifier can stop inside a multi-piece number. If its prefix
        // agrees with the observed progression, complete that number first.
        if ((temp.back().digits==3 || temp.back().digits==6) && int(temp.size())>3*stride) {
            const auto partial=temp.back();
            temp.pop_back();
            const auto full=project(temp,stride);
            if (full.digits>partial.digits && spelling(full).starts_with(spelling(partial))) trim=partial.digits;
            else temp.push_back(partial);
        }
        while (int(out.size())<cap) {
            const auto next=project(temp,stride);
            if (cap>=63 && next.digits && !hints_.empty()) {
                const int n=int(temp.size());
                const auto a=temp[n-stride], b=temp[n-2*stride];
                if (a.digits && b.digits && a.value!=b.value &&
                    next.value-a.value==a.value-b.value) {
                    for (auto x:hints_) if (x.value==next.value) {
                        // Approach a possible endpoint in progressively
                        // smaller power-of-two verifier tiles.
                        const int estimate=int(out.size())+stride;
                        int rows=32;
                        while (rows<=cap && rows+rows/4<estimate) rows*=2;
                        cap=std::min(cap,rows-1);
                        if (int(out.size())>=cap) {
                            out.resize(cap);
                            return out;
                        }
                        near_end_=true;
                        break;
                    }
                }
            }
            temp.push_back(next);
            if (!next.digits) {
                out.push_back(next.value);
                continue;
            }
            const auto s=spelling(next);
            for(size_t j=trim;j<s.size() && int(out.size())<cap;j+=3) {
                int32_t id=pieces_->find(std::string_view(s).substr(j,3));
                if (id<0) return out;
                out.push_back(id);
            }
            trim=0;
        }
        return out;
    }
    void feedback(int accepted) {
        if (accepted<12) {
            previous_=0;
            pause_=backoff_;
            backoff_=std::min(16,backoff_*2);
        } else backoff_=1;
    }
};

} // namespace perigee
