#pragma once
// Perigee-HIP: Zero-dependency Win32 memory-mapped GGUF v3 reader.

#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include <algorithm>
#include <atomic>
#include <system_error>
#include <thread>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <stdexcept>
#include <string>
#include <unordered_map>
#include <vector>

namespace perigee {

enum class GgmlType : uint32_t {
    F32     = 0,
    F16     = 1,
    Q4_0    = 2,
    Q4_1    = 3,
    Q5_0    = 6,
    Q5_1    = 7,
    Q8_0    = 8,
    Q8_1    = 9,
    Q2_K    = 10,
    Q3_K    = 11,
    Q4_K    = 12,
    Q5_K    = 13,
    Q6_K    = 14,
    Q8_K    = 15,
    I8      = 24,
    I16     = 25,
    I32     = 26,
    I64     = 27,
    F64     = 28,
    BF16    = 30,
};

inline size_t ggml_type_block_size(GgmlType t) {
    switch (t) {
        case GgmlType::F32:  return 1;
        case GgmlType::F16:  return 1;
        case GgmlType::BF16: return 1;
        case GgmlType::I32:  return 1;
        case GgmlType::I64:  return 1;
        case GgmlType::Q4_0: return 32;
        case GgmlType::Q8_0: return 32;
        case GgmlType::Q4_K: return 256;
        case GgmlType::Q6_K: return 256;
        default: return 1;
    }
}

inline size_t ggml_type_bytes_per_block(GgmlType t) {
    switch (t) {
        case GgmlType::F32:  return 4;
        case GgmlType::F16:  return 2;
        case GgmlType::BF16: return 2;
        case GgmlType::I32:  return 4;
        case GgmlType::I64:  return 8;
        case GgmlType::Q4_0: return 18;
        case GgmlType::Q8_0: return 34;
        case GgmlType::Q4_K: return 144;
        case GgmlType::Q6_K: return 210;
        default: return 0;
    }
}

enum class GgufValType : uint32_t {
    UINT8   = 0,
    INT8    = 1,
    UINT16  = 2,
    INT16   = 3,
    UINT32  = 4,
    INT32   = 5,
    FLOAT32 = 6,
    BOOL    = 7,
    STRING  = 8,
    ARRAY   = 9,
    UINT64  = 10,
    INT64   = 11,
    FLOAT64 = 12,
};

struct GgufValue {
    GgufValType type = GgufValType::UINT32;
    uint64_t u64 = 0;
    int64_t  i64 = 0;
    double   f64 = 0.0;
    bool     b   = false;
    std::string str;
    GgufValType arr_type = GgufValType::UINT32;
    std::vector<uint64_t>    arr_u64;
    std::vector<int64_t>     arr_i64;
    std::vector<double>      arr_f64;
    std::vector<bool>        arr_bool;
    std::vector<std::string> arr_str;

    uint32_t as_u32() const { return static_cast<uint32_t>(u64); }
    int32_t  as_i32() const { return static_cast<int32_t>(i64); }
    float    as_f32() const { return static_cast<float>(f64); }
};

struct GgufTensorInfo {
    std::string name;
    uint32_t n_dims = 0;
    uint64_t ne[4] = {1, 1, 1, 1};
    GgmlType type = GgmlType::F32;
    uint64_t offset = 0; // relative to data_offset

    uint64_t n_elements() const { return ne[0] * ne[1] * ne[2] * ne[3]; }
    size_t n_bytes() const {
        size_t bs = ggml_type_block_size(type);
        size_t bpb = ggml_type_bytes_per_block(type);
        return (n_elements() / bs) * bpb;
    }
};

// A physical file identity for rejecting local snapshots after a model
// update, including a replacement of the same size and architecture.
struct ModelFileId {
    uint64_t index = 0, modified = 0, size = 0;
    uint32_t volume = 0, reserved = 0;
    bool operator==(const ModelFileId&) const = default;
};
static_assert(sizeof(ModelFileId)==32);

class GgufFile {
public:
    GgufFile() = default;
    ~GgufFile() { close(); }

    GgufFile(const GgufFile&) = delete;
    GgufFile& operator=(const GgufFile&) = delete;

    bool open(const std::string& path, bool load_vocab_arrays = true) {
        close();
        path_ = path;
        hFile_ = CreateFileA(path.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr,
                             OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
        if (hFile_ == INVALID_HANDLE_VALUE) {
            fprintf(stderr, "GgufFile: CreateFileA failed for %s (err=%lu)\n", path.c_str(), GetLastError());
            return false;
        }
        LARGE_INTEGER sz;
        if (!GetFileSizeEx(hFile_, &sz)) {
            close();
            return false;
        }
        file_size_ = static_cast<size_t>(sz.QuadPart);
        hMap_ = CreateFileMappingA(hFile_, nullptr, PAGE_READONLY, 0, 0, nullptr);
        if (!hMap_) {
            fprintf(stderr, "GgufFile: CreateFileMappingA failed (err=%lu)\n", GetLastError());
            close();
            return false;
        }
        base_ = static_cast<const uint8_t*>(MapViewOfFile(hMap_, FILE_MAP_READ, 0, 0, 0));
        if (!base_) {
            fprintf(stderr, "GgufFile: MapViewOfFile failed (err=%lu)\n", GetLastError());
            close();
            return false;
        }
        try {
            if (parse(load_vocab_arrays)) return true;
        } catch (const std::exception& e) {
            fprintf(stderr, "GgufFile: %s in %s\n", e.what(),path.c_str());
        }
        close();
        return false;
    }

    void close() {
        if (base_) { UnmapViewOfFile(base_); base_ = nullptr; }
        if (hMap_) { CloseHandle(hMap_); hMap_ = nullptr; }
        if (hFile_ != INVALID_HANDLE_VALUE) { CloseHandle(hFile_); hFile_ = INVALID_HANDLE_VALUE; }
        file_size_ = data_offset_ = 0;
        kv_.clear();
        tensors_.clear();
        tensor_list_.clear();
    }

    bool has_kv(const std::string& k) const { return kv_.find(k) != kv_.end(); }
    const GgufValue& kv(const std::string& k) const { return kv_.at(k); }

    uint32_t get_u32(const std::string& k, uint32_t def = 0) const {
        auto it = kv_.find(k);
        if (it == kv_.end()) return def;
        if (it->second.type == GgufValType::INT32 || it->second.type == GgufValType::INT64)
            return static_cast<uint32_t>(it->second.i64);
        return static_cast<uint32_t>(it->second.u64);
    }
    int32_t get_i32(const std::string& k, int32_t def = 0) const {
        auto it = kv_.find(k);
        if (it == kv_.end()) return def;
        if (it->second.type == GgufValType::UINT32 || it->second.type == GgufValType::UINT64)
            return static_cast<int32_t>(it->second.u64);
        return static_cast<int32_t>(it->second.i64);
    }
    float get_f32(const std::string& k, float def = 0.0f) const {
        auto it = kv_.find(k);
        if (it == kv_.end()) return def;
        return static_cast<float>(it->second.f64);
    }
    bool get_bool(const std::string& k, bool def = false) const {
        auto it = kv_.find(k);
        if (it == kv_.end()) return def;
        return it->second.b;
    }
    std::string get_str(const std::string& k, const std::string& def = "") const {
        auto it = kv_.find(k);
        if (it == kv_.end()) return def;
        return it->second.str;
    }

    const GgufTensorInfo* find_tensor(const std::string& name) const {
        auto it = tensors_.find(name);
        return it == tensors_.end() ? nullptr : &tensor_list_[it->second];
    }

    const GgufTensorInfo& require_tensor(const std::string& name) const {
        const auto* t = find_tensor(name);
        if (!t) {
            fprintf(stderr, "GgufFile: missing required tensor '%s' in %s\n", name.c_str(), path_.c_str());
            std::abort();
        }
        return *t;
    }

    const void* tensor_data(const GgufTensorInfo& t) const {
        return base_ + data_offset_ + t.offset;
    }

    const void* tensor_data(const std::string& name) const {
        return tensor_data(require_tensor(name));
    }

    // The Windows pager can spend seconds faulting and then unmapping
    // millions of GGUF pages. For streaming uploads, read directly into
    // the pinned transfer buffer and leave the mapped weights untouched.
    void read_into(void* dst, const void* mapped, size_t size) const {
        read_from(hFile_,dst,mapped,size);
    }

private:
    friend class GgufReaders;
    void read_from(HANDLE source,void* dst, const void* mapped, size_t size) const {
        const size_t off = static_cast<const uint8_t*>(mapped) - base_;
        OVERLAPPED position{};
        position.Offset = (DWORD)off;
        position.OffsetHigh = (DWORD)(off >> 32);
        DWORD n = 0;
        if (size > MAXDWORD || !ReadFile(source, dst, (DWORD)size, &n, &position) || n != size)
            std::memcpy(dst, mapped, size);
    }

public:
    const std::vector<GgufTensorInfo>& tensors() const { return tensor_list_; }
    size_t data_offset() const { return data_offset_; }
    size_t file_size() const { return file_size_; }
    ModelFileId file_id() const {
        BY_HANDLE_FILE_INFORMATION info{};
        if (!GetFileInformationByHandle(hFile_,&info)) return {};
        const auto time = info.ftLastWriteTime;
        return {(uint64_t(info.nFileIndexHigh)<<32) | info.nFileIndexLow,
                (uint64_t(time.dwHighDateTime)<<32) | time.dwLowDateTime,
                file_size_, info.dwVolumeSerialNumber, 0};
    }

private:
    struct Cursor {
        const uint8_t* ptr;
        const uint8_t* end;
        void require(uint64_t count) const {
            if (count > uint64_t(end - ptr)) throw std::runtime_error("truncated metadata");
        }
        void advance(uint64_t count) { require(count); ptr += count; }
        template <typename T>
        T read() {
            T v;
            require(sizeof(T));
            std::memcpy(&v, ptr, sizeof(T));
            ptr += sizeof(T);
            return v;
        }
        std::string read_str() {
            uint64_t len = read<uint64_t>();
            require(len);
            if (len > (64u << 20)) throw std::runtime_error("oversized metadata string");
            std::string s(reinterpret_cast<const char*>(ptr), static_cast<size_t>(len));
            ptr += len;
            return s;
        }
        void skip_str() { advance(read<uint64_t>()); }
    };

    static void skip_scalar(Cursor& c, GgufValType t) {
        switch (t) {
            case GgufValType::UINT8:
            case GgufValType::INT8:
            case GgufValType::BOOL:    c.advance(1); break;
            case GgufValType::UINT16:
            case GgufValType::INT16:   c.advance(2); break;
            case GgufValType::UINT32:
            case GgufValType::INT32:
            case GgufValType::FLOAT32: c.advance(4); break;
            case GgufValType::UINT64:
            case GgufValType::INT64:
            case GgufValType::FLOAT64: c.advance(8); break;
            case GgufValType::STRING:  c.skip_str(); break;
            default: throw std::runtime_error("unsupported GGUF metadata type");
        }
    }

    static GgufValue read_value(Cursor& c, GgufValType t, bool skip_large_array) {
        GgufValue v;
        v.type = t;
        switch (t) {
            case GgufValType::UINT8:   v.u64 = c.read<uint8_t>(); break;
            case GgufValType::INT8:    v.i64 = c.read<int8_t>(); break;
            case GgufValType::UINT16:  v.u64 = c.read<uint16_t>(); break;
            case GgufValType::INT16:   v.i64 = c.read<int16_t>(); break;
            case GgufValType::UINT32:  v.u64 = c.read<uint32_t>(); break;
            case GgufValType::INT32:   v.i64 = c.read<int32_t>(); break;
            case GgufValType::FLOAT32: v.f64 = c.read<float>(); break;
            case GgufValType::BOOL:    v.b   = c.read<uint8_t>() != 0; break;
            case GgufValType::STRING:  v.str = c.read_str(); break;
            case GgufValType::UINT64:  v.u64 = c.read<uint64_t>(); break;
            case GgufValType::INT64:   v.i64 = c.read<int64_t>(); break;
            case GgufValType::FLOAT64: v.f64 = c.read<double>(); break;
            case GgufValType::ARRAY: {
                v.arr_type = static_cast<GgufValType>(c.read<uint32_t>());
                uint64_t n = c.read<uint64_t>();
                if (n > 4'000'000 || v.arr_type > GgufValType::FLOAT64 || v.arr_type == GgufValType::ARRAY)
                    throw std::runtime_error("unsupported metadata array");
                c.require(n);
                if (skip_large_array) {
                    for (uint64_t i = 0; i < n; ++i) skip_scalar(c, v.arr_type);
                    break;
                }
                if (v.arr_type == GgufValType::STRING) {
                    v.arr_str.reserve(static_cast<size_t>(n));
                    for (uint64_t i = 0; i < n; ++i) v.arr_str.push_back(c.read_str());
                } else if (v.arr_type == GgufValType::BOOL) {
                    v.arr_bool.reserve(static_cast<size_t>(n));
                    for (uint64_t i = 0; i < n; ++i) v.arr_bool.push_back(c.read<uint8_t>() != 0);
                } else if (v.arr_type == GgufValType::FLOAT32 || v.arr_type == GgufValType::FLOAT64) {
                    v.arr_f64.reserve(static_cast<size_t>(n));
                    for (uint64_t i = 0; i < n; ++i)
                        v.arr_f64.push_back(v.arr_type == GgufValType::FLOAT32 ? c.read<float>() : c.read<double>());
                } else if (v.arr_type == GgufValType::INT8 || v.arr_type == GgufValType::INT16 ||
                           v.arr_type == GgufValType::INT32 || v.arr_type == GgufValType::INT64) {
                    v.arr_i64.reserve(static_cast<size_t>(n));
                    for (uint64_t i = 0; i < n; ++i) {
                        if (v.arr_type == GgufValType::INT8)       v.arr_i64.push_back(c.read<int8_t>());
                        else if (v.arr_type == GgufValType::INT16) v.arr_i64.push_back(c.read<int16_t>());
                        else if (v.arr_type == GgufValType::INT32) v.arr_i64.push_back(c.read<int32_t>());
                        else                                       v.arr_i64.push_back(c.read<int64_t>());
                    }
                } else {
                    v.arr_u64.reserve(static_cast<size_t>(n));
                    for (uint64_t i = 0; i < n; ++i) {
                        if (v.arr_type == GgufValType::UINT8)       v.arr_u64.push_back(c.read<uint8_t>());
                        else if (v.arr_type == GgufValType::UINT16) v.arr_u64.push_back(c.read<uint16_t>());
                        else if (v.arr_type == GgufValType::UINT32) v.arr_u64.push_back(c.read<uint32_t>());
                        else                                        v.arr_u64.push_back(c.read<uint64_t>());
                    }
                }
                break;
            }
            default: throw std::runtime_error("unsupported GGUF metadata type");
        }
        return v;
    }

    bool parse(bool load_vocab_arrays) {
        Cursor c{base_, base_ + file_size_};
        if (file_size_ < 24 || std::memcmp(c.ptr, "GGUF", 4) != 0) {
            fprintf(stderr, "GgufFile: invalid magic\n");
            return false;
        }
        c.ptr += 4;
        uint32_t version = c.read<uint32_t>();
        if (version < 2 || version > 3) {
            fprintf(stderr, "GgufFile: unsupported version %u\n", version);
            return false;
        }
        uint64_t n_tensors = c.read<uint64_t>();
        uint64_t n_kv      = c.read<uint64_t>();
        if (n_tensors > 100000 || n_kv > 100000) throw std::runtime_error("oversized GGUF header");

        for (uint64_t i = 0; i < n_kv; ++i) {
            std::string key = c.read_str();
            GgufValType vtype = static_cast<GgufValType>(c.read<uint32_t>());
            bool skip = !load_vocab_arrays && (
                key == "tokenizer.ggml.tokens" ||
                key == "tokenizer.ggml.merges" ||
                key == "tokenizer.ggml.token_type");
            GgufValue val = read_value(c, vtype, skip);
            if (!skip && !kv_.emplace(std::move(key),std::move(val)).second)
                throw std::runtime_error("duplicate metadata key");
        }

        tensor_list_.reserve(static_cast<size_t>(n_tensors));
        for (uint64_t i = 0; i < n_tensors; ++i) {
            GgufTensorInfo info;
            info.name = c.read_str();
            info.n_dims = c.read<uint32_t>();
            if (!info.n_dims || info.n_dims>4) throw std::runtime_error("invalid tensor rank");
            uint64_t elements=1;
            for (uint32_t d = 0; d < info.n_dims; ++d) {
                uint64_t dim = c.read<uint64_t>();
                if (dim == 0 || dim > UINT64_MAX/elements) throw std::runtime_error("invalid tensor shape");
                info.ne[d] = dim;
                elements *= dim;
            }
            info.type   = static_cast<GgmlType>(c.read<uint32_t>());
            info.offset = c.read<uint64_t>();
            const auto block = ggml_type_block_size(info.type);
            const auto bytes = ggml_type_bytes_per_block(info.type);
            if (bytes == 0 || info.ne[0]%block || elements/block > file_size_/bytes)
                throw std::runtime_error("invalid tensor type or block size: " + info.name);
            if (!tensors_.emplace(info.name,tensor_list_.size()).second)
                throw std::runtime_error("duplicate tensor name");
            tensor_list_.push_back(std::move(info));
        }

        uint64_t alignment = get_u32("general.alignment", 32);
        if (alignment==0 || (alignment & (alignment-1)) || alignment > (1u << 20))
            throw std::runtime_error("invalid data alignment");
        size_t header_end = static_cast<size_t>(c.ptr - base_);
        data_offset_ = (header_end + alignment - 1) / alignment * alignment;
        if (data_offset_ > file_size_) throw std::runtime_error("truncated GGUF header");
        std::vector<std::pair<uint64_t,uint64_t>> ranges;
        const auto available = file_size_-data_offset_;
        for (const auto& t : tensor_list_) {
            if (t.offset % alignment || t.offset > available || t.n_bytes() > available-t.offset)
                throw std::runtime_error("invalid tensor range: " + t.name);
            ranges.emplace_back(t.offset,t.offset+t.n_bytes());
        }
        std::sort(ranges.begin(),ranges.end());
        for (size_t i=1; i<ranges.size(); ++i)
            if (ranges[i].first < ranges[i-1].second) throw std::runtime_error("overlapping tensors");
        return true;
    }

    std::string path_;
    HANDLE hFile_ = INVALID_HANDLE_VALUE;
    HANDLE hMap_  = nullptr;
    const uint8_t* base_ = nullptr;
    size_t file_size_ = 0;
    size_t data_offset_ = 0;
    std::unordered_map<std::string, GgufValue> kv_;
    std::vector<GgufTensorInfo> tensor_list_;
    std::unordered_map<std::string, size_t> tensors_;
};

// Send disjoint parts of a large transfer to three additional CPU readers.
// Each uses an independent file position on the same read-only file.
// The calling thread handles the final part, including any short tail.
// A completed call no longer references the mapped input or destination.
class GgufReaders {
    struct Reader {
        HANDLE file=INVALID_HANDLE_VALUE;
        std::thread worker;
        enum State : int { Idle, Copy, Exit };
        std::atomic<int> state{Idle};
        const GgufFile* model=nullptr;
        void* dst=nullptr;
        const void* src=nullptr;
        size_t size=0;

        bool bind(const GgufFile& model_file) {
            if (file!=INVALID_HANDLE_VALUE) CloseHandle(file);
            file=ReOpenFile(model_file.hFile_,GENERIC_READ,FILE_SHARE_READ,0);
            if (file==INVALID_HANDLE_VALUE) return false;
            model=&model_file;
            if (worker.joinable()) return true;
            try {
                worker=std::thread([this] {
                    for (;;) {
                        state.wait(Idle,std::memory_order_acquire);
                        if (state.load(std::memory_order_acquire)==Exit) return;
                        model->read_from(file,dst,src,size);
                        signal(Idle);
                    }
                });
                return true;
            } catch (const std::system_error&) {
                return false;
            }
        }
        void signal(State next) {
            state.store(next,std::memory_order_release);
            state.notify_one();
        }
        ~Reader() {
            if (worker.joinable()) {
                signal(Exit);
                worker.join();
            }
            if (file!=INVALID_HANDLE_VALUE) CloseHandle(file);
        }
    };
    Reader reader_[3];
    const GgufFile* current_=nullptr;
    int active_=0;
public:
    // Bind again when changing files. Never keep an extra reader across
    // a close and reopen of the same GgufFile object.
    void bind(const GgufFile& model) {
        current_=&model;
        active_=0;
        for (auto& reader:reader_) {
            if (!reader.bind(model)) break;
            ++active_;
        }
    }
    void copy(const GgufFile& file,uint8_t* dst,const uint8_t* src,size_t size) {
        if (&file!=current_ || !active_ || size<(1u<<20)) {
            file.read_into(dst,src,size);
            return;
        }
        const size_t part=(size/(active_+1))&~size_t(4095);
        for (int i=0;i<active_;++i) {
            auto& r=reader_[i];
            r.dst=dst+i*part;
            r.src=src+i*part;
            r.size=part;
            r.signal(Reader::Copy);
        }
        const size_t offset=active_*part;
        file.read_into(dst+offset,src+offset,size-offset);
        for (int i=0;i<active_;++i)
            reader_[i].state.wait(Reader::Copy,std::memory_order_acquire);
    }
};

} // namespace perigee
