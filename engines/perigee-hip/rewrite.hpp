#pragma once
#include <algorithm>
#include <cstdint>
#include <vector>
#include <utility>

namespace perigee {

// Track edits to the current prompt. A substitution has to occur twice,
// each time between verified runs. No source or target tokens survive the
// request. Predictions are always checked by the full target.
class RewriteDraft {
    using Ids=std::vector<int32_t>;
    static constexpr int limit=12;
    static constexpr int join=4;
    struct Rule {
        Ids before,after;
        int left=-1;
        int observations=1;
    };
    const Ids* source_;
    std::vector<Rule> rules_;
    Ids pending_;
    int32_t recent_[16]{};
    int kept_=0;
    int cursor_=-1, literal_=0, rest_=0, failures_=0;
    bool enabled_=false;

    void example(int take, int made) {
        if (literal_<join || (!take && !made)) return;
        // Use one real source token as a right anchor for an insertion
        // or deletion, so every rule consumes and produces at least one.
        // Check both sides on insertion. The same delimiter may be
        // used at several places within a row.
        const int left=(!take && cursor_) ? (*source_)[cursor_-1] : -1;
        if (!take || !made) { ++take; ++made; }
        auto pos=source_->begin()+cursor_;
        Ids before(pos,pos+take);
        Ids after(pending_.begin(),pending_.begin()+made);
        for(auto& rule:rules_) if(rule.left==left && rule.before==before) {
            if (rule.after==after) ++rule.observations;
            else if (--rule.observations<=0) {
                rule.after=std::move(after);
                rule.observations=1;
            }
            if (rule.observations>=2) enabled_=true;
            return;
        }
        if(rules_.size()<32) rules_.push_back({std::move(before),std::move(after),left});
    }

    void observe(int32_t token) {
        if (cursor_<0 || cursor_>=int(source_->size())) return;
        if (pending_.empty() && (*source_)[cursor_]==token) {
            ++cursor_;
            ++literal_;
            return;
        }
        pending_.push_back(token);
        if (int(pending_.size())<join) return;
        // Reacquire only after a matching suffix. Short coincidences
        // within the removed or inserted text do not advance the cursor.
        const auto end=pending_.end();
        for(int drop=0;drop<=limit && cursor_+drop+join<=int(source_->size());++drop) {
            if (!std::equal(end-join,end,source_->begin()+cursor_+drop)) continue;
            example(drop,int(pending_.size())-join);
            cursor_+=drop+join;
            pending_.clear();
            literal_=join;
            return;
        }
        if(int(pending_.size())>=limit+join) {
            pending_.clear();
            cursor_=-1;
        }
    }

public:
    explicit RewriteDraft(const Ids* source):source_(source) {}

    void track(int pos,int length) {
        if(!source_ || length<5 || pos<length || pos>=int(source_->size())) return;
        if(cursor_<0 || cursor_>=int(source_->size()) || pending_.size()>=5) {
            cursor_=pos;
            pending_.clear();
            literal_=length;
        }
    }

    template<class Lookup>
    void said(const Ids& output,const Lookup& lookup) {
        if (!source_) return;
        for (int32_t id:output) {
            if (kept_==16) {
                std::move(recent_+1,recent_+16,recent_);
                --kept_;
            }
            recent_[kept_++]=id;
            observe(id);
            if (kept_>=5 && (cursor_<0 || cursor_>=int(source_->size()) || pending_.size()>=5)) {
                auto where=lookup.prompt_suffix(recent_,kept_,int(source_->size()));
                if (where.first) track(where.first,where.second);
            }
        }
    }

    Ids guess(int cap) {
        if (!enabled_ || cursor_<0 || cap<4) return {};
        if (rest_) { --rest_; return {}; }
        int pos=cursor_;
        Ids seq;
        int size=cap+int(pending_.size());
        bool changed=false;
        while (int(seq.size())<size && pos<int(source_->size())) {
            const Rule* best=nullptr;
            for (const auto& rule:rules_) {
                if (rule.observations<2 || pos+rule.before.size()>source_->size() ||
                    (*source_)[pos]!=rule.before.front()) continue;
                if (rule.left>=0 && (pos==0 || (*source_)[pos-1]!=rule.left)) continue;
                if (best && best->before.size()>=rule.before.size()) continue;
                if (std::equal(rule.before.begin(),rule.before.end(),source_->begin()+pos)) best=&rule;
            }
            if (!best) { seq.push_back((*source_)[pos++]); continue; }
            seq.insert(seq.end(),best->after.begin(),best->after.end());
            pos+=int(best->before.size());
            changed=true;
        }
        if (!changed || seq.size()<pending_.size()+4 ||
                !std::equal(pending_.begin(),pending_.end(),seq.begin())) return {};
        return {seq.begin()+pending_.size(),seq.begin()+std::min<int>(int(seq.size()),size)};
    }
    void feedback(int accepted) {
        if(accepted<12) {
            failures_=std::min(5,failures_+1);
            rest_=1<<failures_;
        } else failures_=0;
    }
};

} // namespace perigee
