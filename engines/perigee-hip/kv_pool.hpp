#pragma once
// Pinned host snapshot pool and optional local PKV3 disk persistence.
#include "gguf.hpp"
#include "crc32c.hpp"
#include <hip/hip_runtime.h>
#include <windows.h>
#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <atomic>
#include <thread>
#include <string_view>
#include <string>
#include <unordered_map>
#include <vector>

namespace perigee {

struct KvSnapshot {
    std::string slot;
    std::vector<int32_t> tokens;     // exact committed token IDs [0 .. kv_len)
    // Only automatic RAM snapshots carry the distribution at the end of
    // a question. PKV files continue to hold just the token IDs and KV.
    std::vector<float> turn_logits;
    size_t ram_bytes() const {
        return total_bytes + sizeof(int32_t)*tokens.size() + sizeof(float)*turn_logits.size();
    }
    int kv_len         = 0;          // target committed length
    int swa_floor      = 0;
    int df_kv_len      = 0;          // DFlash-2 committed length
    int swa_stored     = 0;          // min(kv_len, swa_ring_cap)
    int df_swa_stored  = 0;          // min(df_kv_len, swa_ring_cap)
    size_t full_row_bytes = 256;     // bytes per (kv_head, slot) for target full layers
    size_t swa_row_bytes  = 256;     // bytes per (kv_head, slot) for target/dflash SWA layers
    size_t total_bytes = 0;          // pinned host allocation size
    uint8_t* pinned_buf = nullptr;   // single contiguous hipHostMalloc buffer!
    uint64_t last_touch = 0;

    KvSnapshot() = default;
    ~KvSnapshot() { release(); }
    KvSnapshot(const KvSnapshot&) = delete;
    KvSnapshot& operator=(const KvSnapshot&) = delete;
    KvSnapshot(KvSnapshot&& o) noexcept { *this = std::move(o); }
    KvSnapshot& operator=(KvSnapshot&& o) noexcept {
        if (this != &o) {
            release();
            slot = std::move(o.slot);
            tokens = std::move(o.tokens);
            turn_logits = std::move(o.turn_logits);
            kv_len = o.kv_len; df_kv_len = o.df_kv_len; swa_floor = o.swa_floor;
            swa_stored = o.swa_stored; df_swa_stored = o.df_swa_stored;
            full_row_bytes = o.full_row_bytes; swa_row_bytes = o.swa_row_bytes;
            total_bytes = o.total_bytes;
            pinned_buf = o.pinned_buf; o.pinned_buf = nullptr; o.total_bytes = 0;
            last_touch = o.last_touch;
        }
        return *this;
    }

    void release() {
        if (pinned_buf) {
            (void)hipHostFree(pinned_buf);
            pinned_buf = nullptr;
            total_bytes = 0;
        }
    }
};

// A row's size alone does not describe its transform. A changed encoding
// must never be loaded as an earlier layout with the same byte count.
inline uint32_t snapshot_encoding(size_t row_bytes) {
    switch(row_bytes) {
        case 256: return 16;
        case 144: return 8 | (1u << 8);
        case 104: return 6 | (1u << 8);
        case 72:  return 4 | (2u << 8);
        default:  return 0;
    }
}

struct PkvDiskHeader {
    char     magic[4];       // PKV3 includes ring geometry and rollback validity
    uint32_t version;
    int32_t  swa_floor;
    int32_t  ring_cap;
    uint32_t has_dflash;
    uint32_t checksum;
    int32_t  kv_len;
    int32_t  df_kv_len;
    int32_t  swa_stored;
    int32_t  df_swa_stored;
    uint32_t encoding;
    uint32_t full_row_bytes;
    uint32_t swa_row_bytes;
    uint32_t n_tokens;
    uint64_t payload_bytes;
    ModelFileId target, draft;
};
static_assert(sizeof(PkvDiskHeader)==128);

inline uint32_t snapshot_header_crc(PkvDiskHeader header, const KvSnapshot& snapshot) {
    header.checksum=0;
    const auto crc=crc32c(0,&header,sizeof(header));
    return crc32c(crc,snapshot.tokens.data(),snapshot.tokens.size()*sizeof(int32_t));
}

// Read and write the PKV3 bytes directly in bounded transfers. The
// standard library's narrow file buffer is expensive for multi-GiB
// snapshots on Windows. Every call still requires an exact byte count.
class SnapshotFile {
    HANDLE handle_;
public:
    SnapshotFile(const char* path,bool writing)
        : handle_(CreateFileA(path,writing ? GENERIC_WRITE : GENERIC_READ,
                              writing ? 0 : FILE_SHARE_READ,nullptr,
                              writing ? TRUNCATE_EXISTING : OPEN_EXISTING,
                              FILE_ATTRIBUTE_NORMAL,nullptr)) {}
    SnapshotFile(const SnapshotFile&) = delete;
    SnapshotFile& operator=(const SnapshotFile&) = delete;
    ~SnapshotFile() { close(); }
    explicit operator bool() const { return handle_!=INVALID_HANDLE_VALUE; }
    bool close() {
        if (!*this) return false;
        bool ok=CloseHandle(handle_)!=0;
        handle_=INVALID_HANDLE_VALUE;
        return ok;
    }
    bool rewind() {
        return SetFilePointerEx(handle_,LARGE_INTEGER{},nullptr,FILE_BEGIN)!=0;
    }
    bool has_size(uint64_t length) const {
        LARGE_INTEGER bytes{};
        return GetFileSizeEx(handle_,&bytes) && bytes.QuadPart>=0 && uint64_t(bytes.QuadPart)==length;
    }
    bool read(void* memory,size_t size) {
        auto* p=static_cast<uint8_t*>(memory);
        while (size) {
            DWORD part=DWORD(std::min(size,size_t(32)<<20)), got=0;
            if (!ReadFile(handle_,p,part,&got,nullptr) || got!=part) return false;
            p+=part;
            size-=part;
        }
        return true;
    }
    bool write(const void* memory,size_t size) {
        auto* p=static_cast<const uint8_t*>(memory);
        while (size) {
            DWORD part=DWORD(std::min(size,size_t(32)<<20)), sent=0;
            if (!WriteFile(handle_,p,part,&sent,nullptr) || sent!=part) return false;
            p+=part;
            size-=part;
        }
        return true;
    }

    // PKV3 protects the exact byte stream, including metadata and IDs.
    // Check completed regions while Windows transfers the next region.
    // No GPU operation or buffer reuse can begin until the verifier joins.
    bool payload(uint8_t* p,size_t length,bool writing,uint32_t& crc) {
        auto transfer=[&](size_t off,size_t n) noexcept {
            return writing ? write(p+off,n) : read(p+off,n);
        };
        constexpr size_t chunk=size_t(16)<<20;
        std::atomic<size_t> ready{0};
        std::thread worker;
        if (length>2*chunk) {
            try {
                worker=std::thread([&] {
                    size_t at=0;
                    while (at<length) {
                        ready.wait(at,std::memory_order_acquire);
                        const size_t end=ready.load(std::memory_order_acquire);
                        if (end>length) break; // a failed transfer
                        crc=crc32c(crc,p+at,end-at);
                        at=end;
                    }
                });
            } catch (const std::system_error&) {
                // A single thread still verifies the full file.
            }
        }
        if (!worker.joinable()) {
            if (!transfer(0,length)) return false;
            crc=crc32c(crc,p,length);
            return true;
        }
        bool ok=true;
        for (size_t i=0; i<length && ok; i+=chunk) {
            const size_t n=std::min(chunk,length-i);
            ok=transfer(i,n);
            ready.store(ok ? i+n : SIZE_MAX,std::memory_order_release);
            ready.notify_one();
        }
        worker.join();
        return ok;
    }
};

class KvSnapshotPool {
public:
    size_t max_ram_bytes = 8ULL * 1024 * 1024 * 1024; // default 8 GiB pinned host RAM pool (64 GB system!)
    ModelFileId target_id, draft_id;
    uint32_t section_encoding=0; // zero for ordinary causal prompts
    std::string disk_dir;                             // optional NVMe directory for .pkv persistence

    uint64_t disk_budget = 0; // bytes, zero preserves existing opt-in persistence

    // In a private cache, count peak file bytes even
    // during atomic replacement. Never evict other files to fit a save.
    bool disk_fits(uint64_t incoming,uint64_t& used) const {
        used=0;
        if (!disk_budget) return true;
        WIN32_FIND_DATAA info{};
        HANDLE it=FindFirstFileA((disk_dir+"\\*").c_str(),&info);
        if (it==INVALID_HANDLE_VALUE)
            return GetLastError()==ERROR_FILE_NOT_FOUND && incoming<=disk_budget;
        bool ok=true;
        do {
            if (info.dwFileAttributes&FILE_ATTRIBUTE_DIRECTORY) continue;
            // A force-closed process can leave a staged snapshot behind.
            // Charge its size without guessing which files are safe to erase.
            const char* name=info.cFileName;
            const char* ext=std::strrchr(name, '.');
            if (!ext || (_stricmp(ext, ".pkv") &&
                         (_stricmp(ext, ".tmp") || _strnicmp(name, "pkv", 3)))) continue;
            const uint64_t bytes=(uint64_t(info.nFileSizeHigh)<<32)|info.nFileSizeLow;
            if (bytes>uint64_t(INT64_MAX)-used) { ok=false; break; }
            used+=bytes;
        } while (FindNextFileA(it,&info));
        ok=ok && GetLastError()==ERROR_NO_MORE_FILES;
        FindClose(it);
        return ok && used<=disk_budget && incoming<=disk_budget-used;
    }

    bool allow_disk_save(const KvSnapshot& snap) const {
        if (!disk_budget) return true;
        const uint64_t bytes=sizeof(PkvDiskHeader)+snap.tokens.size()*sizeof(int32_t)+snap.total_bytes;
        uint64_t used=0;
        if (disk_fits(bytes,used)) return true;
        fprintf(stderr,"Perigee could not fit a new %llu-byte snapshot in the cache budget. "
                       "Check --cache-budget-mib and read access to --cache-dir.\n",
                static_cast<unsigned long long>(bytes));
        return false;
    }

    void clear() {
        slots_.clear();
        cur_ram_bytes_ = 0;
    }

    bool has(const std::string& slot) const {
        return slots_.find(slot) != slots_.end();
    }

    const KvSnapshot* find(const std::string& slot) {
        auto it = slots_.find(slot);
        if (it == slots_.end()) return nullptr;
        it->second.last_touch = ++tick_;
        return &it->second;
    }

    const KvSnapshot* exact_retry(const std::vector<int32_t>& ids, int vocab) const {
        const KvSnapshot* best = nullptr;
        for (const auto& entry : slots_) {
            const auto& s = entry.second;
            if (s.turn_logits.size() == (size_t)vocab && s.tokens == ids &&
                (!best || best->last_touch < s.last_touch)) best = &s;
        }
        return best;
    }

    // A snapshot may already have been rolled back once.
    const KvSnapshot* find_best_prefix(const std::vector<int32_t>& prompt_tokens, int window, int max_keep,
                                       bool has_dflash, int& out_shared) {
        const KvSnapshot* best = nullptr;
        int best_at = 0;
        for (auto& kv : slots_) {
            const auto& snap = kv.second;
            if (snap.kv_len <= 0 || snap.tokens.empty()) continue;
            int lim = std::min((int)snap.tokens.size(), max_keep);
            if (has_dflash) lim = std::min(lim, snap.df_kv_len);
            int eq = 0;
            while (eq < lim && snap.tokens[eq] == prompt_tokens[eq]) ++eq;
            if (eq > best_at && (snap.swa_floor == 0 || eq >= snap.swa_floor + window)) {
                best_at = eq;
                best = &snap;
            }
        }
        out_shared = best_at;
        if (best) const_cast<KvSnapshot*>(best)->last_touch = ++tick_;
        return best;
    }

    uint8_t* take_reusable_buf(const std::string& slot, size_t needed) {
        auto it = slots_.find(slot);
        if (it == slots_.end() || !it->second.pinned_buf || it->second.total_bytes != needed) return nullptr;
        uint8_t* buf = it->second.pinned_buf;
        cur_ram_bytes_ -= it->second.ram_bytes();
        it->second.pinned_buf = nullptr;
        it->second.total_bytes = 0;
        slots_.erase(it);
        return buf;
    }

    void put(KvSnapshot&& snap) {
        auto it = slots_.find(snap.slot);
        if (it != slots_.end()) {
            cur_ram_bytes_ -= it->second.ram_bytes();
            slots_.erase(it);
        }
        snap.last_touch = ++tick_;
        size_t need = snap.ram_bytes();
        evict_to_fit(need);
        cur_ram_bytes_ += need;
        std::string key = snap.slot;
        slots_.emplace(std::move(key), std::move(snap));
    }

    bool forget(const std::string& slot) {
        bool removed = false;
        auto it = slots_.find(slot);
        if (it != slots_.end()) {
            cur_ram_bytes_ -= it->second.ram_bytes();
            slots_.erase(it);
            removed = true;
        }
        if (!disk_dir.empty()) {
            std::string path = disk_path(slot);
            if (!path.empty() && std::remove(path.c_str()) == 0) removed = true;
        }
        return removed;
    }

    bool write_disk(const KvSnapshot& snap, int ring_cap, bool has_dflash) const {
        if (disk_dir.empty() || !snap.pinned_buf || !target_id.size || (has_dflash && !draft_id.size))
            return false;
        std::string path = disk_path(snap.slot);
        if (path.empty()) return false;
        // Serialize the final budget check and atomic replacement between
        // budgeted writers in the same folder. A competing save can retry.
        // CREATE_NEW never opens or overwrites an existing user file.
        struct Lease {
            HANDLE h=INVALID_HANDLE_VALUE;
            ~Lease() { if(h!=INVALID_HANDLE_VALUE) CloseHandle(h); }
        } lease;
        if (disk_budget) {
            lease.h=CreateFileA((disk_dir+"\\.perigee-budget.lock").c_str(),
                    GENERIC_WRITE|DELETE,0,nullptr,CREATE_NEW,
                    FILE_ATTRIBUTE_TEMPORARY|FILE_FLAG_DELETE_ON_CLOSE,nullptr);
            if (lease.h==INVALID_HANDLE_VALUE) {
                fprintf(stderr,"Cannot reserve the cache budget. Another save may be in progress.\n");
                return false;
            }
            if (!allow_disk_save(snap)) return false;
        }
        // Replace atomically within the same filesystem. An interrupted
        // or failed save must never truncate the only usable snapshot.
        char temp[MAX_PATH]{};
        if (!GetTempFileNameA(disk_dir.c_str(),"pkv",0,temp)) return false;
        SnapshotFile f(temp,true);
        if (!f) { DeleteFileA(temp); return false; }
        PkvDiskHeader hdr{};
        memcpy(hdr.magic, "PKV3", 4);
        hdr.version = 3;
        hdr.swa_floor = snap.swa_floor;
        hdr.ring_cap = ring_cap;
        hdr.has_dflash = has_dflash;
        hdr.kv_len = snap.kv_len;
        hdr.df_kv_len = snap.df_kv_len;
        hdr.swa_stored = snap.swa_stored;
        hdr.df_swa_stored = snap.df_swa_stored;
        hdr.encoding = snapshot_encoding(snap.full_row_bytes) | section_encoding;
        hdr.full_row_bytes = (uint32_t)snap.full_row_bytes;
        hdr.swa_row_bytes = (uint32_t)snap.swa_row_bytes;
        hdr.n_tokens = (uint32_t)snap.tokens.size();
        hdr.payload_bytes = (uint64_t)snap.total_bytes;
        hdr.target = target_id;
        hdr.draft = draft_id;
        uint32_t checksum=snapshot_header_crc(hdr,snap);
        bool saved=f.write(&hdr,sizeof(hdr)) &&
            f.write(snap.tokens.data(),snap.tokens.size()*sizeof(int32_t)) &&
            f.payload(snap.pinned_buf,snap.total_bytes,true,checksum);
        hdr.checksum=checksum;
        saved=saved && f.rewind() && f.write(&hdr,sizeof(hdr));
        if (f.close() && saved && MoveFileExA(temp,path.c_str(),MOVEFILE_REPLACE_EXISTING)) return true;
        DeleteFileA(temp);
        return false;
    }

    bool load_disk(const std::string& slot, KvSnapshot& out, int ring_cap, int max_ctx,
                   bool has_dflash, int row_bytes, int n_vocab) const {
        if (disk_dir.empty()) return false;
        std::string path = disk_path(slot);
        if (path.empty()) return false;
        SnapshotFile f(path.c_str(),false);
        if (!f) return false;
        PkvDiskHeader hdr{};
        if (!f.read(&hdr,sizeof(hdr)) || memcmp(hdr.magic, "PKV3", 4) != 0 || hdr.version != 3 ||
            !target_id.size || (has_dflash && !draft_id.size) ||
            hdr.target != target_id || hdr.draft != draft_id ||
            hdr.kv_len <= 0 || hdr.kv_len > max_ctx || hdr.n_tokens != (uint32_t)hdr.kv_len ||
            hdr.encoding != (snapshot_encoding(row_bytes) | section_encoding) || hdr.full_row_bytes != (uint32_t)row_bytes ||
            hdr.swa_row_bytes != 256 || hdr.ring_cap != ring_cap ||
            hdr.has_dflash != (uint32_t)has_dflash || hdr.df_kv_len < 0 ||
            hdr.df_kv_len > hdr.kv_len || (!has_dflash && hdr.df_kv_len != 0) ||
            hdr.swa_stored != std::min(hdr.kv_len, ring_cap) ||
            hdr.df_swa_stored != std::min(hdr.df_kv_len, ring_cap) ||
            hdr.swa_floor < std::max(0,hdr.kv_len-ring_cap) ||
            hdr.swa_floor > hdr.kv_len || hdr.payload_bytes > max_ram_bytes) return false;
        // Muse has 13 full and 39 local layers with 2 KV heads.
        // DFlash has 5 local layers with 8 KV heads. Count both K and V.
        uint64_t bytes = 52ULL * hdr.kv_len * hdr.full_row_bytes +
                         (156ULL * hdr.swa_stored + 80ULL * hdr.df_swa_stored) * hdr.swa_row_bytes;
        if (hdr.payload_bytes != bytes || bytes + 4ULL*hdr.n_tokens > max_ram_bytes) return false;
        if (!f.has_size(sizeof(hdr)+4ull*hdr.n_tokens+bytes)) return false;
        out.release();
        out.turn_logits.clear();
        out.swa_floor = hdr.swa_floor;
        out.slot = slot;
        out.kv_len = hdr.kv_len;
        out.df_kv_len = hdr.df_kv_len;
        out.swa_stored = hdr.swa_stored;
        out.df_swa_stored = hdr.df_swa_stored;
        out.full_row_bytes = hdr.full_row_bytes;
        out.swa_row_bytes = hdr.swa_row_bytes;
        out.tokens.resize(hdr.n_tokens);
        if (hdr.n_tokens > 0) {
            if (!f.read(out.tokens.data(),hdr.n_tokens*sizeof(int32_t))) return false;
            for (auto id : out.tokens) if (id < 0 || id >= n_vocab) return false;
        }
        out.total_bytes = (size_t)hdr.payload_bytes;
        if (out.total_bytes > 0) {
            MEMORYSTATUSEX memory{};
            memory.dwLength = sizeof(memory);
            if (!GlobalMemoryStatusEx(&memory) || memory.ullAvailPhys < out.total_bytes + (2ull<<30))
                return false;
            if (hipHostMalloc(&out.pinned_buf, out.total_bytes, hipHostMallocDefault) != hipSuccess) {
                (void)hipGetLastError();
                out.pinned_buf = nullptr;
                out.total_bytes = 0;
                return false;
            }
        }
        uint32_t checksum=snapshot_header_crc(hdr,out);
        return f.payload(out.pinned_buf,out.total_bytes,false,checksum) && checksum==hdr.checksum;
    }

    size_t ram_used_bytes() const { return cur_ram_bytes_; }
    size_t slot_count() const { return slots_.size(); }

    // The desktop client uses short opaque IDs. Bound the reply even
    // for a caller that creates thousands of tiny named snapshots.
    std::vector<std::string> resident_sessions() const {
        std::vector<std::string> names;
        for (const auto& entry : slots_) {
            if (entry.first.size() <= 64) names.push_back(entry.first);
            if (names.size() == 512) break;
        }
        return names;
    }

private:
    std::string disk_path(const std::string& slot) const {
        // Preserve Hypergravity's opaque slot_<hex> filenames. Encode
        // other names losslessly to prevent path and case collisions.
        if (slot.empty() || slot.size()>120) return {};
        const bool device = slot=="con" || slot=="prn" || slot=="aux" || slot=="nul" ||
            (slot.size()==4 && (slot.starts_with("com") || slot.starts_with("lpt")) &&
             slot[3]>='0' && slot[3]<='9');
        std::string safe = slot;
        if (device || slot.find_first_not_of("abcdefghijklmnopqrstuvwxyz0123456789_-")!=std::string::npos) {
            static constexpr char hex[]="0123456789abcdef";
            safe = "~";
            for (unsigned char c : slot) {
                safe.push_back(hex[c>>4]);
                safe.push_back(hex[c&15]);
            }
        }
        return disk_dir + "\\" + safe + ".pkv";
    }

    void evict_to_fit(size_t need) {
        while (cur_ram_bytes_ + need > max_ram_bytes && !slots_.empty()) {
            // Evict the least recently used snapshot.
            auto oldest = slots_.begin();
            for (auto it = slots_.begin(); it != slots_.end(); ++it) {
                if (it->second.last_touch < oldest->second.last_touch) oldest = it;
            }
            cur_ram_bytes_ -= oldest->second.ram_bytes();
            slots_.erase(oldest);
        }
    }

    std::unordered_map<std::string, KvSnapshot> slots_;
    size_t cur_ram_bytes_ = 0;
    uint64_t tick_ = 0;
};

} // namespace perigee
