#pragma once
#include "ridge.hpp"
#include <hip/hip_runtime.h>
#include <string>

namespace perigee::ridge_gpu {

// Fit a frozen feature matrix without ever materializing X'X. The
// transpose is computed just once and both views are reused for all
// conjugate-gradient iterations. All parameter updates stay on device.
inline void checked(hipError_t status) {
    if(status!=hipSuccess)
        throw std::runtime_error(std::string("Classifier training: ")+hipGetErrorString(status));
}

__global__ void transpose(const float* x,float* y,int n,int width) {
    __shared__ float tile[32][33];
    int j=threadIdx.x%32,i=threadIdx.x/32;
    int r=blockIdx.y*32,c=blockIdx.x*32;
    #pragma unroll
    for(int t=0;t<32;t+=8) tile[i+t][j]=x[(r+i+t)*width+c+j];
    __syncthreads();
    #pragma unroll
    for(int t=0;t<32;t+=8) y[(c+i+t)*n+r+j]=tile[j][i+t];
}

// C (labels x N) = A (labels x K) * B (K x N). Widths are padded
// to 128. Even the largest input allocation fits 32-bit offsets.
template<int C,int STRIDE=128>
__global__ __launch_bounds__(256) void product(
        const float* __restrict__ a,const float* __restrict__ b,
        float* __restrict__ z,int k,int n,int labels) {
    const int i=threadIdx.x,row=i>>5,lane=i&31;
    const int col=blockIdx.x*STRIDE,cls=blockIdx.y*C;
    constexpr int cy=C/8,cx=STRIDE/32;
    __shared__ float left[C][17];
    __shared__ float right[16][STRIDE];
    float values[cy][cx]{};
    for(int base=0;base<k;base+=16) {
        #pragma unroll
        for(int t=i;t<C*16;t+=256) {
            int y=t>>4,h=t&15;
            left[y][h]=cls+y<labels ? a[(cls+y)*k+base+h]:0;
        }
        #pragma unroll
        for(int t=i;t<16*STRIDE;t+=256) {
            int y=t/STRIDE,h=t%STRIDE;
            right[y][h]=b[(base+y)*n+col+h];
        }
        __syncthreads();
        #pragma unroll
        for(int l=0;l<16;++l) {
            #pragma unroll
            for(int y=0;y<cy;++y) {
                float x=left[row+8*y][l];
                #pragma unroll
                for(int j=0;j<cx;++j)
                    values[y][j]=fmaf(x,right[l][lane+j*32],values[y][j]);
            }
        }
        __syncthreads();
    }
    #pragma unroll
    for(int y=0;y<cy;++y) {
        int label=cls+row+y*8;
        if(label<labels) {
            #pragma unroll
            for(int j=0;j<cx;++j) z[label*n+col+lane+j*32]=values[y][j];
        }
    }
}

__device__ inline double sum(double x,double* tmp) {
    const int i=threadIdx.x;
    for(int d=16;d;d>>=1) x+=__shfl_xor(x,d);
    if((i&31)==0) tmp[i/32]=x;
    __syncthreads();
    x=(i&31)<8 ? tmp[i&31] : 0.;
    for(int d=4;d;d>>=1) x+=__shfl_xor(x,d);
    return __shfl(x,0);
}

// One block per label. Padded input rows are identically zero.
__global__ void step(float* p,float* r,float* w,float* g,int width,float lambda) {
    const int start=blockIdx.x*width+threadIdx.x;
    const int end=(blockIdx.x+1)*width;
    __shared__ double partial[3][8];
    double rr=0,pg=0;
    for(int j=start;j<end;j+=256) {
        g[j]+=lambda*p[j];
        pg+=double(p[j])*g[j];
        rr+=double(r[j])*r[j];
    }
    rr=sum(rr,partial[0]);
    pg=sum(pg,partial[1]);
    if(rr<1.e-12) return;
    float rate=pg>0 ? float(rr/pg) : NAN;
    double updated=0;
    for(int j=start;j<end;j+=256) {
        w[j]+=rate*p[j];
        float residual=r[j]-rate*g[j];
        updated+=double(residual)*residual;
        r[j]=residual;
    }
    float beta=float(sum(updated,partial[2])/rr);
    for(int j=start;j<end;j+=256) p[j]=r[j]+beta*p[j];
}

struct Storage {
    float* data=nullptr;
    Storage()=default;
    Storage(const Storage&)=delete;
    ~Storage() { if(data) (void)hipFree(data); }
};

inline size_t elements(int examples,int width,int classes) {
    size_t n=(examples+127)/128*128;
    return 2*n*width+(4*width+n)*classes;
}

// Return false without changing the fit if there is too little free
// device memory. The deterministic host solver handles that case.
inline bool solve(RidgeHead& head,const std::vector<float>& x,const std::vector<float>& initial,
                  int examples,float penalty,int iterations) {
    int n=(examples+127)/128*128,width=head.width,c=head.classes;
    if(width%128!=0) return false;
    size_t bytes=elements(examples,width,c)*sizeof(float),free_bytes,total;
    checked(hipMemGetInfo(&free_bytes,&total));
    if(free_bytes<bytes+(256ull<<20)) return false;
    Storage buf;
    auto rc=hipMalloc(&buf.data,bytes);
    if(rc==hipErrorOutOfMemory) { (void)hipGetLastError();return false; }
    checked(rc);
    float* data=buf.data;
    float* trans=data+n*width;
    float* temp=trans+n*width;
    float* p=temp+c*n;
    float* w=p+c*width;
    float* r=w+c*width;
    float* g=r+c*width;
    checked(hipMemcpy(data,x.data(),x.size()*sizeof(float),hipMemcpyHostToDevice));
    if(n>examples) checked(hipMemset(data+x.size(),0,size_t(n-examples)*width*sizeof(float)));
    const size_t size=size_t(c)*width*sizeof(float);
    checked(hipMemcpy(p,initial.data(),size,hipMemcpyHostToDevice));
    checked(hipMemcpy(r,p,size,hipMemcpyDeviceToDevice));
    checked(hipMemset(w,0,size));
    transpose<<<dim3(width/32,n/32),256>>>(data,trans,n,width);
    auto run=[&]<int C,int STRIDE>() {
        for(int i=0;i<iterations;++i) {
            product<C,STRIDE><<<dim3(n/STRIDE,(c+C-1)/C),256>>>(p,trans,temp,width,n,c);
            product<C,STRIDE><<<dim3(width/STRIDE,(c+C-1)/C),256>>>(temp,data,g,n,width,c);
            step<<<c,256>>>(p,r,w,g,width,penalty);
        }
    };
    if(c<=16) run.template operator()<16,64>();
    else run.template operator()<32,128>();
    checked(hipGetLastError());
    checked(hipMemcpy(head.weights.data(),w,size,hipMemcpyDeviceToHost));
    if(!std::all_of(head.weights.begin(),head.weights.end(),[](float v){return std::isfinite(v);}))
        throw std::runtime_error("Invalid GPU classifier solution");
    return true;
}

} // namespace perigee::ridge_gpu
