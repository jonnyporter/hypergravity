#pragma once
#include <algorithm>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <numeric>
#include <stdexcept>
#include <thread>
#include <vector>

namespace perigee {

// A linear map from the residual at a chosen layer to one score per
// class. Training keeps the transformer fixed. A single CPU pass per
// iteration applies X'X without forming either dense Gram matrix.
struct RidgeHead {
    int width = 6656;
    int classes = 0;
    std::vector<float> center, weights;

    static double length2(const float* row,int n) {
        double sum=0;
        for(int j=0;j<n;++j) sum+=double(row[j])*row[j];
        return sum;
    }

    static void normalize(float* row, int n) {
        double r=length2(row,n);
        if (!std::isfinite(r)) throw std::runtime_error("non-finite features");
        if (r==0) return;
        float factor=float(1/std::sqrt(r));
        for (int j=0;j<n;++j) row[j]*=factor;
    }

    void transform(float* row) const {
        normalize(row,width);
        for(int j=0;j<width;++j) row[j]-=center[j];
        normalize(row,width);
    }

    std::vector<float> scores(const float* row) const {
        std::vector<float> x(row,row+width),result(classes);
        transform(x.data());
        for(int i=0;i<classes;++i) {
            const float* w=weights.data()+size_t(i)*width;
            double v=std::inner_product(x.begin(),x.end(),w,0.);
            if(!std::isfinite(v)) throw std::runtime_error("invalid prediction");
            result[i]=float(v);
        }
        return result;
    }

    void standardize(std::vector<float>& input,int n) {
        center.resize(width);
        std::vector<double> sum(width);
        for(int i=0;i<n;++i) {
            float* row=&input[size_t(i)*width];
            normalize(row,width);
            for(int j=0;j<width;++j) sum[j]+=row[j];
        }
        for(int j=0;j<width;++j) center[j]=float(sum[j]/n);
        for(int i=0;i<n;++i) {
            float* row=&input[size_t(i)*width];
            for(int j=0;j<width;++j) row[j]-=center[j];
            normalize(row,width);
        }
    }

    // All channels use a common ordering and deterministic reductions.
    // Rows and the temporary gradient matrices never leave the process.
    static void multiply(const float* input,const float* directions,float* sums,
                         size_t rows,int width,int classes) {
        for(size_t i=0;i<rows;++i) {
            const float* x=input+i*width;
            for(int c=0;c<classes;++c) {
                const float* d=directions+c*width;
                float* out=sums+c*width;
                float parts[16]={};
                for(int j=0;j<width;j+=16)
                    for(int k=0;k<16;++k) parts[k]+=x[j+k]*d[j+k];
                const float p=std::accumulate(parts,parts+16,0.f);
                for(int j=0;j<width;++j) out[j]+=x[j]*p;
            }
        }
    }

    using Solver=bool(*)(RidgeHead&,const std::vector<float>&,const std::vector<float>&,int,float,int);
    bool fit(std::vector<float>& input,const std::vector<int>& y,int c,
             float penalty=.08f,int iterations=48,int threads=6,Solver solver=nullptr) {
        if (width<16 || width%16 || width>6656 || c<2 || c>128 || y.size()<size_t(c)
            || y.size()>32768 || y.size()*width!=input.size() || !(penalty>0)
            || !std::isfinite(penalty) || iterations<1 || threads<1 || threads>16)
            throw std::invalid_argument("invalid label training dimensions");
        int n=int(y.size());
        classes=c;
        std::vector<int> count(c,0);
        for(int id:y) {
            if(id<0 || id>=c) throw std::invalid_argument("invalid class");
            ++count[id];
        }
        if(std::find(count.begin(),count.end(),0)!=count.end())
            throw std::invalid_argument("missing examples");
        standardize(input,n);
        size_t size=size_t(width)*c;
        threads=std::min(threads,std::max(1,n/64));
        std::vector<float> residual(size);
        weights.assign(size,0);
        for(int i=0;i<n;++i)
            for(int j=0;j<width;++j)
                residual[y[i]*width+j]+=input[size_t(i)*width+j];
        if (solver && solver(*this,input,residual,n,penalty,iterations)) return true;
        std::vector<float> direction(size),partials(threads*size);
        std::vector<double> rr(c);
        direction=residual;
        for(int k=0;k<c;++k) rr[k]=length2(&residual[k*width],width);
        for(int iter=0;iter<iterations;++iter) {
            std::fill(partials.begin(),partials.end(),0.f);
            auto work=[&](int t) {
                int start=n*t/threads,stop=n*(t+1)/threads;
                multiply(&input[size_t(start)*width],direction.data(),partials.data()+size*t,
                         stop-start,width,c);
            };
            std::vector<std::jthread> pool;
            for(int t=1;t<threads;++t) pool.emplace_back(work,t);
            work(0);
            for(auto& worker:pool) worker.join();
            for(int t=1;t<threads;++t)
                for(size_t j=0;j<size;++j) partials[j]+=partials[size*t+j];
            for(size_t j=0;j<size;++j) partials[j]+=penalty*direction[j];
            for(int k=0;k<c;++k) {
                auto p=&direction[k*width];
                auto r=&residual[k*width];
                auto g=&partials[k*width];
                if(rr[k]<1.e-12) continue;
                double curvature=std::inner_product(p,p+width,g,0.);
                if (!(curvature>0) || !std::isfinite(curvature))
                    throw std::runtime_error("unstable training");
                float step=float(rr[k]/curvature);
                for(int j=0;j<width;++j) {
                    weights[k*width+j]+=step*p[j];
                    r[j]-=step*g[j];
                }
                double next=length2(r,width);
                float beta=float(next/rr[k]);
                for(int j=0;j<width;++j) p[j]=r[j]+beta*p[j];
                rr[k]=next;
            }
        }
        return false;
    }
};

} // namespace perigee
