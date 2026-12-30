#pragma once

#include <algorithm>
#include <functional>
#include <string>
#include <vector>
#include <icu.h>

namespace perigee {

// BPE pieces can split a Unicode scalar or a stop string at any byte.
// Hold only a partial UTF-8 character and a possible stop prefix. No
// later character of the same draft batch may leak past a matched stop.
class ReplyStream {
public:
    using Emit = std::function<void(const std::string&,const std::string&)>;

    ReplyStream(const std::vector<std::string>& stops, Emit emit) : emit_(std::move(emit)) {
        for (const auto& marker : stops)
            if (!marker.empty()) markers_.emplace_back(marker);
    }

    bool stopped() const { return stopped_; }

    void push(const std::string& channel, const std::string& piece) {
        if (stopped_ || piece.empty()) return;
        if (channel != channel_) {
            flush();
            if (stopped_) return;
            channel_ = channel;
        }
        raw_ += piece;
        size_t ready = raw_.size();
        U8_TRUNCATE_IF_INCOMPLETE(raw_.data(), 0, ready);
        consume(ready);
    }

    void flush() {
        if (stopped_) return;
        if (!raw_.empty()) consume(raw_.size());
        if (!stopped_ && !pending_.empty()) emit_(channel_,pending_);
        pending_.clear();
        for (auto& m : markers_) m.matched = 0;
    }

private:
    struct Marker {
        std::string text;
        std::vector<size_t> fallback;
        size_t matched = 0;
        explicit Marker(const std::string& s) : text(s), fallback(s.size()) {
            for (size_t i = 1, j = 0; i < text.size(); ++i) {
                while (j && s[j] != s[i]) j = fallback[j-1];
                if (s[j] == s[i]) ++j;
                fallback[i] = j;
            }
        }
        size_t push(char c) {
            while (matched && text[matched] != c) matched = fallback[matched-1];
            if (text[matched] == c) ++matched;
            return matched;
        }
    };

    void consume(size_t ready) {
        if (!ready) return;
        std::string clean;
        for (size_t i = 0; i < ready;) {
            auto first = i;
            UChar32 cp;
            U8_NEXT(raw_.data(), i, ready, cp);
            if (cp < 0) clean += "\xef\xbf\xbd";
            else clean.append(raw_, first, i-first);
        }
        raw_.erase(0,ready);
        if (channel_ != "text" || markers_.empty()) {
            emit_(channel_,clean);
            return;
        }
        size_t hold = 0;
        for (char c : clean) {
            hold = 0;
            pending_.push_back(c);
            size_t hit = 0;
            for (auto& m : markers_) {
                auto n = m.push(c);
                hold = std::max(hold,n);
                if (n == m.text.size()) hit = std::max(hit,n);
            }
            if (hit) {
                stopped_ = true;
                hold = hit;
                break;
            }
        }
        size_t count = pending_.size() - hold;
        if (count) emit_(channel_,pending_.substr(0,count));
        pending_.erase(0,count);
    }

    Emit emit_;
    std::vector<Marker> markers_;
    std::string channel_, raw_, pending_;
    bool stopped_ = false;
};

} // namespace perigee
