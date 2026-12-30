#pragma once

#include <windows.h>
#include <cstdint>
#include <cstring>
#if defined(_M_X64) && !defined(__HIP_DEVICE_COMPILE__)
#include <nmmintrin.h>
#endif

namespace perigee {

// Incremental Castagnoli CRC for detecting accidental disk corruption.
// Snapshots are local, trusted inputs. This is not authentication.
inline uint32_t crc32c_portable(uint32_t previous, const void* data, size_t count) {
    auto p = static_cast<const uint8_t*>(data);
    uint32_t c = ~previous;
    while (count--) {
        c ^= *p++;
        for (int bit=0; bit<8; ++bit)
            c = (c >> 1) ^ ((0u - (c & 1u)) & 0x82f63b78u);
    }
    return ~c;
}

#if defined(_M_X64) && !defined(__HIP_DEVICE_COMPILE__)
#ifdef __clang__
__attribute__((target("sse4.2")))
#endif
inline uint32_t crc32c_hw(uint32_t previous, const void* data, size_t count) {
    auto p = static_cast<const uint8_t*>(data);
    uint32_t c = ~previous;
    for (; count >= 8; count -= 8, p += 8) {
        uint64_t word;
        std::memcpy(&word,p,8);
        c = (uint32_t)_mm_crc32_u64(c,word);
    }
    while (count--) c = _mm_crc32_u8(c,*p++);
    return ~c;
}
#endif

inline uint32_t crc32c(uint32_t previous, const void* data, size_t count) {
#if defined(_M_X64) && !defined(__HIP_DEVICE_COMPILE__)
    static const bool supported = IsProcessorFeaturePresent(PF_SSE4_2_INSTRUCTIONS_AVAILABLE);
    if (supported) return crc32c_hw(previous,data,count);
#endif
    return crc32c_portable(previous,data,count);
}

} // namespace perigee
