// CPU-only comparison to the historical lookup implementation. Run via
// build_reference.ps1 -CompareLookup to stage the original class from Git.
#include "guesser.hpp"
#include "old_lookup.inc"
#include <iostream>
#include <random>
#include <chrono>

using namespace std;
using namespace perigee;
using Tokens=vector<int32_t>;

int main() {
    TokenLookup lookup;
    Tokens before,hint;
    std::mt19937 rnd(79912);
    int calls=0, hits=0;
    for (int i=0; i<3000; ++i) {
        if (i%41==0) {
            before.assign(64+rnd()%8192,0);
            for(auto& t:before) t=rnd()%max(1,i%32);
        }
        if (i%2==0 && before.size()>1) before.resize(rnd()%before.size());
        const int n=rnd()%250;
        int alphabet=1+rnd()%15;
        for(int j=0;j<n;j++) before.push_back(rnd()%alphabet);
        if(i%283==0) lookup.clear();
        lookup.start(before);
        old::TokenLookup reference;
        reference.add(before);reference.begin(before);
        hint.resize(rnd()%100);
        for(auto& t:hint) t=rnd()%alphabet;
        if(i%3==0){lookup.follow(hint);reference.follow(hint);}
        for(int j=0;j<50;++j) {
            int limit=1+rnd()%31;
            auto got=lookup.guess(limit), exp=reference.guess(limit);
            if(got!=exp||lookup.size()!=reference.size()){
                cerr<<"Mismatch at "<<i<<" "<<j<<"\n";
                return 1;
            }
            ++calls;if(!exp.first.empty())++hits;
            Tokens add=exp.first;
            if(add.empty() || rnd()%2==0) add.push_back(rnd()%alphabet);
            lookup.said(add);reference.said(add);
        }
    }
    cout<<calls<<" checks ("<<hits<<" hits) exact\n";
    using Clock=std::chrono::steady_clock;
    int control=0;
    for(int width:{202048,7}) {
        for(int n:{8192,131072,1047552}) {
            Tokens ids(n);
            for(auto& v:ids) v=rnd()%width;
            TokenLookup stable;
            stable.start(ids);
            auto measure=[&](const char* label,auto f) {
                vector<double> t;
                for(int k=0;k<7;++k) {
                    ids[n-16]=(ids[n-16]+1)%width;
                    auto begin=Clock::now();
                    f();
                    t.push_back(chrono::duration<double,milli>(Clock::now()-begin).count());
                }
                sort(t.begin(),t.end());
                cout<<width<<" "<<n<<" "<<label<<" "<<t[3]<<" ms ["<<t[0]<<","<<t[6]<<"]\n";
            };
            measure("original",[&]{old::TokenLookup t;t.add(ids);t.begin(ids);control+=t.guess(31).second;});
            measure("flat",[&]{TokenLookup t;t.start(ids);control+=t.guess(31).second;});
            measure("edited-prefix",[&]{stable.start(ids);control+=stable.guess(31).second;});
        }
    }
    cout<<control<<"\n";
}
