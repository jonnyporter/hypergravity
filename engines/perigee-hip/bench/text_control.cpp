// Independent CPU baseline for the supervised routing experiments.
// Sparse TF-IDF and deterministic one-vs-rest linear SVMs.
// Read training labels only. The caller keeps the test labels for grading.
#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <iomanip>
#include <iostream>
#include <numeric>
#include <random>
#include <stdexcept>
#include <string>
#include <thread>
#include <unordered_map>
#include <vector>

namespace {
using Clock=std::chrono::steady_clock;
double elapsed(Clock::time_point t) {
    return std::chrono::duration<double,std::milli>(Clock::now()-t).count();
}

struct Entry { int id=0; };
struct Pair { int id; float x; };
using Row=std::vector<Pair>;

struct Tfidf {
    std::unordered_map<std::string,Entry> words;
    int features=0;

    Row encode(const std::string& text,bool collect) {
        std::vector<int> indices;
        auto term=[&](const std::string& key) {
            if(collect) {
                auto& slot=words[key];
                if(!slot.id) slot.id=++features;
                indices.push_back(slot.id);
            } else {
                auto it=words.find(key);
                if(it!=words.end()) indices.push_back(it->second.id);
            }
        };
        std::string prev,word;
        for(size_t j=0;j<=text.size();++j) {
            char c=j<text.size()?text[j]:' ';
            if(c>='A' && c<='Z') c+=32;
            if((c>='a' && c<='z') || (c>='0' && c<='9')) {
                word+=c;
            } else if(!word.empty()) {
                term("w"+word);
                if(!prev.empty()) term("b"+prev+" "+word);
                const auto pad="^"+word+"$";
                for(size_t k=3;k<=5;++k)
                    for(size_t pos=0;pos+k<=pad.size();++pos)
                        term("c"+pad.substr(pos,k));
                prev=word;
                word.clear();
            }
        }
        std::sort(indices.begin(),indices.end());
        Row row;
        for(int k:indices) {
            if(row.empty() || row.back().id!=k) row.push_back({k,1.f});
            else row.back().x+=1;
        }
        return row;
    }
    std::vector<float> idf;
    void transform(Row& row) const {
        double norm=0;
        for(auto& p:row) {
            p.x=(1.f+std::log(p.x))*idf[p.id];
            norm+=p.x*p.x;
        }
        if(norm>0)
            for(auto& p:row) p.x/=float(std::sqrt(norm));
        row.push_back({0,.25f});
    }
    std::vector<Row> fit(const std::vector<std::string>& data) {
        int n=int(data.size());
        std::vector<Row> rows;
        for(const auto& line:data) rows.push_back(encode(line,true));
        idf.resize(features+1);
        for(auto& r:rows) for(auto p:r) ++idf[p.id];
        for(auto& [name,v]:words) {
            float scale=name[0]=='c'?.33f:name[0]=='b'?.65f:1.f;
            idf[v.id]=scale*(std::log((n+1.f)/(idf[v.id]+1))+1);
        }
        for(auto& r:rows) transform(r);
        return rows;
    }
};

float dot(const Row& row,const std::vector<float>& w) {
    float s=0;
    for(auto [i,x]:row) s+=w[i]*x;
    return s;
}

// Coordinate ascent on the box-constrained dual for hinge loss.
// Each example has squared norm 1 + .25^2 after the intercept is added.
void fit_class(const std::vector<Row>& rows,const std::vector<int>& y,int k,std::vector<float>& w) {
    std::vector<int> ids(y.size());
    std::iota(ids.begin(),ids.end(),0);
    std::mt19937 engine(1731+k);
    std::vector<float> alpha(y.size());
    constexpr float limit=4.f;
    for(int iter=0;iter<100;++iter) {
        std::shuffle(ids.begin(),ids.end(),engine);
        float largest=0;
        for(int i:ids) {
            const auto& row=rows[i];
            float sign=y[i]==k?1.f:-1.f;
            float g=1.f-sign*dot(row,w);
            float a=alpha[i];
            if((a<=0 && g<=0) || (a>=limit && g>=0)) continue;
            largest=std::max(largest,std::abs(g));
            alpha[i]=std::clamp(a+g/(row.size()>1?1.0625f:.0625f),0.f,limit);
            for(auto [j,v]:row) w[j]+=sign*(alpha[i]-a)*v;
        }
        if(largest<.001f) break;
    }
}

template<class F> void parallel(int n,F task) {
    std::atomic<int> next=0;
    auto run=[&] { for(;;) {
        int i=next++;
        if(i>=n) return;
        task(i);
    }};
    std::vector<std::jthread> threads;
    for(int j=1;j<std::min(n,6);++j) threads.emplace_back(run);
    run();
}
int number(int a,int b) {
    int i;
    if(!(std::cin>>i) || i<a || i>b) throw std::invalid_argument("bad input");
    return i;
}
std::string line() {
    std::string s;
    if(!std::getline(std::cin,s) || s.size()>4096) throw std::invalid_argument("bad text");
    return s;
}
} // namespace

int main() try {
    int n=number(1,16384),m=number(1,4096),c=number(2,128),rounds=number(1,100);
    line();
    std::vector<std::string> train,test;
    std::vector<int> y;
    for(int i=0;i<n;++i) {
        y.push_back(number(0,c-1));
        train.push_back(line());
    }
    for(int i=0;i<m;++i) test.push_back(line());
    auto start=Clock::now();
    Tfidf vectorizer;
    auto rows=vectorizer.fit(train);
    int d=vectorizer.features+1;
    if(int64_t(c)*d>64*1024*1024) throw std::invalid_argument("too many features");
    std::vector<std::vector<float>> weights(c,std::vector<float>(d));
    parallel(c,[&](int k){ fit_class(rows,y,k,weights[k]); });
    std::cout<<std::setprecision(10)<<"{\"train_ms\":"<<elapsed(start)<<",\"features\":"<<d<<"}\n";
    for(int rep=0;rep<rounds;++rep) {
        start=Clock::now();
        std::vector<int> pred(m);
        parallel(m,[&](int i) {
            auto x=vectorizer.encode(test[i],false);
            vectorizer.transform(x);
            float best=-1e30f;
            for(int k=0;k<c;++k) {
                float s=dot(x,weights[k]);
                if(s>best) {best=s;pred[i]=k;}
            }
        });
        std::cout<<"{\"queue_ms\":"<<elapsed(start)<<",\"choices\":[";
        for(int i=0;i<m;++i) std::cout<<(i?",":"")<<pred[i];
        std::cout<<"]}\n";
    }
    return 0;
} catch (const std::exception& e) {
    std::cerr<<e.what()<<"\n";
    return 1;
}
