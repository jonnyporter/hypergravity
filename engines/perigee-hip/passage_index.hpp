#pragma once
#include <algorithm>
#include <array>
#include <bit>
#include <cmath>
#include <cstdint>
#include <icu.h>
#include <queue>
#include <memory>
#include <span>
#include <stdexcept>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace perigee {

// This index only ranks literal passages. Inference always receives original
// text, through the normal user-message escape and BPE path. The index is
// immutable, contains no model output and is never persisted.
class PassageIndex {
public:
    struct Span {
        int begin, end;                 // byte offsets, exclusive end
        int first_line, last_line;      // one-based, inclusive
        bool operator==(const Span&) const = default;
    };
    struct Selection {
        std::string excerpts;
        std::vector<Span> spans;
        int tokens = 0;
        int linked = 0, depth = 0;
    };

    explicit PassageIndex(std::string text) : text_(std::move(text)) {
        if (text_.size() > 128*1024*1024) throw std::invalid_argument("file exceeds 128 MiB");
        const int n=(int)text_.size();
        terms_.reserve(std::min<size_t>(n/6,2u<<20));
        // Keep just the indentation and enclosing type of each Python
        // declaration. A function forms a boundary for its local functions.
        std::vector<std::pair<int,int>> scopes;
        int line=1;
        for (int b=0; b<n; ++line) {
            int e=b;
            while (e<n && text_[e]!='\n' && text_[e]!='\r') ++e;
            for (int p=b; p<e;) {
                int stop=std::min(e,p+384);
                if (stop<e) {
                    int space=stop;
                    while (space>p+288 && text_[space-1]!=' ' && text_[space-1]!='\t') --space;
                    if (space>p+288) stop=space;
                    while (stop>p && (text_[stop]&0xc0)==0x80) --stop;
                    if (stop<=p) throw std::invalid_argument("invalid UTF-8 search text");
                }
                int start=(int)terms_.size();
                words(std::string_view(text_).substr(p,stop-p),[&](uint64_t hash) {
                    if (terms_.size()==(16u<<20))
                        throw std::invalid_argument("search exceeds 16 million word occurrences");
                    terms_.push_back(hash);
                });
                if ((int)terms_.size()>start) {
                    if (pieces_.size()==(2u<<20))
                        throw std::invalid_argument("search exceeds two million passages");
                    std::string_view label;
                    auto [prefix,name]=declaration(std::string_view(text_).substr(p,stop-p),&label);
                    if (p==b && (name || !scopes.empty())) {
                        auto code=std::string_view(text_).substr(b,stop-b);
                        auto first=code.find_first_not_of(" \t");
                        code.remove_prefix(first);
                        // Downward indentation on a statement can also end
                        // a type, e.g. a module-level conditional after it.
                        if (identifier_byte(code.front()) || code.front()=='@')
                            while (!scopes.empty() && scopes.back().first>=int(first)) scopes.pop_back();
                    }
                    if (p==b && name) {
                        auto code=std::string_view(text_).substr(b,stop-b);
                        auto first=code.find_first_not_of(" \t");
                        code.remove_prefix(first);
                        note_declaration(code);
                        const bool cls=code.starts_with("class ") || code.starts_with("class\t");
                        const bool fn=code.starts_with("def ") || code.starts_with("def\t") ||
                                      code.starts_with("async def ") || code.starts_with("async def\t");
                        int owner=-1;
                        if (cls || fn) {
                            if (fn && !scopes.empty()) owner=scopes.back().second;
                            scopes.emplace_back(int(first),cls ? int(declarations_.size()) : -1);
                        }
                        declarations_.push_back({int(label.data()-text_.data()),int(label.size()),
                                                 int(pieces_.size()),owner});
                        if (owner>=0) methods_.push_back(int(declarations_.size())-1);
                    }
                    pieces_.push_back({p,stop,line,start,(int)terms_.size(),start+prefix,start+prefix+name});
                }
                p=stop;
            }
            if (e<n && text_[e]=='\r' && e+1<n && text_[e+1]=='\n') ++e;
            b=e+1;
        }
        index_words();
        names_.reserve(declarations_.size());
        for (int i=0;i<int(declarations_.size());++i) names_.push_back(i);
        std::sort(names_.begin(),names_.end(),[this](int a,int b){
            return spelling(declarations_[a])<spelling(declarations_[b]);
        });
        std::sort(methods_.begin(),methods_.end(),[this](int a,int b){
            return qualified_name(a)<qualified_name(b);
        });
    }

    size_t bytes() const { return text_.size(); }
    std::string_view language() const {
        auto it=std::max_element(votes_.begin(),votes_.end());
        int total=0;
        for (int n:votes_) total+=n;
        // Mixed-language source and incidental snippets in prose
        // keep the general document expander.
        if (*it<4 || *it*3<total*2 || *it*128<int(pieces_.size())) return {};
        constexpr std::string_view names[]={"Python","Rust","JavaScript or TypeScript","Go"};
        return names[it-votes_.begin()];
    }
    size_t occurrences() const { return terms_.size(); }
    size_t passages() const { return pieces_.size(); }

    // A literal source locator can answer a definition lookup without
    // suggesting new words. Use exact, case-sensitive declaration names
    // and require an explicit reference or declaration intent. For long
    // quoted phrases tolerate punctuation and whitespace changes.
    bool has_locator(std::string_view question) const {
        if (language().empty() || question.empty() || question.size()>16384) return false;
        if (quotations(question)) return true;
        return definition(question,qualified(question),false).pos>=0;
    }

    // Validate the literal query before allocating a model workspace.
    // A full search vocabulary leaves no room for generated terms.
    static bool can_expand(std::string_view question) {
        return user_query(question).size<64;
    }

    template<class Count>
    Selection select(std::string_view question, int limit, Count count, std::string_view suggestions={},
                     int hops=0) const {
        if (hops<0 || hops>6) throw std::invalid_argument("invalid search hop limit");
        if (limit<64 || limit>16384) throw std::invalid_argument("search budget must be 64 to 16384 tokens");
        auto q=user_query(question);
        // Suggestions can only affect ranking. Distinct user terms
        // always have priority in the fixed-size search vocabulary.
        q.prev=0;
        const int cap=std::min(64,q.size+24);
        words(suggestions,[&](uint64_t hash) { if (q.size<cap) q.add(hash); });
        if (pieces_.empty()) return {};
        const auto targets=qualified(question);
        if (!hops && suggestions.empty() && !names_.empty()) {
            std::vector<Hit> matches;
            Selection out;
            if (targets.empty() && quotations(question,&matches)) {
                const auto prefix=question.substr(0,question.find_first_of("\"`"));
                bool symbols=false;
                for (size_t i=0;i<prefix.size();) {
                    if (!identifier_byte(prefix[i])) { ++i; continue; }
                    const size_t from=i++;
                    while (i<prefix.size() && identifier_byte(prefix[i])) ++i;
                    const auto word=prefix.substr(from,i-from);
                    if (word=="function" || word=="method" || word=="class" || word=="symbol" ||
                        word=="declaration" || word=="definition" || word=="type") { symbols=true; break; }
                }
                if (append_group(out,matches,limit,count,symbols)) return out;
            } else {
                auto hit=definition(question,targets,true);
                if (hit.pos>=0 && append(out,hit,limit,count)) return out;
            }
        }

        // One bit per row records whether its masks are initialized.
        // Enumerating those bits also preserves document-order tie breaks.
        auto walk=[](uint64_t mask, auto fn) {
            while (mask) {
                fn(std::countr_zero(mask));
                mask &= mask-1;
            }
        };
        std::array<int,64> df{}, pair_df{};
        struct Masks { uint64_t terms,pairs; };
        std::unique_ptr<Masks[]> rows(new Masks[pieces_.size()]);
        std::vector<uint64_t> found((pieces_.size()+63)/64);
        for(int i=0;i<q.size;++i) {
            uint64_t bit=uint64_t(1)<<i;
            locations(q.hash[i],[&](int j,int k) {
                uint64_t flag=uint64_t(1)<<(j&63);
                auto& active=found[j>>6];
                auto& row=rows[j];
                if(!(active&flag)) {
                    active|=flag;
                    row={};
                }
                if(!(row.terms&bit)) {
                    row.terms|=bit;
                    ++df[i];
                }
                if(q.preceding[i] && !(row.pairs&bit) && k>pieces_[j].lo) {
                    int t=q.slots[q.slot(terms_[k-1])]-1;
                    if(t>=0 && (q.preceding[i]&(uint64_t(1)<<t))) {
                        row.pairs|=bit;
                        ++pair_df[i];
                    }
                }
                return true;
            });
        }
        const double n=double(pieces_.size());
        const double average=terms_.size()/n;
        std::array<double,64> idf{}, pair_idf{};
        uint64_t common=0;
        for (int i=0; i<q.size; ++i)
            if (common_word(q.hash[i])) common|=uint64_t(1)<<i;
        for (int i=0; i<q.size; ++i) {
            const bool weak=(common>>i)&1;
            idf[i]=(weak ? .09 : 1.)*std::log((n+1)/(df[i]+.5));
            pair_idf[i]=(weak || !(q.preceding[i]&~common) ? .08 : 1.)*std::log((n+1)/(pair_df[i]+.5));
        }
        // Binary BM25 term frequency, with ordered pairs as extra terms.
        // Repeating a keyword inside one line cannot inflate its frequency.
        auto target=targets.begin();
        std::priority_queue<Hit> top;
        std::array<Hit,64> best{};
        for (int block=0;block<int(found.size());++block) walk(found[block],[&](int offset) {
            const int j=block*64+offset;
            const Piece& p=pieces_[j];
            Match masks{rows[j].terms,rows[j].pairs,0};
            if(p.label_lo<p.label_hi) masks.label=match(q,p).label;
            double raw=0;
            walk(masks.terms,[&](int i){ raw+=idf[i]; });
            walk(masks.pairs,[&](int i){ raw+=1.35*pair_idf[i]; });
            walk(masks.label,[&](int i){ raw+=3.0*idf[i]; });
            Hit hit{j,raw/(.8+.2*(p.hi-p.lo)/average),masks};
            while (target!=targets.end() && target->first<j) ++target;
            if (target!=targets.end() && target->first==j) {
                hit.owner=target->second;
                hit.score+=8*std::log(n+2);
            }
            walk(masks.terms,[&](int i){ if (hit.score>best[i].score) best[i]=hit; });
            if (top.size()<128) top.push(hit);
            else if (hit<top.top()) { top.pop(); top.push(hit); }
        });
        if (top.empty()) return {};
        std::vector<Hit> candidates;
        while (!top.empty()) { candidates.push_back(top.top()); top.pop(); }
        for (auto h:best) if (h.score>0) candidates.push_back(h);
        std::sort(candidates.begin(),candidates.end());
        candidates.erase(std::unique(candidates.begin(),candidates.end(),
            [](const Hit& a,const Hit& b){ return a.pos==b.pos; }),candidates.end());

        if(hops) {
            follow_references(candidates,q,df,common,hops);
            // When a chain is explicit, spend the remaining context on
            // strong evidence only. Generic words can otherwise flood a
            // short chain with the first record of every unrelated group.
            if(candidates.front().route) {
                const double minimum=candidates.front().score*.5;
                std::erase_if(candidates,[minimum](const Hit& h){return !h.route && h.score<minimum;});
            }
        }
        // Preserve the highest ranked hit, then favor new evidence for
        // multi-part questions. Neighboring lines often carry the answer.
        const double threshold=candidates.front().score*.18;
        uint64_t covered=0, covered_pairs=0;
        Selection out;
        for (int round=0; round<24 && !candidates.empty(); ++round) {
            int winner=-1;
            double high=0;
            for (int i=0; i<(int)candidates.size(); ++i) {
                const auto& h=candidates[i];
                if (h.score<threshold) continue;
                double score=h.score;
                if (round) {
                    walk(h.masks.terms&~covered,[&](int t){ score+=idf[t]; });
                    walk(h.masks.pairs&~covered_pairs,[&](int t){ score+=pair_idf[t]; });
                }
                if(h.route) score+=threshold*(h.route==1 ? 16 : 6);
                if (score>high) { high=score; winner=i; }
            }
            if (winner<0) break;
            const auto hit=candidates[winner];
            candidates.erase(candidates.begin()+winner);
            const auto& p=pieces_[hit.pos];
            if (std::any_of(out.spans.begin(),out.spans.end(),[&](auto& s){
                    return s.begin<=p.begin && s.end>=p.end;
                })) continue;

            if (append(out,hit,limit,count)) {
                covered |= hit.masks.terms;
                covered_pairs |= hit.masks.pairs;
            }
            if (out.tokens+12>=limit) break;
        }
        return out;
    }

private:
    std::array<int,4> votes_{};
    void note_declaration(std::string_view code) {
        auto begins=[&](std::string_view prefix) {
            return code.size()>prefix.size() && code.starts_with(prefix) &&
                   (code[prefix.size()]==' ' || code[prefix.size()]=='\t');
        };
        if (begins("def") || begins("async def")) ++votes_[0];
        else if (begins("fn") || begins("pub fn") || begins("async fn") || begins("pub async fn")) ++votes_[1];
        else if (begins("function") || begins("export function") || begins("async function") ||
                 begins("export async function")) ++votes_[2];
        else if (begins("func")) ++votes_[3];
    }

    struct Piece { int begin,end,line,lo,hi,label_lo,label_hi; };
    struct Match { uint64_t terms=0, pairs=0, label=0; };
    std::string text_;
    std::vector<uint64_t> terms_;
    std::vector<Piece> pieces_;
    struct Declaration { int start, length, pos, owner; };
    std::vector<Declaration> declarations_;
    std::vector<int> methods_,names_;

    struct Hit {
        int pos=-1;
        double score=0;
        Match masks;
        int route=0;
        int owner=-1, last=-1, quote=-1;
        bool operator<(const Hit& b) const {
            return score>b.score || (score==b.score && pos<b.pos);
        }
    };
    template<class Count>
    bool append(Selection& out, const Hit& hit, int limit, Count& count) const {
        return append_group(out,{&hit,1},limit,count);
    }

    // Spend the budget on all requested spans together. Reduce surrounding
    // lines first, then omit enclosing type names if necessary.
    template<class Count>
    bool append_group(Selection& out,std::span<const Hit> group,int limit,Count& count,bool symbols=false) const {
        if (group.empty()) return false;
        const int route=group.front().route;
        const bool owners=std::any_of(group.begin(),group.end(),[](const Hit& h){return h.owner>=0;});
        const bool quoted=group.front().quote>=0;
        for (int margin : {320,96,0,-1,-2,-3}) {
            if (margin==-1 && !owners) continue;
            if (margin==-2 && !quoted) break;
            if (margin==-3 && !symbols) break;
            if (route && margin) continue;
            auto spans=out.spans;
            bool minimal=true;
            for (const auto& hit:group) {
                const auto& p=pieces_[hit.pos];
                int a=hit.pos,b=std::max(hit.pos,hit.last);
                // With a tight budget, skip intervening argument lists.
                // A request for symbol names can still be served by
                // returning all matching declaration lines alone.
                if (margin==-2 && hit.quote>a+1) {
                    spans.push_back({p.begin,p.end,p.line,p.line});
                    a=hit.quote;
                } else if (margin==-3) {
                    b=a;
                }
                if (margin>0 && a && p.begin-pieces_[a-1].begin<=margin) {
                    // Keep one line of leading context. If the definition
                    // is nearby, also include its signature above the docs.
                    --a;
                    for (int j=hit.pos; j>=0 && hit.pos-j<=4 && p.begin-pieces_[j].begin<=margin; --j)
                        if (pieces_[j].label_lo<pieces_[j].label_hi) { a=std::min(a,j); break; }
                }
                if (margin>0 && b+1<(int)pieces_.size() && pieces_[b+1].end-p.end<=margin) ++b;
                Span span{pieces_[a].begin,pieces_[b].end,pieces_[a].line,pieces_[b].line};
                if (a!=hit.pos || b!=std::max(hit.pos,hit.last)) minimal=false;
                spans.push_back(span);
                if (hit.owner>=0 && margin>=0) {
                    const auto& c=pieces_[hit.owner];
                    spans.push_back({c.begin,c.end,c.line,c.line});
                }
            }
            std::sort(spans.begin(),spans.end(),[](auto& x,auto& y){ return x.begin<y.begin; });
            unsigned kept=0;
            for (auto s:spans) {
                if (kept && s.begin<=spans[kept-1].end) {
                    spans[kept-1].end=std::max(spans[kept-1].end,s.end);
                    spans[kept-1].last_line=std::max(spans[kept-1].last_line,s.last_line);
                } else spans[kept++]=s;
            }
            spans.resize(kept);
            std::string excerpt;
            for (const auto& s:spans) {
                if (!excerpt.empty()) excerpt+="\n\n";
                excerpt+="[Source lines "+std::to_string(s.first_line)+"-"+std::to_string(s.last_line)+"]\n";
                excerpt.append(text_,s.begin,s.end-s.begin);
            }
            const int used=count(excerpt);
            if (used>limit) {
                if (minimal && !owners && !quoted) break;
                continue;
            }
            out={std::move(excerpt),std::move(spans),used,
                 out.linked+int(route>1),std::max(out.depth,route-1)};
            return true;
        }
        return false;
    }

    // Walk the least frequent word's postings. Several declarations can
    // share the same normalized docstring, e.g. overloads. Only skip
    // ordinary ranking when every matching signature fits in the reply.
    // A locator check needs only the first occurrence.
    bool quotations(std::string_view question,std::vector<Hit>* hits=nullptr) const {
        const auto open=question.find_first_of("\"`");
        if (open==question.npos || language().empty()) return false;
        // Code examples can contain a quoted parameter or string literal.
        // Match the entire outer phrase. Intervening words still have to
        // occur consecutively, and a trailing second request disqualifies it.
        const auto close=question.rfind(question[open]);
        if (close==open || close-open>512) return false;
        if (hits && (open>160 || question.size()-close>80 ||
                     question.find_first_of("\"`",close+1)!=question.npos)) return false;
        std::vector<uint64_t> phrase;
        words(question.substr(open+1,close-open-1),[&](uint64_t h){phrase.push_back(h);});
        if (phrase.size()<5 || phrase.size()>64) return false;
        auto frequency=[&](uint64_t hash){
            auto slot=bucket(hash);
            return starts_[slot+1]-starts_[slot];
        };
        int anchor=0;
        for (int i=1;i<int(phrase.size());++i)
            if (frequency(phrase[i])<frequency(phrase[anchor])) anchor=i;
        bool found=false,usable=true;
        locations(phrase[anchor],[&](int pos,int key) {
            const int first=key-anchor,last=first+int(phrase.size());
            if (first<0 || last>int(terms_.size()) ||
                !std::equal(phrase.begin(),phrase.end(),terms_.begin()+first)) return true;
            found=true;
            if (!hits) return false;
            if (hits->size()>=8) { usable=false; return false; }
            int begin=pos,end=pos;
            while (pieces_[begin].lo>first) --begin;
            while (pieces_[end].hi<last) ++end;
            const auto& p=pieces_[begin];
            auto decl=std::upper_bound(declarations_.begin(),declarations_.end(),begin,
                [](int i,const Declaration& d){return i<d.pos;});
            if (decl==declarations_.begin()) { usable=false; return false; }
            --decl;
            if (begin-decl->pos>8 || p.begin-pieces_[decl->pos].begin>1024 ||
                pieces_[end].end-p.begin>2048) { usable=false; return false; }
            Hit match;
            match.pos=decl->pos;
            match.quote=begin;
            match.last=end;
            if (decl->owner>=0) match.owner=declarations_[decl->owner].pos;
            hits->push_back(match);
            return true;
        });
        if (hits && usable && hits->size()>1) {
            // Operators carry meaning even when every word is identical
            // ("x > y" vs "x >= y"). Prefer literal matches when possible.
            // Ignore indentation and allow Python's two quote styles.
            auto compact=[](std::string_view s) {
                std::string result;
                bool gap=false;
                for (char c:s) {
                    if (c==' ' || (c>='\t' && c<='\r')) { gap=true; continue; }
                    if (gap && !result.empty()) result.push_back(' ');
                    gap=false;
                    result.push_back(c=='\'' ? '"' : c);
                }
                return result;
            };
            const auto literal=compact(question.substr(open+1,close-open-1));
            std::vector<Hit> exact;
            for (const auto& m:*hits) {
                const int a=pieces_[m.pos].begin,b=pieces_[m.last].end;
                if (compact(std::string_view(text_).substr(a,b-a)).find(literal)!=std::string::npos)
                    exact.push_back(m);
            }
            if (!exact.empty()) hits->swap(exact);
        }
        return found && usable;
    }

    // A single exact declaration with explicit definition intent needs
    // no document-wide ranking. Keep other questions on the normal path,
    // including multiple symbols, ambiguous names and extra search terms.
    Hit definition(std::string_view question,const std::vector<std::pair<int,int>>& targets,
                   bool simple) const {
        if (targets.size()>1) return {};
        bool intent=false;
        int chosen=-1, owner=-1;
        for (size_t i=0;i<question.size();) {
            if (!identifier_byte(question[i])) { ++i; continue; }
            size_t from=i++;
            while (i<question.size() && identifier_byte(question[i])) ++i;
            auto name=question.substr(from,i-from);
            if (i<question.size() && question[i]=='.' && i+1<question.size() && identifier_byte(question[i+1]))
                continue; // Qualifier. The last component is checked below.
            if (!targets.empty() && from && question[from-1]=='.') {
                if (chosen>=0) return {};
                chosen=targets.front().first;
                owner=targets.front().second;
                continue;
            }
            if (name=="defined" || name=="declared" || name=="definition" || name=="declaration" ||
                name=="implementation" || name=="define") { intent=true; continue; }
            if (name=="function" || name=="method" || name=="class" || name=="type" ||
                name=="struct" || name=="symbol" || name=="member" || name=="Find") continue;
            if (name.size()>=4) {
                auto it=std::lower_bound(names_.begin(),names_.end(),name,
                    [this](int j,std::string_view key){return spelling(declarations_[j])<key;});
                if (it!=names_.end() && spelling(declarations_[*it])==name) {
                    if (chosen>=0 || (it+1!=names_.end() && spelling(declarations_[*(it+1)])==name)) return {};
                    const auto& d=declarations_[*it];
                    if (d.owner>=0) {
                        if (from && question[from-1]=='.') return {};
                        owner=declarations_[d.owner].pos;
                    }
                    chosen=d.pos;
                    continue;
                }
            }
            if (simple) {
                bool extra=false;
                words(name,[&](uint64_t h){if (!common_word(h)) extra=true;});
                if (extra) return {};
            }
        }
        if (!intent || chosen<0) return {};
        Hit hit{};
        hit.pos=chosen;
        hit.owner=owner;
        return hit;
    }

    static bool identifier_byte(unsigned char c) {
        return c>=128 || c=='_' || c=='$' || (c>='a' && c<='z') ||
               (c>='A' && c<='Z') || (c>='0' && c<='9');
    }
    std::string_view spelling(const Declaration& d) const {
        return std::string_view(text_).substr(d.start,d.length);
    }
    using QualifiedName=std::pair<std::string_view,std::string_view>;
    QualifiedName qualified_name(int index) const {
        const auto& method=declarations_[index];
        return {spelling(declarations_[method.owner]),spelling(method)};
    }
    // Resolve explicit, case-sensitive Type.method references only in
    // user input. A generated suggestion cannot force a source passage.
    std::vector<std::pair<int,int>> qualified(std::string_view question) const {
        std::vector<std::pair<int,int>> out;
        if (methods_.empty()) return out;
        std::vector<QualifiedName> names;
        for (size_t i=0;i<question.size() && names.size()<32;) {
            auto dot=question.find('.',i);
            if (dot==question.npos) break;
            i=dot+1;
            size_t left=dot,right=i;
            while (left && identifier_byte(question[left-1])) --left;
            while (right<question.size() && identifier_byte(question[right])) ++right;
            if (left<dot && right>i)
                names.emplace_back(question.substr(left,dot-left),question.substr(i,right-i));
        }
        std::sort(names.begin(),names.end());
        names.erase(std::unique(names.begin(),names.end()),names.end());
        for (auto key:names) {
            auto it=std::lower_bound(methods_.begin(),methods_.end(),key,
                [this](int i,QualifiedName k){return qualified_name(i)<k;});
            for (;it!=methods_.end() && qualified_name(*it)==key;++it) {
                const auto& d=declarations_[*it];
                out.emplace_back(d.pos,declarations_[d.owner].pos);
                if (out.size()==128) break;
            }
            if (out.size()==128) break;
        }
        std::sort(out.begin(),out.end());
        return out;
    }

    static bool common_word(uint64_t hash) {
        // Let a rare function word in a log contribute less than a
        // product name, identifier or part number. Keep it in adjacent
        // phrases and in the query when it is the only match.
        static constexpr std::string_view list[]={
            "a","an","the","if","be","is","am","are","was","were","at","by","of","in","for",
            "on","to","from","as","and","or","it","its","with","this","that","can","could",
            "how","does","do","will","did","would","which","where","what","when","why","who",
            "there","you","your","me","i","please","show","give","my","about","just","only"
        };
        for (auto word:list) {
            uint64_t key=14695981039346656037ull;
            for (uint8_t c:word) key=(key^c)*1099511628211ull;
            if (key==hash) return true;
        }
        return false;
    }

    // Give a symbol's declaration more weight than unrelated mentions
    // of the same words. Keep the name split at punctuation in the
    // ordinary index so natural-language queries can also match it.
    static std::pair<int,int> declaration(std::string_view s,std::string_view* label=nullptr) {
        auto next=[&]() {
            const auto pos=s.find_first_not_of(" \t");
            if (pos==s.npos) return std::string_view{};
            s.remove_prefix(pos);
            size_t n=0;
            for (unsigned char c:s) {
                if (c<128 && c!='_' && c!='$' && !(c>='a' && c<='z') &&
                        !(c>='A' && c<='Z') && !(c>='0' && c<='9')) break;
                ++n;
            }
            auto token=s.substr(0,n);
            s.remove_prefix(n);
            return token;
        };
        auto word=next();
        int pos=1;
        while (word=="pub" || word=="export" || word=="public" || word=="private" ||
               word=="async" || word=="static" || word=="abstract" || word=="default") {
            word=next();
            ++pos;
        }
        if (word!="class" && word!="def" && word!="fn" && word!="func" && word!="function" &&
            word!="struct" && word!="interface" && word!="type" && word!="enum" &&
            word!="const" && word!="let" && word!="trait" && word!="var") return {0,0};
        int count=0;
        auto spelling=next();
        if(label) *label=spelling;
        words(spelling,[&](uint64_t){ ++count; });
        return {pos,count};
    }

    // A posting is one 21-bit passage number and a 9-bit word
    // offset. A passage is at most 384 bytes, hence also at most 384
    // words. Buckets are stored in document order. Always compare the
    // original 64-bit word fingerprint after looking up the bucket.
    std::vector<uint32_t> starts_,occurrences_;
    uint32_t bucket(uint64_t h) const {
        h^=h>>32;
        h*=0x9e3779b97f4a7c15ull;
        return uint32_t(h^(h>>32)) & uint32_t(starts_.size()-2);
    }
    void index_words() {
        const auto bins=std::bit_ceil(std::clamp<size_t>(terms_.size()/4,64,1u<<20));
        starts_.resize(bins+1);
        for(auto h:terms_) ++starts_[bucket(h)];
        uint32_t count=0;
        for(auto& n:starts_) {
            count+=n;
            n=count;
        }
        occurrences_.resize(count);
        for(int j=int(pieces_.size())-1;j>=0;--j) {
            const auto& p=pieces_[j];
            for(int i=p.hi-1;i>=p.lo;--i)
                occurrences_[--starts_[bucket(terms_[i])]]=(uint32_t(j)<<9)|uint32_t(i-p.lo);
        }
    }
    template<class F>
    void locations(uint64_t h,F visit) const {
        auto slot=bucket(h);
        for(uint32_t i=starts_[slot];i<starts_[slot+1];++i) {
            const auto entry=occurrences_[i];
            const int row=entry>>9;
            const int pos=pieces_[row].lo+int(entry&511);
            if(terms_[pos]==h && !visit(row,pos)) break;
        }
    }

    struct Query {
        std::array<int8_t,4096> slots{}; // 1-based, zero is an empty slot
        std::array<uint64_t,64> hash{}, preceding{};
        uint64_t prev=0;
        int size=0;
        int slot(uint64_t key) const {
            int i=int(key ^ (key>>32)) & 4095;
            while (slots[i] && hash[slots[i]-1]!=key) i=(i+1)&4095;
            return i;
        }
        void add(uint64_t key) {
            const int i=slot(key);
            if (!slots[i]) {
                if (size==64) throw std::invalid_argument("more than 64 distinct search terms");
                hash[size]=key;
                slots[i]=(int8_t)++size;
            }
            const int id=slots[i]-1;
            preceding[id]|=prev;
            prev=uint64_t(1)<<id;
        }
    };

    // Follow distinctive identifiers in the strongest matches. Only
    // hashes with 2..8 supporting passages can form an edge. Each step
    // examines at most 64 new terms and advances at most eight passages.
    // Stop after the ninth distinct passage, ignoring overly common links.
    template<class Hit>
    void follow_references(std::vector<Hit>& candidates,const Query& q,const std::array<int,64>& df,
                           uint64_t common,int hops) const {
        const double peak=candidates.front().score;
        uint64_t anchors=0;
        for(int i=0;i<q.size;++i) if(df[i]>0 && df[i]<=8) anchors|=uint64_t(1)<<i;
        anchors&=~common;
        if(!anchors) return;
        std::vector<int> frontier,seen;
        for(auto& hit:candidates) {
            if(frontier.size()==8 || hit.score<.3*peak) break;
            if(!(hit.masks.terms&anchors)) continue;
            frontier.push_back(hit.pos);
            hit.route=1;
        }
        seen=frontier;
        for(int hop=1;hop<=hops && !frontier.empty();++hop) {
            Query links;
            // Round robin prevents a long line from using every slot.
            for(int k=0;links.size<64;++k) {
                bool more=false;
                for(int id:frontier) {
                    const auto& p=pieces_[id];
                    if(p.lo+k>=p.hi) continue;
                    more=true;
                    const auto word=terms_[p.lo+k];
                    if(!q.slots[q.slot(word)] && !common_word(word)) links.add(word);
                    if(links.size==64) break;
                }
                if(!more) break;
            }
            if(!links.size) break;
            struct Locations {
                int n=0;
                int last=-1;
                std::array<int,8> pos{};
            };
            std::array<Locations,64> refs{};
            for(int i=0;i<links.size;++i) {
                auto& r=refs[i];
                locations(links.hash[i],[&](int j,int) {
                    if (r.last==j) return true;
                    r.last=j;
                    if(r.n<8) r.pos[r.n]=j;
                    return ++r.n<=8;
                });
            }
            std::vector<std::pair<int,double>> neighbors;
            for(const auto& r:refs) if(r.n>=2 && r.n<=8) {
                for(int j=0;j<r.n;++j) {
                    const int id=r.pos[j];
                    if(std::find(seen.begin(),seen.end(),id)!=seen.end()) continue;
                    auto it=std::find_if(neighbors.begin(),neighbors.end(),
                                         [id](auto x){return x.first==id;});
                    const double score=1./(r.n-1);
                    if(it!=neighbors.end()) it->second+=score;
                    else neighbors.emplace_back(id,score);
                }
            }
            std::sort(neighbors.begin(),neighbors.end(),[](auto a,auto b){
                return a.second>b.second || (a.second==b.second && a.first<b.first);
            });
            frontier.clear();
            for(auto [id,score]:neighbors) {
                const double weight=peak*std::min(1.,score)*std::pow(.88,hop);
                if(weight<peak*.18 || frontier.size()==8) break;
                seen.push_back(id);
                frontier.push_back(id);
                auto found=std::find_if(candidates.begin(),candidates.end(),[id](auto h){return h.pos==id;});
                if(found==candidates.end()) candidates.push_back({id,weight,match(q,pieces_[id]),hop+1});
                else {
                    found->route=hop+1;
                    found->score=std::max(found->score,weight);
                }
            }
        }
    }

    static Query user_query(std::string_view question) {
        if (question.size()>16384) throw std::invalid_argument("search question exceeds 16 KiB");
        Query q;
        words(question,[&](uint64_t hash) { q.add(hash); });
        if (!q.size) throw std::invalid_argument("search needs a word or number");
        return q;
    }

    Match match(const Query& q,const Piece& p) const {
        Match m;
        uint64_t last=0;
        bool exact=true;
        for (int i=p.lo; i<p.hi; ++i) {
            int t=q.slots[q.slot(terms_[i])]-1;
            const bool name=i>=p.label_lo && i<p.label_hi;
            if (t<0) { if (name) exact=false; last=0; continue; }
            uint64_t bit=uint64_t(1)<<t;
            if (name) {
                m.label|=bit;
                if (i>p.label_lo && !(last&q.preceding[t])) exact=false;
            }
            m.terms |= bit;
            if (last&q.preceding[t]) m.pairs |= bit;
            last=bit;
        }
        if (!exact) m.label=0;
        return m;
    }

    template<class Emit>
    static void words(std::string_view s,Emit emit) {
        // Treat punctuation as a boundary in identifiers. Keep runs of
        // digits distinct. Ideographs and kana also match within a phrase.
        constexpr uint64_t basis=14695981039346656037ull;
        uint64_t hash=basis;
        int prev=0;
        auto finish=[&]() { if (prev) emit(hash); prev=0; hash=basis; };
        for (int i=0; i<(int)s.size();) {
            UChar32 c=(uint8_t)s[i++];
            int kind;
            if (c<128) {
                if (c>='A' && c<='Z') c+='a'-'A';
                kind=(c>='a' && c<='z') ? 1 : (c>='0' && c<='9') ? 2 : 0;
            } else {
                --i;
                U8_NEXT(s.data(),i,(int)s.size(),c);
                if (c<0) throw std::invalid_argument("invalid UTF-8 search text");
                c=u_foldCase(c,U_FOLD_CASE_DEFAULT);
                if ((c>=0x3400 && c<=0x9fff) || (c>=0x3040 && c<=0x30ff) ||
                    (c>=0x20000 && c<=0x323af)) kind=3;
                else kind=u_isalpha(c)?1:u_isdigit(c)?2:u_charType(c)==U_NON_SPACING_MARK?prev:0;
            }
            if (prev && (kind!=prev || kind==3)) finish();
            if (!kind) continue;
            hash=(hash^uint64_t(c))*1099511628211ull;
            prev=kind;
        }
        finish();
    }
};

} // namespace perigee
