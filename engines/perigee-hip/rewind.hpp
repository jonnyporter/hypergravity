#pragma once

#include <algorithm>
#include <array>
#include <cstdint>
#include <limits>

namespace perigee {

// Full-attention positions are immutable until a branch overwrites them.
// Only the local attention rings need a copy to resume at an old boundary.
// A frame always belongs to the live token lineage. Trim before *any*
// overwrite, including a shorter request or a restore from the RAM pool.
struct RewindIndex {
    static constexpr int max_slots = 16;
    static constexpr int default_slots = 4;
    static constexpr int min_gap = 2048;
    static constexpr int tail = 1024;
    std::array<int,max_slots> position{};

    void trim(int kept) {
        for (int& p : position) if (p > kept) p = 0;
    }

    int best(int common) const {
        int found = -1;
        for (int i=0; i<max_slots; ++i) {
            int p = position[i];
            if (p && p<=common && (found<0 || p>position[found])) found = i;
        }
        return found;
    }

    // Use existing prefill boundaries only. Preserve one point close to
    // the end for small edits beyond the reach of the live ring.
    static bool wanted(int at, int kept, int total, int chunk, int slots) {
        int count = std::min({slots, max_slots, total/min_gap});
        if (total<2*min_gap || count<=0 || at<=kept || at<min_gap || at>total-tail) return false;
        for (int i=1; i<=count; ++i) {
            int target = i==count ? total-tail : total*i/count;
            if (at<=target && target-at<chunk) return true;
        }
        return false;
    }

    // If a conversation grows gradually, retire the point whose removal
    // adds the least to the sum of squared replay distances. This keeps
    // the older points spread out instead of accumulating near the tail.
    int select(int at, int slots) const {
        int chosen = -1;
        int64_t cost = std::numeric_limits<int64_t>::max();
        for (int i=0; i<std::min(slots,max_slots); ++i) {
            int p = position[i];
            if (!p) return i;
            int before = 0, after = at;
            for (int q : position) {
                if (q < p) before = std::max(before,q);
                if (q > p) after = std::min(after,q);
            }
            int64_t penalty = int64_t(p-before)*(after-p);
            if (penalty < cost) { chosen=i; cost=penalty; }
        }
        return chosen;
    }
};

} // namespace perigee
