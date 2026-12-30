#pragma once

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <queue>
#include <vector>

namespace perigee {

// One 16-row wave-matrix tile. Slot 0 is the user's last known token.
// Every other slot names an alternative successor of an earlier slot.
struct TreeLayout {
    int32_t depth[16]{};
    uint32_t visible[16]{};
};
struct TreePath {
    int32_t slot[16]{};
};
struct DraftScores {
    int32_t words[15][16];
    float scores[15][16][16]; // [depth-1][predecessor rank][candidate rank]
};

// Shared Gumbel-max draws. Each candidate uses the same noise whenever
// its output index and vocabulary ID match. Tree slots have no role in
// the random stream. A draft's weights influence the proposal only.
#if defined(__HIPCC__) || defined(__HIP__)
__host__ __device__
#endif
inline float token_gumbel(uint64_t seed,uint64_t position,int32_t id) {
    uint64_t x=seed + (position+1)*0x9E3779B97F4A7C15ULL
                    + (uint64_t(uint32_t(id))+1)*0xD1B54A32D192ED03ULL;
    x=(x^(x>>30))*0xBF58476D1CE4E5B9ULL;
    x=(x^(x>>27))*0x94D049BB133111EBULL;
    x^=x>>31;
    // Both endpoints stay strictly inside (0,1), including after rounding.
    float u=(float(x>>41)+.5f)*0x1p-23f;
    return -logf(-logf(u));
}

struct DraftTree {
    TreeLayout layout{};
    int parent[16]{};
    int rank[16]{};

    // A node's estimated payoff is its probability of being reached.
    // Best-first expansion maximizes the sum over a fixed tile budget.
    // Guesses affect throughput only. Every edge still requires a match
    // against the target evaluated with precisely its ancestor history.
    void build(const DraftScores& scores, int places, int budget, float cutoff,
               float temperature, int eos, int eot, std::vector<int32_t>& tokens,
               float noise=0,uint64_t seed=0,uint64_t position=0) {
        struct Edge {
            double mass;
            int from, id;
            bool operator<(const Edge& rhs) const {
                if (mass != rhs.mass) return mass < rhs.mass;
                if (from != rhs.from) return from > rhs.from;
                return id > rhs.id;
            }
        };
        std::priority_queue<Edge> queue;
        auto expand = [&](int from, double mass) {
            const int t = layout.depth[from];
            if (t >= places) return;
            const float* row = scores.scores[t][rank[from]];
            float perturbed[16];
            if (noise>0) {
                for(int i=0;i<16;++i)
                    perturbed[i]=row[i]+noise*token_gumbel(seed,position+t,scores.words[t][i]);
                row=perturbed;
            }
            const float top = *std::max_element(row, row + 16);
            double probability[16], sum = 0, norm = 0;
            for (int i = 0; i < 16; ++i) {
                const double x = double(row[i]) - top;
                norm += std::exp(x);
                sum += probability[i] = std::exp(x / temperature);
            }
            if (!(norm > 0) || cutoff * norm > 1.0) return;
            for (int i = 0; i < 16; ++i)
                if (probability[i] > 0) queue.push({mass * probability[i] / sum, from, i});
        };
        tokens.clear();
        layout = {};
        for (auto& mask : layout.visible) mask = 1;
        expand(0, 1.0);
        while (!queue.empty() && (int)tokens.size() < std::min(15, budget)) {
            const Edge e = queue.top();
            queue.pop();
            const int slot = (int)tokens.size() + 1;
            parent[slot] = e.from;
            rank[slot] = e.id;
            const int depth = layout.depth[slot] = layout.depth[e.from] + 1;
            layout.visible[slot] = layout.visible[e.from] | (1u << slot);
            const int32_t token = scores.words[depth - 1][e.id];
            tokens.push_back(token);
            if (token != eos && token != eot) expand(slot, e.mass);
        }
    }

    int child(int from, int32_t target, const std::vector<int32_t>& tokens) const {
        for (int s = from + 1; s <= (int)tokens.size(); ++s)
            if (parent[s] == from && tokens[s-1] == target) return s;
        return -1;
    }
};

} // namespace perigee
