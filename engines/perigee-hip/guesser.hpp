#pragma once
// Perigee-HIP Phase 2: Adaptive Hybrid Guesser (Lookup + Hint + ProjectIndex + DFlash-2 + Bayesian Luck/Costs)
// Direct high-performance C++20 port of hypergravity-reference/mlx_worker/drafts.py
// + Muse-Glimmer 1.5 channel/tool-call streaming parser (to=self, to=user, to=commentary, <atem:function_calls>).

#include "json.hpp"
#include "muse_tools.hpp"
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <functional>
#include <string>
#include <string_view>
#include <unordered_map>
#include <utility>
#include <vector>

namespace perigee {

static constexpr int GUESSER_MOST = 31;
static constexpr int32_t GUESSER_GAP = -1;
static constexpr int PROJECT_MIN_MATCH = 6;
static constexpr int PROJECT_MAX_MATCH = 12;
static constexpr int PROJECT_MAX_PLACES = 32;

struct TriKey {
    int32_t a, b, c;
    bool operator==(const TriKey& o) const noexcept { return a == o.a && b == o.b && c == o.c; }
};

struct TriKeyHash {
    size_t operator()(const TriKey& k) const noexcept {
        uint64_t h = (uint64_t)(uint32_t)k.a * 0x9E3779B97F4A7C15ULL;
        h ^= (uint64_t)(uint32_t)k.b * 0xBF58476D1CE4E5B9ULL;
        h ^= (uint64_t)(uint32_t)k.c * 0x94D049BB133111EBULL;
        h ^= h >> 30;
        return (size_t)h;
    }
};

// ============================================================================
// 1. In-Conversation + Edited-File Hint N-Gram Lookup (exact drafts.py semantics!)
// ============================================================================
class TokenLookup {
public:
    void clear() {
        text_.clear();
        heads_.clear();
        previous_.clear();
        said_.clear();
        at_ = 0;
    }

    size_t size() const { return text_.size(); }
    // A repeated form in the source is a stronger signal than a
    // numerical progression in the answer. Check the source boundary
    // even when the same phrase was also seen in earlier output.
    bool copying_input(int limit) const {
        constexpr int required=8;
        const int n=int(said_.size());
        if(n<required || limit<=required || heads_.empty()) return false;
        auto follows=[&](int p) {
            return p>=required && p<limit && p<int(text_.size()) && text_[p]>=0 &&
                   std::equal(said_.end()-required,said_.end(),text_.begin()+p-required);
        };
        if(follows(at_)) return true;
        int budget=48;
        for(int p=heads_[bucket({said_[n-3],said_[n-2],said_[n-1]})];p && budget--;p=previous_[p])
            if(follows(p)) return true;
        return false;
    }

    // Locate a unique suffix entirely within the original prompt. Generated
    // tokens and hints share this table but must never be source positions.
    std::pair<int,int> prompt_suffix(const int32_t* ids,int n,int limit) const {
        if (n<5 || heads_.empty()) return {};
        int best=0, length=4, budget=96;
        for (int p=heads_[bucket({ids[n-3],ids[n-2],ids[n-1]})]; p; p=previous_[p]) {
            if (!budget--) return {};
            if (p>=limit) continue;
            int k=3;
            while(k<p && k<n && ids[n-1-k]==text_[p-1-k]) ++k;
            if (k>length) { length=k; best=p; }
            else if (k==length) best=0;
        }
        return best ? std::pair<int,int>{best,length} : std::pair<int,int>{};
    }

    // A conversation edit, a retry and the next turn all keep the index of
    // the longest identical prefix. The gap separates prompts from hints and
    // generated material, so an old answer cannot leak into a new lookup.
    void start(const std::vector<int32_t>& prompt) {
        const auto shared = std::mismatch(prompt.begin(),prompt.end(),text_.begin(),text_.end());
        auto keep = (size_t)(shared.first - prompt.begin());
        if (2 * keep < text_.size()) {
            // Rebuilding a short prefix costs less than unlinking a long suffix.
            clear();
            keep = 0;
        } else {
            rewind(keep);
        }
        append(prompt,keep);
        begin(prompt);
    }

    void add(const std::vector<int32_t>& tokens, bool apart = false) {
        if (apart && !text_.empty()) gap();
        append(tokens,0);
    }

    void begin(const std::vector<int32_t>& before) {
        if (!text_.empty()) gap();
        // Keep last 64 context tokens in `said_` (enough for 32-token match lookback!)
        size_t keep = std::min<size_t>(before.size(), 64);
        said_.assign(before.end() - (ptrdiff_t)keep, before.end());
        at_ = 0;
    }

    // Hint text (e.g., file about to be edited/rewritten): index it for immediate verbatim trigram matching!
    void follow(const std::vector<int32_t>& tokens) {
        if (tokens.empty()) return;
        add(tokens, true);
        int begin_pos = (int)text_.size() - (int)tokens.size();
        int done = 0;
        int lim = (int)std::min<size_t>({64, tokens.size(), said_.size()});
        for (int n = lim; n > 0; --n) {
            bool eq = true;
            for (int i = 0; i < n; ++i) {
                if (said_[said_.size() - n + i] != tokens[i]) { eq = false; break; }
            }
            if (eq) { done = n; break; }
        }
        at_ = (done > 0) ? (begin_pos + done) : 0;
        gap();
    }

    void said(const std::vector<int32_t>& tokens) {
        for (int32_t tok : tokens) {
            if (at_ > 0 && at_ < (int)text_.size() && text_[at_] == tok) {
                at_++;
            } else if (at_ > 0) {
                int nr = near_resync(tok);
                if (nr > 0) at_ = nr;
            }
        }
        said_.insert(said_.end(), tokens.begin(), tokens.end());
        if (said_.size() > 256) {
            said_.erase(said_.begin(), said_.begin() + (ptrdiff_t)(said_.size() - 128));
        }
        add(tokens, false);
    }

    // Returns (guessed_tokens, match_length)
    std::pair<std::vector<int32_t>, int> guess(int most) {
        if (most <= 0) return {{}, 0};
        if (said_.size() < 3) return {{}, 0};
        size_t sn = said_.size();
        TriKey key{said_[sn - 3], said_[sn - 2], said_[sn - 1]};
        if (heads_.empty()) return {{}, 0};

        constexpr int bonus = 8;
        int best_at = 0, best_len = 0;

        auto check_pos = [&](int at) {
            if (at <= 0 || at >= (int)text_.size() || text_[at] < 0) return;
            int length = 0;
            int max_l = (int)std::min<size_t>(32, sn);
            while (length < max_l && at > length && text_[at - 1 - length] == said_[sn - 1 - length]) {
                ++length;
            }
            if (length == 0) return;
            int cur_score  = length + ((at == at_) ? bonus : 0);
            int best_score = best_len + ((best_at == at_ && best_len > 0) ? bonus : 0);
            if (cur_score >= best_score) {
                best_at = at;
                best_len = length;
            }
        };

        // Reproduce the old oldest-to-newest tie break over the newest 24
        // occurrences without allocating a vector per distinct trigram.
        int places[24], count = 0;
        for (int p = heads_[bucket(key)]; p && count < 24; p = previous_[p])
            places[count++] = p;
        while (count) check_pos(places[--count]);
        if (at_ > 0) check_pos(at_);

        if (best_len < 3 && !(best_at == at_ && best_len >= 2)) {
            return {{}, 0};
        }
        at_ = best_at;
        return {up_to_gap(best_at, most), best_len};
    }

    // Continue the current matched run only while the earlier proposal
    // and this index agree. Never step across a prompt or hint boundary.
    bool extend(std::vector<int32_t>& proposal,int wanted) const {
        if (wanted<=int(proposal.size()) || at_<=0 || at_>=int(text_.size())) return false;
        auto run=up_to_gap(at_,wanted);
        if (int(run.size())<wanted || !std::equal(proposal.begin(),proposal.end(),run.begin())) return false;
        proposal.swap(run);
        return true;
    }

private:
    void gap() {
        text_.push_back(GUESSER_GAP);
        previous_.push_back(0);
    }

    bool eligible(size_t p) const {
        return p >= 3 && text_[p]>=0 && text_[p-1]>=0 && text_[p-2]>=0 && text_[p-3]>=0;
    }

    TriKey at(size_t p) const { return {text_[p-3], text_[p-2], text_[p-1]}; }

    size_t bucket(const TriKey& key) const {
        const size_t mask = heads_.size() - 1;
        size_t b = TriKeyHash{}(key) & mask;
        while (heads_[b] && !(at(heads_[b]) == key)) b = (b+1) & mask;
        return b;
    }

    void rewind(size_t keep) {
        // Slots were first occupied in token order. Removing in reverse
        // first-use order leaves no earlier probe chain with a hole.
        for (size_t n=text_.size(); n>keep; --n) {
            const size_t p=n-1;
            if (eligible(p)) heads_[bucket(at(p))] = previous_[p];
        }
        text_.resize(keep);
        previous_.resize(keep);
    }

    void append(const std::vector<int32_t>& tokens, size_t skip) {
        if (skip == tokens.size()) return;
        size_t first = text_.size();
        const size_t needed = first + tokens.size() - skip;
        if (needed * 3 > heads_.size() * 2) {
            size_t cap = 512;
            while (needed * 3 > cap * 2) cap *= 2;
            heads_.assign(cap,0);
            text_.reserve(cap * 2 / 3 + 2);
            previous_.reserve(cap * 2 / 3 + 2);
            first = 0;
        }
        text_.insert(text_.end(),tokens.begin()+(ptrdiff_t)skip,tokens.end());
        previous_.resize(needed);
        for (size_t p = std::max<size_t>(3,first); p < needed; ++p) {
            if (!eligible(p)) continue;
            auto& head = heads_[bucket(at(p))];
            previous_[p] = head;
            head = (int)p;
        }
    }

    int near_resync(int32_t tok) const {
        int lo = std::max(0, at_ - 2);
        int hi = std::min((int)text_.size(), at_ + 24);
        for (int p = lo; p < hi; ++p) {
            if (text_[p] == tok) return p + 1;
        }
        return 0;
    }

    std::vector<int32_t> up_to_gap(int at, int most) const {
        std::vector<int32_t> out;
        out.reserve((size_t)most);
        int hi = std::min((int)text_.size(), at + most);
        for (int p = at; p < hi; ++p) {
            if (text_[p] < 0) break;
            out.push_back(text_[p]);
        }
        return out;
    }

    std::vector<int32_t> text_;
    std::vector<int> heads_, previous_;
    std::vector<int32_t> said_;
    int at_ = 0;
};

// ============================================================================
// 2. Compact Project-Wide Trigram Index + Matcher (exact drafts.py semantics!)
// ============================================================================
class ProjectIndex {
public:
    std::vector<int32_t> text;
    std::vector<int32_t> file_of;
    std::vector<int> file_ends;
    std::unordered_map<TriKey, std::vector<int>, TriKeyHash> after;
    int file_count = 0;

    void build(const std::vector<std::pair<std::string, std::string>>& files,
               const std::function<std::vector<int32_t>(const std::string&)>& encode_fn) {
        text.clear(); file_of.clear(); file_ends.clear(); after.clear();
        file_count = (int)files.size();
        for (int fid = 0; fid < file_count; ++fid) {
            auto toks = encode_fn(files[fid].second);
            if (!toks.empty() && !text.empty()) {
                text.push_back(GUESSER_GAP);
                file_of.push_back(GUESSER_GAP);
            }
            int start = (int)text.size();
            if (!toks.empty()) {
                text.insert(text.end(), toks.begin(), toks.end());
                file_of.insert(file_of.end(), toks.size(), fid);
            }
            int stop = (int)text.size();
            file_ends.push_back(stop);
            for (int end = start + 3; end < stop; ++end) {
                auto& places = after[{text[end - 3], text[end - 2], text[end - 1]}];
                if ((int)places.size() < PROJECT_MAX_PLACES) places.push_back(end);
            }
        }
    }

    bool empty() const { return text.empty(); }
};

class ProjectMatcher {
public:
    explicit ProjectMatcher(const ProjectIndex* idx = nullptr,
                            int min_match = PROJECT_MIN_MATCH,
                            int max_match = PROJECT_MAX_MATCH)
        : index_(idx), min_match_(std::max(3, min_match)), max_match_(std::max(min_match_, max_match)) {
        if (idx) {
            last_used_.assign((size_t)idx->file_count, 0);
            cursor_.assign((size_t)idx->file_count, -1);
        }
    }

    void begin(const std::vector<int32_t>& before) {
        size_t keep = std::min<size_t>(before.size(), 32);
        said_.assign(before.end() - (ptrdiff_t)keep, before.end());
        last_hit_ = {-1, -1};
    }

    void said(const std::vector<int32_t>& tokens) {
        said_.insert(said_.end(), tokens.begin(), tokens.end());
        if (said_.size() > 128) said_.erase(said_.begin(), said_.begin() + (ptrdiff_t)(said_.size() - 64));
    }

    void mark_hit(int right) {
        if (right > 0 && last_hit_.first >= 0 && last_hit_.first < (int)last_used_.size()) {
            last_used_[last_hit_.first] = ++tick_;
            cursor_[last_hit_.first] = last_hit_.second + right + 1;
        }
    }

    std::pair<std::vector<int32_t>, int> guess(int most) {
        if (!index_ || index_->empty() || most <= 0 || (int)said_.size() < min_match_) {
            last_hit_ = {-1, -1};
            return {{}, 0};
        }
        size_t sn = said_.size();
        auto it = index_->after.find({said_[sn - 3], said_[sn - 2], said_[sn - 1]});
        if (it == index_->after.end()) {
            last_hit_ = {-1, -1};
            return {{}, 0};
        }

        const auto& text = index_->text;
        const auto& fof  = index_->file_of;
        int max_len = std::min(max_match_, (int)sn);

        int best_at = -1, best_len = 0, best_rec = -1, best_file = -1;
        bool best_cur = false;

        for (int at : it->second) {
            if (at >= (int)text.size()) continue;
            int fid = fof[at];
            if (fid < 0) continue;
            int rec = last_used_[fid];
            bool is_cur = (at == cursor_[fid]);

            if (best_len > 0) {
                bool can_tie  = (rec > best_rec) || (rec == best_rec && is_cur && !best_cur);
                bool can_beat = (best_len < max_len) && (at > best_len) && (text[at - 1 - best_len] == said_[sn - 1 - best_len]);
                if (!can_beat && !can_tie) continue;
                if (!can_beat && (at < best_len || text[at - best_len] != said_[sn - best_len])) continue;
            } else if (at < min_match_ || text[at - min_match_] != said_[sn - min_match_]) {
                continue;
            }

            int length = 3;
            while (length < max_len && at > length && text[at - 1 - length] == said_[sn - 1 - length]) ++length;
            if (length < min_match_) continue;

            if (length > best_len || (length == best_len && (rec > best_rec || (rec == best_rec && is_cur && !best_cur)))) {
                best_at = at; best_len = length; best_rec = rec; best_file = fid; best_cur = is_cur;
            }
        }

        if (best_at < 0) {
            last_hit_ = {-1, -1};
            return {{}, 0};
        }
        last_hit_ = {best_file, best_at};
        int stop = std::min(best_at + most, index_->file_ends[best_file]);
        return {std::vector<int32_t>(text.begin() + best_at, text.begin() + stop), best_len};
    }

private:
    const ProjectIndex* index_ = nullptr;
    int min_match_ = PROJECT_MIN_MATCH;
    int max_match_ = PROJECT_MAX_MATCH;
    std::vector<int32_t> said_;
    std::vector<int> last_used_;
    std::vector<int> cursor_;
    int tick_ = 0;
    std::pair<int, int> last_hit_{-1, -1};
};

// ============================================================================
// 3. Hardware-Calibrated Costs + Bayesian Luck + Adaptive Hybrid Guesser
// ============================================================================
class StepCosts {
public:
    // Calibrated directly from RX 7900 XTX Perigee-HIP Phase 1 measurements:
    //   M=1  = 20.4 ms (1.00x)
    //   M=4  = 22.8 ms (1.12x)
    //   M=8  = 23.5 ms (1.15x)
    //   M=11 = 24.5 ms (1.20x)
    //   M=16 = 25.5 ms (1.25x)
    //   M=24 = 32.0 ms (1.57x)
    //   M=32 = 34.0 ms (1.67x)
    //   DFlash-2 helper overhead = ~4.8 ms (~0.23x of M=1!)
    static constexpr int N_BUCKETS = 8;
    static constexpr std::array<int, N_BUCKETS> SIZES = {1, 2, 4, 8, 12, 16, 24, 32};

    double one_sec = 0.0205;
    std::array<double, N_BUCKETS> share  = {1.00, 1.06, 1.12, 1.16, 1.21, 1.26, 1.56, 1.66};
    std::array<double, N_BUCKETS> helped = {1.23, 1.29, 1.35, 1.39, 1.44, 1.49, 1.80, 1.90};
    int steps = 0;

    int bucket(int rows) const {
        for (int i = 0; i < N_BUCKETS; ++i) if (rows <= SIZES[i]) return i;
        return N_BUCKETS - 1;
    }

    double of(int rows, bool is_helper = false) const {
        int b = bucket(rows);
        return one_sec * (is_helper ? helped[b] : share[b]);
    }

    void learn(int rows, double seconds, bool is_helper = false) {
        if (seconds <= 1e-6) return;
        steps++;
        double off = seconds / of(rows, is_helper);
        off = (steps < 4) ? std::clamp(off, 0.4, 2.5) : std::clamp(off, 0.5, 2.0);
        one_sec *= std::pow(off, std::max(0.15, 1.0 / steps));
        if (rows > 1) {
            int b = bucket(rows);
            double& s = is_helper ? helped[b] : share[b];
            s = std::clamp(s * std::pow(off, 0.04), 1.0, 6.0);
        }
    }
};

class BayesianLuck {
public:
    static constexpr int N_CH = 14;
    static constexpr std::array<double, N_CH> CHANCES = {
        0.02, 0.08, 0.18, 0.30, 0.42, 0.54, 0.65, 0.74, 0.81, 0.87, 0.915, 0.95, 0.975, 0.99
    };
    static constexpr double FORGET = 0.04;

    explicit BayesianLuck(double usual = 0.85) {
        double u_odds = odds(usual);
        double sum = 0.0;
        for (int i = 0; i < N_CH; ++i) {
            double d = odds(CHANCES[i]) - u_odds;
            usual_[i] = std::exp(-0.35 * d * d);
            sum += usual_[i];
        }
        for (int i = 0; i < N_CH; ++i) {
            usual_[i] /= sum;
            now_[i] = usual_[i];
        }
    }

    // Returns probability that first k guesses survive (for k = 1 .. signs.size())
    std::vector<double> alive(const std::vector<double>& signs) const {
        std::array<double, N_CH> left = now_;
        std::vector<double> out;
        out.reserve(signs.size());
        for (double sign : signs) {
            double s = 0.0;
            for (int i = 0; i < N_CH; ++i) {
                left[i] *= with_sign(CHANCES[i], sign);
                s += left[i];
            }
            out.push_back(s);
        }
        return out;
    }

    void learn(const std::vector<double>& signs, int right) {
        std::array<double, N_CH> w = now_;
        int lim = std::min<int>((int)signs.size(), right + 1);
        for (int n = 0; n < lim; ++n) {
            for (int i = 0; i < N_CH; ++i) {
                double c = with_sign(CHANCES[i], signs[n]);
                w[i] *= (n < right) ? c : (1.0 - c);
            }
        }
        double sum = 0.0;
        for (double v : w) sum += v;
        if (sum <= 1e-30) {
            now_ = usual_;
            return;
        }
        for (int i = 0; i < N_CH; ++i) {
            now_[i] = (1.0 - FORGET) * (w[i] / sum) + FORGET * usual_[i];
        }
    }

private:
    static double odds(double c) { return std::log(c / (1.0 - c)); }
    static double with_sign(double c, double sign) { return (c * sign) / (1.0 - c + c * sign); }

    std::array<double, N_CH> usual_{};
    std::array<double, N_CH> now_{};
};

enum class DraftSource { None, TextLookup, ProjectLookup, DFlashHelper };

struct GuessPlan {
    DraftSource source = DraftSource::None;
    std::vector<int32_t> tokens;
    int count = 0;
    int match_len = 0;
    std::vector<double> signs;
};

class HybridGuesser {
public:
    HybridGuesser(TokenLookup* lookup, StepCosts* costs, int helper_most,
                  bool enable_lookup = true, ProjectMatcher* project = nullptr)
        : lookup_(lookup), costs_(costs), helper_most_(helper_most),
          enable_lookup_(enable_lookup), project_(project),
          luck_helper_(0.78), luck_text_(0.68), luck_verbatim_(0.96), luck_project_(0.88) {}

    void said(const std::vector<int32_t>& tokens) {
        if (lookup_) lookup_->said(tokens);
        if (project_) project_->said(tokens);
    }

    GuessPlan plan(int room) {
        if (room <= 0) return {};

        GuessPlan best;
        double min_speed = 1.03 / costs_->of(1, false);
        double best_speed = min_speed;

        // Pre-warmed HIP graph draft counts: {4, 7, 10, 15, 23, 31} -> M = {5, 8, 11, 16, 24, 32}!
        auto snap_lookup = [](int want, int avail) {
            static constexpr int B[] = {31, 23, 15, 10, 7, 4};
            for (int b : B) {
                if (want >= b && avail >= b) return b;
            }
            return std::min(want, avail);
        };

        // 1. Evaluate DFlash-2 helper (adaptive n_draft in {6, 10, 15} snapped to pre-warmed buckets!)
        if (helper_most_ > 0) {
            int max_h = std::min(helper_most_, room);
            std::vector<double> h_signs((size_t)max_h, 1.0);
            auto [h_cnt, h_spd] = most_worth(luck_helper_, h_signs, true);
            if (h_spd > best_speed && h_cnt > 0) {
                int chosen;
                if (h_cnt >= 14 && max_h >= 15)      chosen = 15;
                else if (h_cnt >= 7 && max_h >= 10)  chosen = 10;
                else if (max_h >= 6)                 chosen = 6;
                else                                 chosen = max_h;
                best.source = DraftSource::DFlashHelper;
                best.count  = chosen;
                best.signs.assign((size_t)chosen, 1.0);
                best_speed  = h_spd;
            } else if (!resting()) {
                int probe = std::min(max_h, 6);
                if (probe > 0) {
                    best.source = DraftSource::DFlashHelper;
                    best.count  = probe;
                    best.signs.assign((size_t)probe, 1.0);
                }
            }
        }

        // 2. Evaluate in-conversation + hint Lookup (0 ms draft latency, up to 31 tokens!)
        //    When DFlash-2 helper is active, ONLY override DFlash-2 on genuine verbatim matches (match_len >= 6)
        //    so short 3-5 token prompt echoes during reasoning NEVER cause 0/23 misses or poison throughput!
        if (enable_lookup_ && lookup_) {
            auto [found, match_len] = lookup_->guess(std::min(GUESSER_MOST, room));
            const int min_req = (helper_most_ > 0) ? 6 : 3;
            if (!found.empty() && match_len >= min_req) {
                const bool is_verbatim = (match_len >= 6);
                const BayesianLuck& lk = is_verbatim ? luck_verbatim_ : luck_text_;
                double s = agreeing_sign(match_len);
                std::vector<double> t_signs(found.size(), s);
                auto [t_cnt, t_spd] = most_worth(lk, t_signs, false);
                if (is_verbatim && (int)found.size() >= 4) {
                    int want = std::max(t_cnt, std::min<int>((int)found.size(), GUESSER_MOST));
                    int snapped = snap_lookup(want, (int)found.size());
                    if (snapped > 0 && t_spd >= best_speed * 0.85) {
                        best.source    = DraftSource::TextLookup;
                        best.count     = snapped;
                        best.match_len = match_len;
                        best.tokens.assign(found.begin(), found.begin() + snapped);
                        best.signs.assign((size_t)snapped, s);
                        best_speed     = std::max(best_speed, t_spd);
                    }
                } else if (t_cnt > 0 && t_spd > best_speed) {
                    int snapped = snap_lookup(t_cnt, (int)found.size());
                    if (snapped > 0) {
                        best.source    = DraftSource::TextLookup;
                        best.count     = snapped;
                        best.match_len = match_len;
                        best.tokens.assign(found.begin(), found.begin() + snapped);
                        best.signs.assign((size_t)snapped, s);
                        best_speed     = t_spd;
                    }
                }
            }
        }

        // 3. Evaluate ProjectIndex trigram matcher (0 ms draft latency!)
        if (enable_lookup_ && project_) {
            auto [found, match_len] = project_->guess(std::min(GUESSER_MOST, room));
            if (!found.empty()) {
                double s = agreeing_sign(match_len);
                std::vector<double> p_signs(found.size(), s);
                auto [p_cnt, p_spd] = most_worth(luck_project_, p_signs, false);
                if (p_cnt > 0 && p_spd > best_speed) {
                    int snapped = snap_lookup(p_cnt, (int)found.size());
                    if (snapped > 0) {
                        best.source    = DraftSource::ProjectLookup;
                        best.count     = snapped;
                        best.match_len = match_len;
                        best.tokens.assign(found.begin(), found.begin() + snapped);
                        best.signs.assign((size_t)snapped, s);
                        best_speed     = p_spd;
                    }
                }
            }
        }

        return best;
    }

    void learn(const GuessPlan& p, int right, double seconds) {
        if (p.source == DraftSource::DFlashHelper) {
            if (!p.signs.empty()) luck_helper_.learn(p.signs, right);
            tried_ = true;
            if (right > 1) pause_ = 2;
        } else if (p.source == DraftSource::TextLookup) {
            if (!p.signs.empty()) {
                if (p.match_len >= 6) luck_verbatim_.learn(p.signs, right);
                else                  luck_text_.learn(p.signs, right);
            }
        } else if (p.source == DraftSource::ProjectLookup) {
            if (!p.signs.empty()) luck_project_.learn(p.signs, right);
            if (project_) project_->mark_hit(right);
        }
        // The adaptive long-copy verifier has its own horizon. Do not
        // charge a 128-row pass against the 32-row lookup cost bucket.
        if (p.count<=GUESSER_MOST)
            costs_->learn(p.count + 1, seconds, p.source == DraftSource::DFlashHelper);
    }

private:
    static double agreeing_sign(int length) {
        if (length <= 3) return 0.55;
        if (length == 4) return 1.05;
        if (length == 5) return 1.85;
        return std::min(5.0, 2.2 * std::pow(1.35, (double)(length - 5)));
    }

    std::pair<int, double> most_worth(const BayesianLuck& luck, const std::vector<double>& signs, bool is_helper) const {
        auto probs = luck.alive(signs);
        int best_c = 0;
        double best_spd = 0.0;
        double hope = 1.0;
        for (int c = 1; c <= (int)probs.size(); ++c) {
            hope += probs[c - 1];
            double spd = hope / costs_->of(c + 1, is_helper);
            if (spd > best_spd) {
                best_spd = spd;
                best_c = c;
            }
        }
        return {best_c, best_spd};
    }

    bool resting() {
        if (tried_) {
            rest_ = pause_;
            pause_ = std::min(2 * pause_, 32);
            tried_ = false;
        }
        if (rest_ > 0) {
            --rest_;
            return true;
        }
        return false;
    }

    TokenLookup* lookup_ = nullptr;
    StepCosts* costs_ = nullptr;
    int helper_most_ = 0;
    bool enable_lookup_ = true;
    ProjectMatcher* project_ = nullptr;
    BayesianLuck luck_helper_;
    BayesianLuck luck_text_;
    BayesianLuck luck_verbatim_;
    BayesianLuck luck_project_;
    int rest_ = 0;
    int pause_ = 2;
    bool tried_ = false;
};

// ============================================================================
// 4. Muse-Glimmer 1.5 Streaming Channel & <atem:function_calls> Tool Parser
//    Parses:
//      " to=self<|message|>...<|eom|>"         -> event="thought"
//      " to=user<|message|>...<|eot|>"         -> event="text"
//      " to=commentary<|message|>...<|eom|>"   -> event="text"
//      " to=<tool_name><|message|><atem:...>"  -> event="call" (JSON arguments!)
//    A tool request must be complete, addressed to a declared recipient and terminated.
// ============================================================================
struct ParsedToolCall {
    std::string call_id;
    std::string name;
    std::string arguments_json;
};

class MuseChannelParser {
public:
    using EmitFn = std::function<void(const std::string& kind, const std::string& delta)>;
    using CallFn = std::function<void(const ParsedToolCall& call)>;

    MuseChannelParser(EmitFn on_delta, CallFn on_call, const JsonVal* tools, bool names_only = false)
        : on_delta_(std::move(on_delta)), on_call_(std::move(on_call)), tools_(tools), names_only_(names_only) {}

    bool saw_tool_call() const { return call_count_ > 0; }

    void feed(const std::string& piece) {
        if (piece.empty()) return;
        // Handle special Muse delimiter tokens cleanly
        if (piece == "<|eot|>" || piece == "<|end_of_text|>") {
            finish_segment();
            state_ = State::Header;
            buf_.clear();
            return;
        }
        if (piece == "<|eom|>") {
            finish_segment();
            state_ = State::BetweenMsgs;
            buf_.clear();
            return;
        }
        if (piece == "<|start|>") {
            tool_buf_.clear();
            state_ = State::BetweenMsgs;
            buf_.clear();
            return;
        }
        if (piece == "<|message|>") {
            enter_body_from_header();
            return;
        }

        if (state_ == State::BetweenMsgs) {
            buf_ += piece;
            // Expect "assistant to=<recipient>" or " to=<recipient>"
            size_t tp = buf_.find("to=");
            if (tp != std::string::npos) {
                buf_ = buf_.substr(tp);
                state_ = State::Header;
            }
            return;
        }

        if (state_ == State::Header) {
            buf_ += piece;
            // If model emitted raw text without a "to=" header (e.g. raw prompt or fallback),
            // detect quickly and stream as text!
            if (buf_.size() > 64 && buf_.find("to=") == std::string::npos) {
                channel_ = "user";
                state_ = State::Body;
                if (on_delta_) on_delta_("text", buf_);
                buf_.clear();
            }
            return;
        }

        // State::Body
        if (channel_ == "self") {
            if (on_delta_) on_delta_("thought", piece);
        } else if (channel_ == "user" || channel_ == "commentary") {
            if (on_delta_) on_delta_("text", piece);
        } else if (tools_) {
            // Tool call body -> buffer until <|eom|> or <|eot|>
            tool_buf_ += piece;
        }
    }

    // A length limit, cancellation or transport failure cannot authorize
    // a partial tool invocation, even if all XML tags happen to be present.
    void flush() {
        tool_buf_.clear();
        buf_.clear();
        state_ = State::Header;
    }

private:
    enum class State { Header, BetweenMsgs, Body };

    void enter_body_from_header() {
        std::string h = buf_;
        buf_.clear();
        // Trim whitespace
        size_t tp = h.find("to=");
        if (tp != std::string::npos) {
            std::string r = h.substr(tp + 3);
            while (!r.empty() && (r.back() == ' ' || r.back() == '\r' || r.back() == '\n' || r.back() == '\t'))
                r.pop_back();
            channel_ = r.empty() ? "user" : r;
        } else {
            channel_ = "user";
        }
        tool_buf_.clear();
        state_ = State::Body;
    }

    static std::string unescape_xml_attr(const std::string& s) {
        std::string r;
        r.reserve(s.size());
        for (size_t i = 0; i < s.size(); ++i) {
            if (s[i] == '&') {
                if (s.compare(i, 5, "&amp;") == 0) { r.push_back('&'); i += 4; continue; }
                if (s.compare(i, 6, "&quot;") == 0) { r.push_back('"'); i += 5; continue; }
                if (s.compare(i, 5, "&#39;") == 0) { r.push_back('\''); i += 4; continue; }
                if (s.compare(i, 4, "&lt;") == 0) { r.push_back('<'); i += 3; continue; }
                if (s.compare(i, 4, "&gt;") == 0) { r.push_back('>'); i += 3; continue; }
            }
            r.push_back(s[i]);
        }
        return r;
    }

    void finish_segment() {
        if (state_ == State::Body && channel_ != "self" && channel_ != "user" && channel_ != "commentary") {
            if (!tool_buf_.empty()) {
                parse_and_emit_atem(channel_, tool_buf_);
                tool_buf_.clear();
            }
        }
    }

    void parse_and_emit_atem(const std::string& recipient, std::string_view body) {
        if (!tools_ || !tools_->is_array()) return;
        const auto* function = MuseTools(tools_,names_only_).find(recipient);
        if (!function) return;
        const JsonVal* params = function->get("parameters");
        const JsonVal* props = params ? params->get("properties") : nullptr;

        auto whitespace = [&] {
            auto i = body.find_first_not_of(" \t\r\n");
            body.remove_prefix(std::min(i,body.size()));
        };
        auto eat = [&](std::string_view tag) {
            whitespace();
            if (!body.starts_with(tag)) return false;
            body.remove_prefix(tag.size());
            return true;
        };
        auto name = [&]() -> std::string {
            if (!eat("name=\"")) return {};
            auto end = body.find('"');
            if (end == std::string_view::npos) return {};
            auto result = unescape_xml_attr(std::string(body.substr(0,end)));
            body.remove_prefix(end+1);
            return eat(">") ? result : "";
        };

        const bool wrapped = eat("<atem:function_calls>");
        if (!eat("<atem:invoke ") || name() != recipient) return;
        JsonVal args = JsonVal::make_object();
        constexpr std::string_view close = "</atem:parameter>";
        while (eat("<atem:parameter ")) {
            auto key = name();
            if (key.empty() || args.has(key)) return;
            const auto end = body.find(close);
            if (end == std::string_view::npos) return;
            std::string value(body.substr(0,end));
            body.remove_prefix(end + close.size());
            const JsonVal* schema = props ? props->get(key) : nullptr;
            if (!schema && params && !params->get_bool("additionalProperties",true)) return;
            const auto kind = schema ? schema->get_str("type") : "";
            JsonVal parsed;
            if (kind == "string" || (kind.empty() && !(
                    value.starts_with("{") || value.starts_with("[") ||
                    value == "true" || value == "false" || value == "null"))) {
                parsed = JsonVal::make_str(std::move(value));
            } else if (!JsonParser::parse(value, parsed)) {
                if (!kind.empty()) return;
                parsed = JsonVal::make_str(std::move(value));
            }
            if ((kind == "integer" && parsed.type != JsonVal::JInt) ||
                (kind == "number" && !parsed.is_number()) ||
                (kind == "object" && !parsed.is_object()) ||
                (kind == "array" && !parsed.is_array()) ||
                (kind == "boolean" && !parsed.is_bool()) ||
                (kind == "null" && !parsed.is_null())) return;
            args.set(key,std::move(parsed));
        }
        if (!eat("</atem:invoke>") || (wrapped && !eat("</atem:function_calls>"))) return;
        whitespace();
        if (!body.empty()) return;
        if (auto req = params ? params->get("required") : nullptr)
            for (const auto& item : req->arr)
                if (item.is_string() && !args.has(item.sval)) return;
        auto json = args.dump();
        if (json.size() > 256*1024) return;
        JsonVal validated;
        if (!JsonParser::parse(json, validated)) return; // includes UTF-8 validation
        ++call_count_;
        if (on_call_) on_call_({"call_" + std::to_string(call_count_),recipient,std::move(json)});
    }

    EmitFn on_delta_;
    CallFn on_call_;
    const JsonVal* tools_ = nullptr;
    bool names_only_ = false;
    State state_ = State::Header;
    std::string channel_ = "user";
    std::string buf_;
    std::string tool_buf_;
    int call_count_ = 0;
};

} // namespace perigee
