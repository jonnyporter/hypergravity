#pragma once
#include "muse_kernels.hip"
#include <type_traits>

namespace perigee {

// Stage eight consecutive channels at a time. Convert the Q8 values
// once per shared tile regardless of how many query heads use the tile.
template<typename Cache>
__device__ __forceinline__ fp16x8 attention_fragment(const Cache* base, int row, int d8) {
    fp16x8 result;
    if constexpr (std::is_same_v<Cache,KvQ4Slot>) {
        using u8x8 = uint8_t __attribute__((ext_vector_type(8)));
        const int group=d8>>2, off=(d8&3)*8;
        u8x8 low;
        __builtin_memcpy(&low,&base[row].lo[group>>1][off],8);
        u8x8 levels=(low >> (4*(group&1))) & 15;
        const unsigned bits=base[row].scale_bias[group];
        const auto scale=__builtin_bit_cast(_Float16,uint16_t(bits&0x7fe0u));
        const _Float16 offset=(_Float16)((bits&31u)|((bits>>10)&32u))*(_Float16).25;
        result = (__builtin_convertvector(levels,fp16x8)-offset)*scale;
    } else if constexpr (std::is_same_v<Cache,KvQ6Slot>) {
        using u8x8 = uint8_t __attribute__((ext_vector_type(8)));
        const int group=d8>>2, off=(d8&3)*8;
        u8x8 low,high;
        __builtin_memcpy(&low,&base[row].lo[group>>1][off],8);
        __builtin_memcpy(&high,&base[row].hi[off],8);
        u8x8 levels=((low >> (4*(group&1))) & 15) | (((high >> (2*group)) & 3)<<4);
        result = (__builtin_convertvector(levels,fp16x8) - (_Float16)31)
                 * (_Float16)base[row].scale[group];
    } else if constexpr (std::is_same_v<Cache,KvQ8Slot>) {
        using i8x8 = int8_t __attribute__((ext_vector_type(8)));
        i8x8 packed;
        __builtin_memcpy(&packed,&base[row].q[d8*8],8);
        result = __builtin_convertvector(packed,fp16x8) * (_Float16)base[row].scale[d8/2];
    } else {
        __builtin_memcpy(&result,base + row*128 + d8*8,16);
    }
    return result;
}

// Perform the same online FP32 normalization for every attention path.
// Each lane holds either the even or the odd scores for a query.
template<bool wide,bool Nonempty=false>
__device__ __forceinline__ fp16x16 attention_probabilities(
        fp32x8 s, int h, float& high, float& sum, fp32x8 (&out)[8]) {
    float top = high;
    #pragma unroll
    for (int j=0; j<8; ++j) top = fmaxf(top,s[j]);
    top = fmaxf(top, __shfl_xor(top,16));
    const float adjust = fast_exp(high - top);
    // A split that sees only masked keys must contribute zero mass.
    fp32x8 probabilities;
    float local_sum = 0;
    #pragma unroll
    for (int j=0; j<8; ++j) {
        const float p = Nonempty || top > -1e29f ? fast_exp(s[j] - top) : 0.f;
        local_sum += p;
        probabilities[j] = p;
    }
    fp16x16 prob;
    if constexpr (wide) {
        // One exchange of two packed probabilities per lane pair.
        // Interleave even and odd positions for V^T @ P without
        // changing the order of the FP32 running sum.
        using Words4 = unsigned __attribute__((ext_vector_type(4)));
        using Words8 = unsigned __attribute__((ext_vector_type(8)));
        const auto src = __builtin_bit_cast(Words4,__builtin_convertvector(probabilities,fp16x8));
        Words8 packed;
        #pragma unroll
        for (int j=0; j<4; ++j) {
            const unsigned a = src[j];
            const unsigned b = __builtin_amdgcn_permlanex16(a,a,0x76543210u,0xfedcba98u,0,0);
            packed[2*j]   = __builtin_amdgcn_perm(b,a,h ? 0x01000504 : 0x05040100);
            packed[2*j+1] = __builtin_amdgcn_perm(b,a,h ? 0x03020706 : 0x07060302);
        }
        prob = __builtin_bit_cast(fp16x16,packed);
    } else {
        #pragma unroll
        for (int j=0; j<8; ++j) {
            const float p = probabilities[j], other=__shfl_xor(p,16);
            prob[2*j]   = (_Float16)(h ? other : p);
            prob[2*j+1] = (_Float16)(h ? p : other);
        }
    }
    sum = sum*adjust + (local_sum + __shfl_xor(local_sum,16));
    // A wave's 64 accumulators need rescaling only when a new maximum
    // arrives. The probability of that falls as the sequence grows.
    if (__any(top != high)) {
        #pragma unroll
        for (int d=0; d<8; ++d) out[d] *= adjust;
    }
    high = top;
    return prob;
}

// WMMA computes K @ Q^T and then V^T @ P. Each half-wave lane owns
// eight scores of *one* query. Its partner lane owns the other eight.
// This removes the LDS probability tile and the repeated 16-lane
// reductions for each query. Both accumulators stay in FP32.
template<int WAVES, int ROWS, bool SPLIT, bool CAUSAL = true,
         bool WINDOWED = true, typename Cache = __half, bool BATCH = false, bool GROUP = false>
__global__ __launch_bounds__(WAVES * 32)
void kernel_wmma_attention(
        const __half* __restrict__ Q, const Cache* __restrict__ K,
        const Cache* __restrict__ V, __half* __restrict__ output,
        float* __restrict__ maxima, float* __restrict__ sums, float* __restrict__ partial,
        const StepMeta* __restrict__ meta, int M, int n_q, int n_kv, int stride,
        int ring, int start, int window, bool use_tail, float scale,
        const __half* __restrict__ qkvg, const BatchStep* __restrict__ batch = nullptr) {
    constexpr int HEADS = 16 / ROWS;
    constexpr int THREADS = WAVES * 32;
    // The batched helper uses one noncausal interval per request.
    static_assert(!BATCH || GROUP || (CAUSAL && SPLIT && ROWS==WAVES));
    if constexpr (GROUP && !CAUSAL)
        if (blockIdx.x>=batch->blocks) return;
    static_assert(!GROUP || (BATCH && ROWS==16));
    constexpr bool shared_prefix = BATCH && !GROUP && ROWS>1;
    static_assert(ROWS*HEADS==16 && (WAVES==1 || WAVES==2 || WAVES==4 || WAVES==8 || WAVES==16));
    const int tid = threadIdx.x, wave = tid >> 5;
    const int l = tid & 15, h = (tid >> 4) & 1;
    const int row0 = GROUP ? batch->block[blockIdx.x].begin : int(blockIdx.x) * ROWS;
    const int bound = GROUP ? batch->block[blockIdx.x].end : M;
    const int m = row0 + l / HEADS;
    const int qh = (blockIdx.y * WAVES + wave) * HEADS + l % HEADS;
    const int head = (blockIdx.y * WAVES * HEADS) / (n_q / n_kv);
    const int pos0 = BATCH ? batch->prefix : meta ? meta->start_pos : start;
    const bool tree = !BATCH && CAUSAL && SPLIT && ROWS>=8 && meta && meta->tree.visible[0];
    const int pos = pos0 + (BATCH ? batch->lane[min(m,bound-1)].seen : tree ? meta->tree.depth[m] : m);
    const uint32_t history = tree ? meta->tree.visible[m] : 0;
    // Alternative branches occupy physical rows in probability order.
    // Even a later tile can contain a child of the root at logical depth 1.
    const int last = GROUP ? pos0+batch->lane[bound-1].seen :
                     BATCH ? (shared_prefix ? pos0-1 : pos) :
                             pos0 + (CAUSAL && !tree ? min(M,row0+ROWS) : M) - 1;
    const int first = GROUP ? pos0+batch->lane[row0].seen :
                      BATCH ? (shared_prefix ? pos0 : pos) :
                              pos0 + (CAUSAL && !tree ? row0 : 0);
    const int floor = BATCH ? (!GROUP && !shared_prefix && start ? pos0 : 0)
                            : (CAUSAL && meta ? meta->attention_floor : 0);
    const int key_begin = WINDOWED && window ? max(floor, first - window + 1) : floor;
    const int key_end = last + 1;
    const int tiles = (key_end - key_begin + 15) / 16;
    const int lo = SPLIT ? tiles * blockIdx.z / gridDim.z : 0;
    const int hi = SPLIT ? tiles * (blockIdx.z + 1) / gridDim.z : tiles;
    const int idx = ((int)blockIdx.z * M + m) * n_q + qh;

    const __half* q = Q + (min(bound - 1, m) * n_q + qh) * 128;
    constexpr int channels = std::is_same_v<Cache,__half> ? 128 : 1;
    const Cache* k = K + (int64_t)head * stride * channels;
    const Cache* v = V + (int64_t)head * stride * channels;
    fp16x16 qreg[8];
    fp32x8 out[8]{};
    #pragma unroll
    for (int d = 0; d < 8; ++d)
        __builtin_memcpy(&qreg[d], q + d*16, 32);
    float high = -1e30f, sum = 0.f;
    // A wide work group reuses each key and value across all 16 query
    // heads mapped to that KV head. Ping-pong the tiles in shared memory
    // so waves can start loading the next tile while others finish V.
    constexpr bool wide = WAVES>=8;
    constexpr int buffers = wide ? 2 : 1;
    alignas(16) __shared__ fp16x8 keys[buffers][16][17];
    alignas(16) __shared__ fp16x2 values[buffers][16][100];

    for (int tile = lo; tile < hi; ++tile) {
        const int buf = wide ? (tile&1) : 0;
        const int begin = key_begin + tile*16;
        auto slot = [&](int offset) {
            const int p = min(begin+offset,key_end-1);
            if constexpr (shared_prefix) return ring ? p%ring : p;
            if constexpr (GROUP && !CAUSAL)
                if (p>=first) return ring+row0+(p-first);
            if constexpr (BATCH) return batch_slot(batch,GROUP ? row0 : m,p,ring);
            return WINDOWED && ring ? (use_tail && p>=pos0 ? ring+p-pos0 : p%ring) : p;
        };
        auto stage_values = [&](int pair, int d8) {
            const fp16x8 a = attention_fragment(v,slot(pair*2),d8);
            const fp16x8 b = attention_fragment(v,slot(pair*2+1),d8);
            #pragma unroll
            for (int u=0; u<8; ++u)
                values[buf][d8][12*u+pair] = fp16x2{a[u],b[u]};
        };
        if constexpr (WAVES==16) {
            if (tid<256) {
                const int index=tid>>4;
                keys[buf][index][l] = attention_fragment(k,slot(index),l);
            } else if (tid<384) stage_values((tid-256)>>4,l);
        } else {
            // With eight waves the first four load K and the rest load V.
            // Smaller work groups load both, one or two row pairs at a time.
            #pragma unroll
            for (int j=0; j<128; j+=THREADS) {
                const int pair = ((tid+j)&127)>>4;
                if (tid<128) {
                    #pragma unroll
                    for (int b=0; b<2; ++b) {
                        const int index=pair*2+b;
                        keys[buf][index][l] = attention_fragment(k,slot(index),l);
                    }
                }
                if (!wide || tid>=128) stage_values(pair,l);
            }
        }
        __syncthreads();
        fp32x8 s{};
        #pragma unroll
        for (int d = 0; d < 8; ++d) {
            fp16x16 kreg;
            __builtin_memcpy(&kreg, &keys[buf][l][d*2], 32);
            s = __builtin_amdgcn_wmma_f32_16x16x16_f16_w32(kreg, qreg[d], s);
        }
        // Most tiles are wholly inside every query's causal range.
        // Keep the position, ring and branch tests off that common path.
        const bool inner = shared_prefix ?
            (begin+15<pos0 && (!WINDOWED || !window || begin>pos-window)) :
            (begin+15<=first && (!WINDOWED || !window || begin>last-window));
        s *= scale;
        if (!inner) {
            #pragma unroll
            for (int j=0; j<8; ++j) {
                const int key = begin + 2*j + h;
                bool valid = CAUSAL ? (key <= pos && (!WINDOWED || !window || key > pos-window))
                                    : key <= last;
                if constexpr (shared_prefix) valid=valid && key<pos0;
                if (tree && key >= pos0)
                    valid = key < key_end && (history & (1u << ((key-pos0)&31)));
                if (!valid) s[j] = -1e30f;
            }
        }
        const fp16x16 prob=attention_probabilities<wide>(s,h,high,sum,out);
        #pragma unroll
        for (int d=0; d<8; ++d) {
            fp16x16 vreg;
            __builtin_memcpy(&vreg, &values[buf][2*d+(l>>3)][(l&7)*12], 32);
            out[d] = __builtin_amdgcn_wmma_f32_16x16x16_f16_w32(vreg, prob, out[d]);
        }
        if constexpr (!wide) __syncthreads();
    }
    if (m >= bound) return;
    if constexpr (SPLIT) {
        if (!h) {
            maxima[idx] = high;
            sums[idx] = sum;
        }
        if (lo == hi) return;
    }
    const float inv = 1.f/sum;
    #pragma unroll
    for (int d = 0; d < 8; ++d) {
        #pragma unroll
        for (int j = 0; j < 8; ++j) {
            const int c = d*16 + 2*j + h;
            if constexpr (SPLIT) {
                partial[idx*128 + c] = out[d][j];
            } else {
                float y = out[d][j]*inv;
                if (qkvg) y /= 1.f + fast_exp(-__half2float(qkvg[m*8704+4608+qh*128+c]));
                output[idx*128 + c] = __float2half(y);
            }
        }
    }
}

// For a long prompt, each group of 16 query rows would repeat the
// same low-bit conversion and transpose of every earlier key/value tile.
// Expand a bounded band once per layer into the exact FP16 operands.
// Each key and value tile stores 16 rows of 16 eight-half fragments.
constexpr int band_tile_bytes = 2*2*16*128*sizeof(__half); // two heads, K and V

// The graph may be replayed at a different position. For a sliding
// window, groups of eight queries can start on either half of a tile.
// Stage those two phases, plus the zero origin if we cross the edge.
// Inactive phases leave before reading any cache entries.
__device__ __forceinline__ int phase_origin(int start,int window,int phase) {
    if (!phase) return 0;
    const int edge=start-window+1;
    return max(0,edge)+((min(edge,0)+8*(phase-1))&15);
}

template<bool Wrap=false,bool Verify=false,class Cache>
__global__ __launch_bounds__(256)
void kernel_prepare_band(const Cache* __restrict__ k, const Cache* __restrict__ v,
                         fp16x8* __restrict__ ek, fp16x8* __restrict__ ev,
                         int stride, int first_tile, int valid, int origin=0, int ring=0,
                         const StepMeta* meta=nullptr,int window=0) {
    const int tid=threadIdx.x,l=tid&15,h=tid>>4;
    const int start=(blockIdx.x+first_tile)*16;
    int cursor=0;
    const int phase=blockIdx.z;
    if constexpr (Verify) {
        cursor=meta->start_pos;
        if constexpr (Wrap) {
            if (!phase && cursor>=window-1) return;
            if (phase && cursor+valid<window) return;
            origin=phase_origin(cursor,window,phase);
        }
        valid+=cursor-origin;
        if (start>=valid) return;
    }
    const int base=blockIdx.y*stride;
    const int index=((phase*2+blockIdx.y)*gridDim.x+blockIdx.x)*256+tid;
    __shared__ fp16x8 tile[16][17];
    auto slot=[&](int r) {
        const int p=origin+min(start+r,valid-1);
        if constexpr (Wrap && Verify) if (p>=cursor) return base+ring+p-cursor;
        return base+(Wrap ? p%ring : p);
    };
    tile[h][l]=attention_fragment(v,slot(h),l);
    ek[index]=attention_fragment(k,slot(l),h);
    __syncthreads();
    fp16x8 transposed;
    #pragma unroll
    for (int j=0; j<8; ++j)
        transposed[j]=tile[(h&1)*8+j][(h&14)+(l>>3)][l&7];
    ev[index]=transposed;
}

// One eight-wave group covers 16 queries and eight query heads. Keep
// the original tile boundaries, even at a sliding-window edge. Direct
// computes an unsplit prefill, otherwise each launch covers a subset
// of the original six ranges. Neither mode permits a draft tree.
template<bool Aligned,bool Direct=false,bool Verify=false,bool Local=false>
__global__ __launch_bounds__(256)
void kernel_band_attention(const __half* __restrict__ q,
        const fp16x8* __restrict__ k, const fp16x8* __restrict__ v,
        float* __restrict__ maxima, float* __restrict__ sums, float* __restrict__ partial,
        int rows, int start, float scale, int first_split, int first_tile, int band_tiles,
        __half* output=nullptr, const __half* gates=nullptr, int window=0,
        const StepMeta* meta=nullptr) {
    const int tid=threadIdx.x, l=tid&15, h=(tid>>4)&1;
    static_assert(!(Verify && Direct) && (!Local || Verify));
    constexpr int group=Local ? 8 : 16;
    const int row=blockIdx.x*group+(Local ? l>>1 : l);
    const int head=Local ? blockIdx.y*16+2*(tid>>5)+(l&1) : blockIdx.y*8+(tid>>5);
    const int cursor=Verify ? meta->start_pos : start;
    const int first=cursor+blockIdx.x*group;
    const int end=cursor+min(rows,(int(blockIdx.x)+1)*group);
    const int phase=Local && first>=window-1 ? 1+(blockIdx.x&1) : 0;
    const int begin=Local ? max(0,first-window+1) : 0;
    const int offset=Local ? (begin-phase_origin(cursor,window,phase))/16 : 0;
    const int tiles=(end-begin+15)/16;
    const int split=first_split+blockIdx.z;
    const int parts=Verify ? int(gridDim.z) : 6;
    const int lo=Direct ? (window ? max(0,first-window+1)/16 : 0) : tiles*split/parts;
    const int hi=Direct ? tiles : tiles*(split+1)/parts;
    const int base=((phase*2+(head>>4))*band_tiles+offset-first_tile)*256+tid;
    // A very short prefix can leave a split empty. Merge ignores it.
    if constexpr (Verify) {
        if (lo==hi) {
            if (!h && row<rows) {
                const int idx=(split*rows+row)*32+head;
                maxima[idx]=-1e30f;
                sums[idx]=0.f;
            }
            return;
        }
    }
    const __half* query=q+(min(rows-1,row)*32+head)*128;
    fp16x16 qreg[8];
    fp32x8 out[8]{};
    #pragma unroll
    for (int d=0; d<8; ++d) __builtin_memcpy(&qreg[d],query+d*16,32);
    // Keep adjacent rows together in LDS. Each half-wave consumes
    // corresponding 16-byte fragments of one 16-row matrix tile.
    alignas(16) __shared__ fp16x8 keys[2][256];
    alignas(16) __shared__ fp16x8 values[2][256];
    auto fragment=[&](const fp16x8* table,int d) {
        fp16x16 value;
        __builtin_memcpy(&value,table+d*32+l,16);
        __builtin_memcpy((char*)&value+16,table+d*32+16+l,16);
        return value;
    };
    float high=-1e30f, sum=0.f;
    fp16x8 pk=k[base+lo*256], pv=v[base+lo*256];
    for (int tile=lo; tile<hi; ++tile) {
        const int buf=tile&1;
        if (!Aligned && begin+tile*16+16>end) {
            // Match the unprepared attention kernel's repeated last
            // element, including operands in the masked part of the tile.
            const int valid=end-1-begin-tile*16;
            const int origin=base+tile*256-tid;
            if (l>valid) pk=k[origin+(tid&~15)+valid];
            const fp16x8 tail=v[origin+((tid>>5)*2+(valid>>3))*16+l];
            const auto pad=tail[valid&7];
            #pragma unroll
            for (int j=0; j<8; ++j)
                if (h*8+j>valid) pv[j]=pad;
        }
        keys[buf][tid]=pk;
        values[buf][tid]=pv;
        __syncthreads();

        fp32x8 s{};
        #pragma unroll
        for (int d=0; d<8; ++d) {
            const auto key=fragment(keys[buf],d);
            s=__builtin_amdgcn_wmma_f32_16x16x16_f16_w32(key,qreg[d],s);
        }
        // Overlap the following global reads with normalization and
        // the value product. The next iteration writes the other buffer.
        const int next=base+min(tile+1,hi-1)*256;
        pk=k[next];
        pv=v[next];
        s*=scale;
        if (begin+tile*16+15>first || ((Direct || Local) && window && begin+tile*16<=end-1-window)) {
            #pragma unroll
            for (int j=0; j<8; ++j) {
                const int key=begin+tile*16+2*j+h;
                if (key>cursor+row || ((Direct || Local) && window && key<=cursor+row-window)) s[j]=-1e30f;
            }
        }
        // A split in the verifier may be fully masked for some queries.
        const fp16x16 prob=attention_probabilities<true,!Verify>(s,h,high,sum,out);
        #pragma unroll
        for (int d=0; d<8; ++d) {
            const auto value=fragment(values[buf],d);
            out[d]=__builtin_amdgcn_wmma_f32_16x16x16_f16_w32(value,prob,out[d]);
        }
    }
    if (row>=rows) return;
    if constexpr (Direct) {
        const int index=(row*32+head)*128;
        const float inv=1.f/sum;
        #pragma unroll
        for (int d=0; d<8; ++d) {
            #pragma unroll
            for (int j=0;j<8;++j) {
                const int c=d*16+2*j+h;
                float y=out[d][j]*inv;
                if (gates) y/=1.f+fast_exp(-__half2float(gates[row*8704+4608+head*128+c]));
                output[index+c]=__float2half(y);
            }
        }
    } else {
        const int index=(split*rows+row)*32+head;
        if (!h) {
            maxima[index]=high;
            sums[index]=sum;
        }
        #pragma unroll
        for (int d=0; d<8; ++d)
            #pragma unroll
            for (int j=0; j<8; ++j)
                partial[index*128+d*16+2*j+h]=out[d][j];
    }
}

// For unsplit prompt blocks, the partial-output allocation is free.
// Transpose the visible K,V range once per layer in that allocation.
template<class Cache>
inline bool prepared_prompt(const __half* q,const Cache* k,const Cache* v,__half* out,
        int rows,int start,int stride,int ring,int window,float scale,const __half* gates,
        void* temporary,size_t bytes,hipStream_t stream) {
    if (!temporary || rows<128 || start<0 || (window && !ring)) return false;
    // To keep identical FP32 reductions the window's first key must
    // advance in complete tiles or stay at zero throughout the block.
    if (window && (window<16 || (start<window-1 && start+rows>window))) return false;
    const int origin=window ? max(0,start-window+1) : 0;
    const int visible=start+rows-origin;
    const int tiles=(visible+15)/16;
    if (size_t(tiles)*band_tile_bytes>bytes || (ring && visible>ring)) return false;
    auto* ek=static_cast<fp16x8*>(temporary);
    auto* ev=ek+2*256*tiles;
    if (ring)
        kernel_prepare_band<true><<<dim3(tiles,2),256,0,stream>>>(k,v,ek,ev,stride,0,visible,origin,ring);
    else
        kernel_prepare_band<<<dim3(tiles,2),256,0,stream>>>(k,v,ek,ev,stride,0,visible);
    const dim3 grid((rows+15)/16,4,1);
    auto run=[&]<bool aligned>(){
        kernel_band_attention<aligned,true><<<grid,256,0,stream>>>(q,ek,ev,nullptr,nullptr,nullptr,
                rows,start-origin,scale,0,0,tiles,out,gates,window);
    };
    if ((((start-origin)|rows)&15)==0) run.template operator()<true>();
    else run.template operator()<false>();
    return true;
}

template<class Cache>
inline bool prepared_attention(
        const __half* q, const Cache* k, const Cache* v,
        float* maxima, float* sums, float* partial, int rows, int start,
        int stride, float scale, void* workspace, size_t bytes, hipStream_t stream) {
    if (!workspace || start<8192 || rows<128) return false;
    const int capacity=int(bytes/band_tile_bytes);
    const int last=(start+rows+15)/16;
    const int first=(start+15)/16;
    // Cover every query block's slightly different split boundary. The
    // extra tiles at a band edge can overlap the next launch.
    int step=0;
    for (int pass:{6,3,2,1}) {
        const int worst=last-first*(6-pass)/6;
        if (worst<=capacity) { step=pass; break; }
    }
    if (!step) return false;
    auto* ek=static_cast<fp16x8*>(workspace);
    for (int b=0; b<6; b+=step) {
        const int offset=first*b/6;
        const int tiles=last*(b+step)/6-offset;
        auto* ev=ek+2*256*tiles;
        kernel_prepare_band<<<dim3(tiles,2),256,0,stream>>>(k,v,ek,ev,stride,offset,start+rows);
        const dim3 grid((rows+15)/16,4,step);
        if (((start|rows)&15)==0)
            kernel_band_attention<true><<<grid,256,0,stream>>>(
                q,ek,ev,maxima,sums,partial,rows,start,scale,b,offset,tiles);
        else
            kernel_band_attention<false><<<grid,256,0,stream>>>(
                q,ek,ev,maxima,sums,partial,rows,start,scale,b,offset,tiles);
    }
    return true;
}

// Match the exact row grouping, split boundaries and normalization used
// by the direct verifier. Only speculative blocks above the tree limit
// are eligible. Scratch belongs to the subsequent feed-forward layer.
constexpr int prepared_verify_limit=16384;
inline int verify_band_tiles(int rows,int stride,int window) {
    const int cap=window ? window-1+rows : std::min(stride,prepared_verify_limit+rows);
    return (cap+15)/16;
}

template<class Cache>
inline bool prepared_verify(const __half* q,const Cache* k,const Cache* v,
        float* maxima,float* sums,float* partial,const StepMeta* meta,
        int rows,int start,int stride,int ring,int window,bool tail,int splits,
        float scale,void* temporary,size_t bytes,hipStream_t stream) {
    if (!meta || !temporary || rows<128 || start<0) return false;
    if (window) {
        if (!tail || window<16 || ring<window || ring+rows>stride) return false;
    } else if (start>=prepared_verify_limit || ring || tail) return false;
    const int tiles=verify_band_tiles(rows,stride,window);
    const int phases=window ? 3 : 1;
    if (size_t(tiles)*phases*band_tile_bytes>bytes) return false;
    auto* ek=static_cast<fp16x8*>(temporary);
    auto* ev=ek+2*phases*256*tiles;
    auto run=[&]<bool local>() {
        kernel_prepare_band<local,true><<<dim3(tiles,2,phases),256,0,stream>>>(
            k,v,ek,ev,stride,0,rows,0,ring,meta,window);
        constexpr int group=local ? 8 : 16;
        const dim3 grid((rows+group-1)/group,local ? 2 : 4,splits);
        kernel_band_attention<false,false,true,local><<<grid,256,0,stream>>>(
            q,ek,ev,maxima,sums,partial,rows,start,scale,0,0,tiles,nullptr,nullptr,window,meta);
    };
    if (window) run.template operator()<true>();
    else run.template operator()<false>();
    return true;
}

// Keep the dispatch used by inference and the double-precision tests in
// one place. The target has 32 query heads, 2 KV heads and head size 128.
// Query blocks share keys. Split long prompts into independent key ranges,
// with a 48 MiB scratch minimum and six partials per prompt row.
constexpr int max_partial_rows = 6*512;

inline int attention_splits(int rows, int start, bool local, bool verify=false) {
    if (verify && rows>32) {
        const int target=local ? 6 : start<32768 ? 8 : start<131072 ? 16 : 32;
        return std::min(max_partial_rows/rows,target);
    }
    if (rows>32) return !local && start>=8192 ? 6 : 1;
    if (local) return rows<=5 ? 24 : 12;
    if (rows<=5) return start<32768 ? 48 : max_attention_splits;
    return (start<32768 ? 24 : (start<131072 ? 48 : 128))/((rows+15)/16);
}

template<class Cache>
inline void target_attention(
        const __half* q, const Cache* k, const Cache* v, __half* out,
        float* maxima, float* sums, float* partial, const StepMeta* meta,
        int rows, int stride, int ring, int start, int window, bool tail,
        float scale, const __half* gates = nullptr, float* xsum = nullptr,
        hipStream_t stream = nullptr, void* workspace = nullptr, size_t bytes = 0, int section_floor = 0, bool verify = false, size_t partial_bytes=0) {
    constexpr int heads=32, n_kv=2;
    const int splits=attention_splits(rows,start-section_floor,window!=0,verify);
    if (splits==1) {
        if (!verify && !tail && !section_floor && partial_bytes &&
            prepared_prompt(q,k,v,out,rows,start,stride,ring,window,scale,gates,
                            partial,partial_bytes,stream)) return;
        kernel_wmma_attention<4,16,false><<<dim3((rows+15)/16, heads/4),128,0,stream>>>(
            q,k,v,out,nullptr,nullptr,nullptr,meta,rows,heads,n_kv,stride,ring,
            start,window,tail,scale,gates);
        return;
    }
    auto launch = [&]<int W, int R, bool Local = false>() {
        dim3 grid((rows+R-1)/R,heads/(W*(16/R)),splits);
        kernel_wmma_attention<W,R,true,true,Local><<<grid,W*32,0,stream>>>(
            q,k,v,nullptr,maxima,sums,partial,meta,rows,heads,n_kv,stride,ring,
            start,window,tail,scale,nullptr);
    };
    if (verify && !section_floor && prepared_verify(q,k,v,maxima,sums,partial,meta,rows,start,
            stride,ring,window,tail,splits,scale,workspace,bytes,stream)) {
        // Merge the same partials below.
    } else if (window) {
        if (rows<=5) launch.template operator()<4,4,true>();
        else if (rows<=16) launch.template operator()<4,8,true>();
        else launch.template operator()<8,8,true>();
    } else if (rows>32) {
        if (verify || tail || section_floor || !prepared_attention(q,k,v,maxima,sums,partial,rows,start,stride,scale,workspace,bytes,stream))
            launch.template operator()<16,16>();
    }
    else if (rows<=2 && start-section_floor>=32768) launch.template operator()<2,2>();
    else if (rows<=5) launch.template operator()<4,4>();
    else launch.template operator()<8,8>();
    kernel_flash_attn_merge<<<dim3(heads,rows),128,0,stream>>>(
        maxima,sums,partial,out,rows,heads,splits,gates,xsum,8704,4608);
}

// Share each long prefix tile across eight requests. The private suffix
// uses a separate partial softmax for each request. Merge both ranges
// using their actual maxima and sums, preserving dense causal attention.
// With a short prefix, one launch can read the two ranges together.
template<class Cache>
inline void batch_attention(
        const __half* q, const Cache* k, const Cache* v, __half* out,
        float* maxima, float* sums, float* partial, const BatchStep* batch,
        int rows, int stride, int ring, int window, int prefix, float scale,
        const __half* gates, float* xsum, hipStream_t stream, int width=0,
        int blocks=0,int longest=0) {
    constexpr int heads=32, n_kv=2;
    if (blocks) {
        // Tile across positions in the same request. One set of K,V
        // fragments serves up to 16 queries, including wrapped histories.
        if (!window && longest>=8192) {
            kernel_wmma_attention<16,16,true,true,false,Cache,true,true>
                  <<<dim3(blocks,n_kv,6),512,0,stream>>>(q,k,v,nullptr,maxima,sums,partial,
                       nullptr,rows,heads,n_kv,stride,ring,0,window,false,scale,nullptr,batch);
            kernel_flash_attn_merge<<<dim3(heads,rows),128,0,stream>>>(maxima,sums,partial,
                       out,rows,heads,6,gates,xsum,8704,4608);
        } else {
            kernel_wmma_attention<4,16,false,true,true,Cache,true,true>
                  <<<dim3(blocks,heads/4),128,0,stream>>>(q,k,v,out,nullptr,nullptr,nullptr,
                       nullptr,rows,heads,n_kv,stride,ring,0,window,false,scale,gates,batch);
        }
        return;
    }
    // Preserve the softmax partitions when compacting or filling
    // a matrix tile with extra predictions for the same requests.
    const int base=width<rows && rows<=BatchStep::draft_budget(width,prefix) ? width : rows;
    const bool share=base>=4 && prefix>=1024;
    const int divisor=(rows==16 || rows==32) && width>rows ? width : base;
    const int shared=share ? std::min(128,(!window && prefix>=32768 ? 2048 : 768)/divisor) : 0;
    const int tail=std::clamp((share ? 384 : 768)/divisor,1,96);
    if (share) {
        kernel_wmma_attention<8,8,true,true,true,Cache,true>
              <<<dim3((rows+7)/8,n_kv,shared),256,0,stream>>>(
                q,k,v,nullptr,maxima,sums,partial,nullptr,rows,heads,n_kv,stride,ring,
                0,window,false,scale,nullptr,batch);
    }
    const int off=shared*heads*rows;
    kernel_wmma_attention<1,1,true,true,true,Cache,true>
          <<<dim3(rows,n_kv,tail),32,0,stream>>>(
            q,k,v,nullptr,maxima+off,sums+off,partial+128*off,nullptr,rows,heads,n_kv,stride,ring,
            share?1:0,window,false,scale,nullptr,batch);
    kernel_flash_attn_merge<<<dim3(heads,rows),128,0,stream>>>(
        maxima,sums,partial,out,rows,heads,shared+tail,gates,xsum,8704,4608);
}

} // namespace perigee
