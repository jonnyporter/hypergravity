#pragma once

// CPU-only text classification. Keep the same word, bigram and subword
// features for fitting, saved models and resident inference.
#include "crc32c.hpp"
#include <algorithm>
#include <array>
#include <atomic>
#include <bit>
#include <cstring>
#include <cmath>
#include <cstdint>
#include <condition_variable>
#include <exception>
#include <functional>
#include <filesystem>
#include <fstream>
#include <mutex>
#include <numeric>
#include <random>
#include <stdexcept>
#include <string>
#include <string_view>
#include <thread>
#include <unordered_map>
#include <vector>

namespace perigee::lexical {
constexpr int max_classes=128;
constexpr int max_text=4096;
constexpr int max_rows=32768;
constexpr size_t max_terms=1u<<20;
constexpr size_t max_weights=64u<<20;
constexpr size_t max_bytes=384u<<20;

inline void require(bool ok,const char* msg) {
    if (!ok) throw std::runtime_error(msg);
}

// The stdio worker handles requests in order. Keep its threads and
// sparse scratch vectors alive between requests. Idle threads sleep.
class Workers {
    std::mutex mutex_;
    std::condition_variable start_,done_;
    unsigned epoch_=0;
    bool stopping_=false;
    size_t active_=0;
    std::function<void()> work_;
    std::vector<std::jthread> threads_;

    void worker() {
        std::unique_lock lock(mutex_);
        unsigned previous=0;
        for(;;) {
            start_.wait(lock,[&]{return stopping_ || previous!=epoch_;});
            if(stopping_) return;
            previous=epoch_;
            lock.unlock();
            work_();
            lock.lock();
            if(--active_==0) done_.notify_one();
        }
    }
    void stop() {
        {
            std::lock_guard lock(mutex_);
            stopping_=true;
        }
        start_.notify_all();
        threads_.clear();
    }
public:
    explicit Workers(int workers) {
        require(workers>=1 && workers<=64,"Invalid worker count");
        threads_.reserve(workers-1);
        try {
            for(int i=1;i<workers;++i)
                threads_.emplace_back([this] { worker(); });
        } catch(...) {
            stop();
            throw;
        }
    }
    ~Workers() { stop(); }

    // The caller is the final worker. Each invocation catches its own
    // exceptions. Let every worker finish before releasing the closure.
    template<class F>
    void run(F& work) {
        {
            std::lock_guard lock(mutex_);
            work_=std::ref(work);
            active_=threads_.size();
            ++epoch_;
        }
        start_.notify_all();
        work();
        std::unique_lock lock(mutex_);
        done_.wait(lock,[&]{return active_==0;});
        work_=nullptr;
    }
};

template<class F>
void parallel(int n,int workers,int grain,F task,Workers* resident=nullptr) {
    require(workers>=1 && workers<=64 && n>=0 && grain>0,"Invalid worker count or work size");
    if (workers==1 || n<=grain) {
        for(int i=0;i<n;++i) task(i);
        return;
    }
    std::atomic<int> next{};
    std::mutex lock;
    std::exception_ptr error;
    auto work=[&]() {
        try {
            for(;;) {
                int start=next.fetch_add(grain,std::memory_order_relaxed);
                if(start>=n) return;
                for(int i=start;i<std::min(n,start+grain);++i) task(i);
            }
        } catch(...) {
            std::lock_guard guard(lock);
            if(!error) error=std::current_exception();
            next.store(n);
        }
    };
    if(resident) resident->run(work);
    else Workers(std::min(workers,(n+grain-1)/grain)).run(work);
    if(error) std::rethrow_exception(error);
}

struct Term { int id; float value; };
using Row=std::vector<Term>;
struct Result { int label; float margin; };

inline void add_word_grams(std::string_view word,auto&& emit) {
    std::string padded;
    padded.reserve(word.size()+2);
    padded.push_back('^');
    padded.append(word);
    padded.push_back('$');
    std::string_view s=padded;
    for(size_t len=3;len<=5;++len)
        for(size_t pos=0;pos+len<=s.size();++pos)
            emit(s.substr(pos,len));
}

inline void words_in(std::string_view text,auto&& emit) {
    require(text.size()<=max_text,"Text exceeds 4096 bytes");
    // ASCII case folding. Non-ASCII UTF-8 bytes contribute subword
    // features as well. Feature keys are bytes, not necessarily UTF-8.
    char token[max_text];
    size_t n=0;
    for(unsigned char c:text) {
        if(c>='A' && c<='Z') c+=32;
        if((c>='a' && c<='z') || (c>='0' && c<='9') || c>=128)
            token[n++]=char(c);
        else if(n) {
            emit(std::string_view(token,n));
            n=0;
        }
    }
    if(n) emit(std::string_view(token,n));
}

inline void frequencies(std::vector<int>& ids,Row& row) {
    std::sort(ids.begin(),ids.end());
    row.clear();
    row.reserve(ids.size()+1);
    for(int i:ids) {
        if(!row.empty() && row.back().id==i) row.back().value+=1;
        else row.push_back({i,1});
    }
}

inline void normalize(Row& row,const std::vector<float>& idf) {
    double norm=0;
    for(auto& t:row) {
        float tf=t.value==1 ? 1.f : 1.f+std::log(t.value);
        t.value=tf*idf[t.id];
        norm+=t.value*t.value;
    }
    if(norm>0) {
        float denom=float(std::sqrt(norm));
        for(auto& t:row) t.value/=denom;
    }
    row.push_back({0,.25f});
}

struct Model {
    std::vector<std::string> labels,terms;
    std::vector<float> idf,weights;
    std::vector<uint32_t> weight_row; // optional mapping for a packed model
    struct Word { int id,begin,end; };
    // Keys reference immutable terms. Names and weights move together.
    std::unordered_map<std::string_view,Word> words;
    std::unordered_map<std::string_view,int> grams;
    std::unordered_map<uint64_t,int> pairs;
    std::vector<int> expansion;

    Model()=default;
    Model(Model&&)=default;
    Model& operator=(Model&&)=default;
    Model(const Model&)=delete;
    Model& operator=(const Model&)=delete;

    int stride() const { return (int(labels.size())+7)&~7; }
    static uint64_t pair(int a,int b) {return (uint64_t(a)<<32)|uint32_t(b);}
    void index() {
        words.clear();grams.clear();pairs.clear();expansion.clear();
        size_t nw=0,ng=0,np=0;
        for(const auto& term:terms) if(!term.empty()) {
            nw+=term[0]=='w';ng+=term[0]=='c';np+=term[0]=='b';
        }
        words.reserve(nw);grams.reserve(ng);pairs.reserve(np);
        for(size_t i=1;i<terms.size();++i) {
            std::string_view key=terms[i];
            require(key.size()>=2,"Empty text feature");
            if(key.front()=='w') {
                require(key.size()<=max_text+1 &&
                        words.emplace(key.substr(1),Word{int(i),0,0}).second,"Invalid word feature");
            } else if(key.front()=='c') {
                require(key.size()>=4 && key.size()<=6 &&
                        grams.emplace(key.substr(1),int(i)).second,"Invalid subword feature");
            } else require(key.front()=='b',"Unknown text feature");
        }
        for(auto& [name,w]:words) {
            w.begin=int(expansion.size());
            add_word_grams(name,[&](std::string_view key) {
                auto it=grams.find(key);
                if(it!=grams.end()) expansion.push_back(it->second);
            });
            w.end=int(expansion.size());
        }
        for(size_t i=1;i<terms.size();++i) if(terms[i][0]=='b') {
            std::string_view key=terms[i];
            auto pos=key.find(' ');
            require(pos!=key.npos,"Malformed bigram");
            auto a=words.find(key.substr(1,pos-1)), b=words.find(key.substr(pos+1));
            require(a!=words.end() && b!=words.end() &&
                    pairs.emplace(pair(a->second.id,b->second.id),int(i)).second,"Invalid bigram");
        }
    }
    void encode(std::string_view text,Row& row,std::vector<int>& ids) const {
        ids.clear();
        int prev=0;
        words_in(text,[&](std::string_view token) {
            auto w=words.find(token);
            if(w==words.end()) {
                add_word_grams(token,[&](std::string_view key) {
                    if(auto g=grams.find(key);g!=grams.end()) ids.push_back(g->second);
                });
                prev=0;
                return;
            }
            const auto [id,begin,end]=w->second;
            ids.push_back(id);
            if(prev) if(auto b=pairs.find(pair(prev,id));b!=pairs.end()) ids.push_back(b->second);
            ids.insert(ids.end(),expansion.begin()+begin,expansion.begin()+end);
            prev=id;
        });
        // Count only touched features. The longest possible 4096-byte row
        // has fewer than 16384 occurrences, including all word pairs.
        thread_local std::vector<uint16_t> counts;
        if(counts.size()<terms.size()) counts.resize(terms.size());
        row.clear();
        row.reserve(ids.size()+1);
        for(int id:ids) if(!counts[id]++) row.push_back({id,0});
        for(auto& t:row) {
            t.value=float(counts[t.id]);
            counts[t.id]=0;
            if(!weight_row.empty()) t.id=int(weight_row[t.id]);
        }
        normalize(row,idf);
    }

#if defined(__clang__) && defined(_M_X64)
    // Windows checks the OS register context as well as instruction support.
    // Keep separate multiply and add, matching the scalar path.
    template<int Fixed>
    __attribute__((target("avx2"),noinline))
    void accumulate(const Row& row,float* scores,int width) const {
        using V = float __attribute__((ext_vector_type(8)));
        const int n=Fixed ? Fixed : width;
        V a[Fixed?Fixed/8:max_classes/8]{};
        for(const auto& t:row) {
            const float* p=&weights[size_t(t.id)*n];
            for(int j=0;j<n;j+=8) {
                V w;
                std::memcpy(&w,p+j,sizeof(w));
                a[j/8]+=t.value*w;
            }
        }
        std::memcpy(scores,a,n*sizeof(float));
    }
#endif

    Result predict(std::string_view text,float* output=nullptr) const {
        thread_local Row row;
        thread_local std::vector<int> ids;
        encode(text,row,ids);
        alignas(64) float scores[max_classes]{};
        // Feature-major storage keeps all classes adjacent. A single
        // traversal of the sparse input updates every class.
        const int width=stride(),c=int(labels.size());
#if defined(__clang__) && defined(_M_X64) && defined(PF_AVX2_INSTRUCTIONS_AVAILABLE)
        static const bool has_avx2=IsProcessorFeaturePresent(PF_AVX2_INSTRUCTIONS_AVAILABLE);
        if(has_avx2) {
            if(width==8) accumulate<8>(row,scores,width);
            else if(width==80) accumulate<80>(row,scores,width);
            else accumulate<0>(row,scores,width);
        } else
#endif
        for(const auto [id,v]:row) {
            const float* p=weights.data()+size_t(id)*width;
            for(int j=0;j<width;++j) scores[j]+=v*p[j];
        }
        if(output) std::copy_n(scores,c,output);
        int best=0;
        float next=-1e30f;
        for(int j=1;j<c;++j) {
            if(scores[j]>scores[best]) { next=scores[best];best=j; }
            else next=std::max(next,scores[j]);
        }
        return {best,scores[best]-next};
    }

    // Cyclic dual coordinate ascent with shuffled passes. Skip stable
    // box constraints between full scans. Test convergence only after
    // revisiting all coordinates.
    static std::vector<float> fit_class(const std::vector<Row>& rows,const std::vector<int>& y,
                                        int k,int d,float limit) {
        std::vector<int> ids(y.size());
        std::iota(ids.begin(),ids.end(),0);
        std::mt19937 random(1731+k);
        std::vector<float> w(d),alpha(y.size());
        std::vector<uint8_t> stable(y.size());
        for(int iter=0;iter<100;++iter) {
            std::shuffle(ids.begin(),ids.end(),random);
            float largest=0;
            bool all=iter%6==0 || iter==99;
            for(int i:ids) {
                if(!all && stable[i]) continue;
                float sign=y[i]==k?1.f:-1.f;
                const auto& row=rows[i];
                float value=0;
                for(auto [j,x]:row) value+=w[j]*x;
                float gradient=1.f-sign*value;
                float prev=alpha[i];
                stable[i]=(prev<=0 && gradient<-.05f) || (prev>=limit && gradient>.05f);
                if((prev<=0 && gradient<=0) || (prev>=limit && gradient>=0)) continue;
                largest=std::max(largest,std::abs(gradient));
                float next=std::clamp(prev+gradient/(row.size()>1?1.0625f:.0625f),0.f,limit);
                float delta=sign*(next-prev);
                for(auto [j,x]:row) w[j]+=delta*x;
                alpha[i]=next;
            }
            if(all && largest<.001f) break;
        }
        return w;
    }

    static Model fit(const std::vector<std::string>& texts,const std::vector<int>& y,
                     const std::vector<std::string>& classes,int workers=6,
                     float word=1.f,float bigram=.65f,float subword=.33f,float limit=4.f) {
        require(word>0 && bigram>0 && subword>0 && limit>0 &&
                word<=100 && bigram<=100 && subword<=100 && limit<=100,"Invalid training weights");
        require(!texts.empty() && texts.size()<=max_rows && texts.size()==y.size(),"Invalid training size");
        const int n=int(texts.size()),c=int(classes.size());
        require(c>=2 && c<=max_classes,"Need 2 to 128 labels");
        std::vector<int> counts(c);
        for(int k:y) {
            require(k>=0 && k<c,"Invalid label index");
            ++counts[k];
        }
        for(int k=0;k<c;++k)
            require(counts[k] && !classes[k].empty() && classes[k].size()<=256 &&
                    std::find(classes.begin(),classes.begin()+k,classes[k])==classes.begin()+k,
                    "Invalid or unused label");
        Model m;
        m.labels=classes;
        m.terms.emplace_back();
        m.idf.push_back(0);
        std::vector<Row> x(n);
        std::vector<int> ids;
        auto add=[&](std::string key) {
            const size_t id=m.terms.size();
            require(id<max_terms && (id+1)*m.stride()<=max_weights,"Too many distinct text features");
            m.terms.push_back(std::move(key));
            m.idf.push_back(0);
            return int(id);
        };
        // Cache repeated subwords during fitting too. Preserve first-seen
        // term IDs (word, previous pair, fragments) and row multiplicities
        // so this produces the same classifier file as expanding every word.
        {
            std::unordered_map<std::string,Word> vocab;
            std::unordered_map<std::string,int> pieces;
            size_t total=0;
            for(int i=0;i<n;++i) {
                total+=texts[i].size();
                require(total<=8*1024*1024,"Training data exceeds 8 MiB");
                ids.clear();
                int prev=0;
                words_in(texts[i],[&](std::string_view token) {
                    auto [it,fresh]=vocab.try_emplace(std::string(token));
                    auto& w=it->second;
                    if(fresh) w.id=add("w"+it->first);
                    ids.push_back(w.id);
                    if(prev) {
                        auto [b,created]=m.pairs.try_emplace(pair(prev,w.id));
                        if(created) b->second=add("b"+m.terms[prev].substr(1)+" "+it->first);
                        ids.push_back(b->second);
                    }
                    if(fresh) {
                        w.begin=int(m.expansion.size());
                        add_word_grams(token,[&](std::string_view key) {
                            auto [g,created]=pieces.try_emplace(std::string(key));
                            if(created) g->second=add("c"+g->first);
                            m.expansion.push_back(g->second);
                        });
                        w.end=int(m.expansion.size());
                    }
                    ids.insert(ids.end(),m.expansion.begin()+w.begin,m.expansion.begin()+w.end);
                    prev=w.id;
                });
                frequencies(ids,x[i]);
                for(const auto& t:x[i]) ++m.idf[t.id];
            }
            // Keys can reference model storage once the term list is final.
            m.words.reserve(vocab.size());
            m.grams.reserve(pieces.size());
            auto key=[&](int id){return std::string_view(m.terms[id]).substr(1);};
            for(const auto& [name,w]:vocab) m.words.emplace(key(w.id),w);
            for(const auto& [name,id]:pieces) m.grams.emplace(key(id),id);
        }
        require(m.terms.size()>1 && m.terms.size()*m.stride()<=max_weights,"Invalid classifier dimensions");
        for(size_t j=1;j<m.terms.size();++j) {
            float scale=m.terms[j][0]=='c'?subword:m.terms[j][0]=='b'?bigram:word;
            m.idf[j]=scale*(std::log((n+1.f)/(m.idf[j]+1))+1);
        }
        for(auto& row:x) normalize(row,m.idf);
        const int width=m.stride();
        m.weights.assign(width*m.terms.size(),0);
        parallel(c,workers,1,[&](int k) {
            auto w=fit_class(x,y,k,int(m.terms.size()),limit);
            for(size_t j=0;j<w.size();++j) m.weights[j*width+k]=w[j];
        });
        return m;
    }


    // PGTEXT2 stores each distinct (IDF, coefficients) row once. Missing
    // coefficients mean +0.0f. All other bits, including -0.0f, are kept.
    void pack_weights(std::string& data) const {
        struct Key {
            std::string_view coeff;
            uint32_t scale;
            bool operator==(const Key&) const=default;
        };
        struct Hash {
            size_t operator()(const Key& k) const noexcept {
                return crc32c(k.scale,k.coeff.data(),k.coeff.size());
            }
        };
        size_t width=stride(),c=labels.size();
        std::unordered_map<Key,uint32_t,Hash> index;
        std::vector<uint32_t> unique,ids;
        index.reserve(terms.size());
        unique.reserve(terms.size());
        ids.reserve(terms.size());
        for(size_t i=0;i<terms.size();++i) {
            uint32_t j=weight_row.empty()?uint32_t(i):weight_row[i];
            Key k{{reinterpret_cast<const char*>(&weights[j*width]),c*4},
                  std::bit_cast<uint32_t>(idf[j])};
            auto [it,added]=index.try_emplace(k,uint32_t(unique.size()));
            if(added) unique.push_back(j);
            ids.push_back(it->second);
        }
        auto rows=uint32_t(unique.size());
        data.append(reinterpret_cast<const char*>(&rows),4);
        for(auto id:ids)
            data.append(reinterpret_cast<const char*>(&id),rows<=65536?2:4);
        for(uint32_t j:unique) {
            data.append(reinterpret_cast<const char*>(&idf[j]),4);
            const float* p=&weights[j*width];
            char mask[max_classes/8]{};
            char values[max_classes*4];
            size_t n=0;
            for(size_t i=0;i<c;++i) {
                if(std::bit_cast<uint32_t>(p[i])==0) continue;
                mask[i/8]|=char(1u<<(i%8));
                std::memcpy(values+n,p+i,4);
                n+=4;
            }
            data.append(mask,width/8);
            data.append(values,n);
        }
    }

    // Local little-endian model. Verify integrity and dimensions before
    // constructing any lookup tables. Labels must be valid UTF-8. Character
    // features, by design, may be fragments of UTF-8 sequences.
    void save(const std::filesystem::path& path) const {
        std::string data("PGTEXT2\0",8);
        size_t bytes=24+terms.size()*4+(idf.size()+weights.size())*4;
        for(const auto& s:labels) bytes+=s.size()+2;
        for(size_t i=1;i<terms.size();++i) bytes+=terms[i].size()+2;
        require(bytes<=max_bytes,"Classifier file too large");
        data.reserve(bytes);
        auto number=[&](uint32_t x) { data.append(reinterpret_cast<const char*>(&x),4); };
        auto string=[&](const std::string& s) {
            auto n=uint16_t(s.size());
            data.append(reinterpret_cast<const char*>(&n),2);
            data.append(s);
        };
        number(uint32_t(labels.size()));
        number(uint32_t(terms.size()));
        for(const auto& label:labels) string(label);
        for(size_t j=1;j<terms.size();++j) string(terms[j]);
        pack_weights(data);
        number(crc32c(0,data.data(),data.size()));
        require(data.size()<=max_bytes,"Classifier file too large");
        HANDLE h=CreateFileW(path.c_str(),GENERIC_WRITE,0,nullptr,CREATE_NEW,
                             FILE_ATTRIBUTE_NORMAL,nullptr);
        require(h!=INVALID_HANDLE_VALUE,"Cannot create classifier. Choose a new filename.");
        DWORD written=0;
        bool ok=WriteFile(h,data.data(),DWORD(data.size()),&written,nullptr)!=0 &&
                written==data.size();
        ok=CloseHandle(h)!=0 && ok;
        require(ok,"Classifier write failed");
    }

    static Model load(const std::filesystem::path& path) {
        std::ifstream in(path,std::ios::binary|std::ios::ate);
        auto size=in.tellg();
        require(size>=20 && size<=std::streamoff(max_bytes),"Missing or invalid classifier");
        std::string data(static_cast<size_t>(size),0);
        in.seekg(0);
        require(bool(in.read(data.data(),data.size())),"Truncated classifier");
        const bool packed=!std::memcmp(data.data(),"PGTEXT2\0",8);
        require(packed || !std::memcmp(data.data(),"PGTEXT1\0",8),"Unsupported classifier format");
        size_t end=data.size()-4;
        uint32_t checksum;
        std::memcpy(&checksum,data.data()+end,4);
        require(checksum==crc32c(0,data.data(),end),"Classifier checksum failed");
        size_t pos=8;
        auto number=[&](size_t bytes=4) {
            require(bytes<=end-pos,"Truncated classifier header");
            uint32_t x=0;
            std::memcpy(&x,data.data()+pos,bytes);pos+=bytes;
            return x;
        };
        auto string=[&](size_t limit) {
            size_t n=number(packed?2:4);
            require(n && n<=limit && n<=end-pos,"Invalid text field");
            auto s=data.substr(pos,n);
            pos+=n;
            return s;
        };
        size_t c=number(),d=number(),width=(c+7)&~size_t(7);
        require(c>=2 && c<=max_classes && d>1 && d<=max_terms &&
                width*d<=max_weights && (packed ? d*2+(d-1)*4+c*3 : d*(width+1)*4+(d-1)*6+c*5)<=end-pos,
                "Invalid classifier dimensions");
        Model m;
        for(size_t i=0;i<c;++i) {
            auto label=string(256);
            require(MultiByteToWideChar(CP_UTF8,MB_ERR_INVALID_CHARS,label.data(),int(label.size()),
                                        nullptr,0)>0 &&
                    std::find(m.labels.begin(),m.labels.end(),label)==m.labels.end(),
                    "Invalid or duplicate label");
            m.labels.push_back(std::move(label));
        }
        m.terms.reserve(d);
        m.terms.emplace_back();
        size_t word_bytes=0;
        for(size_t i=1;i<d;++i) {
            auto term=string(max_text+1);
            if(term.front()=='w') {
                word_bytes+=term.size()-1;
                require(word_bytes<=8*1024*1024,"Invalid vocabulary size");
            }
            m.terms.push_back(std::move(term));
        }
        require(packed ? d*2+4<=end-pos : d*(width+1)*4==end-pos,"Wrong classifier body size");
        auto floats=[&](std::vector<float>& v,size_t count,bool scale) {
            v.resize(count);
            std::memcpy(v.data(),data.data()+pos,count*4);
            pos+=count*4;
            for(size_t i=0;i<count;++i) {
                float v0=v[i];
                require(std::isfinite(v0) && std::abs(v0)<1e6f &&
                        (!scale || (i==0?v0==0:v0>0)),"Invalid classifier coefficient");
            }
        };
        if(!packed) {
            floats(m.idf,d,true);
            floats(m.weights,d*width,false);
        } else {
            const size_t rows=number();
            const size_t mask_bytes=width/8;
            const size_t bytes=rows<=65536?2:4;
            require(rows>=2 && rows<=d && bytes*d+rows*(4+mask_bytes)<=end-pos,
                    "Invalid coefficient row count");
            m.weight_row.resize(d);
            size_t distinct=0;
            for(size_t i=0;i<d;++i) {
                uint32_t id=m.weight_row[i]=number(bytes);
                // First occurrence order is canonical. Validate every
                // index before allocating the expanded coefficient table.
                require(id<rows && id<=distinct && (id || !i),"Invalid coefficient index");
                if(id==distinct) ++distinct;
            }
            require(rows==distinct,"Unreferenced coefficient row");
            m.idf.resize(rows);
            m.weights.resize(width*rows,0.f);
            for(size_t row=0;row<rows;++row) {
                float scale=m.idf[row]=std::bit_cast<float>(number());
                require(std::isfinite(scale) && scale<1e6f && (row?scale>0:scale==0),
                        "Invalid classifier scale");
                require(mask_bytes<=end-pos,"Truncated coefficient mask");
                const size_t start=pos;
                pos+=mask_bytes;
                for(size_t j=0;j<mask_bytes;++j) {
                    unsigned mask=uint8_t(data[start+j]);
                    while(mask) {
                        size_t column=j*8+std::countr_zero(mask);
                        require(column<c,"Invalid coefficient padding");
                        uint32_t raw=number();
                        float value=std::bit_cast<float>(raw);
                        require(raw && std::isfinite(value) && std::abs(value)<1e6f,
                                "Invalid classifier coefficient");
                        m.weights[row*width+column]=value;
                        mask&=mask-1;
                    }
                }
            }
        }
        require(pos==end,"Trailing classifier data");
        m.index();
        return m;
    }
};
} // namespace perigee::lexical
