//
//  Light.h
//  Hypergravity
//
//  What every shader of the app shares: the one lamp, the colour of glowing gas, and noise
//  that hides the steps of 8 bits. The numbers are explained in docs/plan/depth.md.
//

#ifndef HYPERGRAVITY_LIGHT_H
#define HYPERGRAVITY_LIGHT_H

#include <metal_stdlib>

namespace hg {

using namespace metal;

// MARK: Chance

static inline uint pcg(uint v) {
    uint state = v * 747796405u + 2891336453u;
    uint word = ((state >> ((state >> 28u) + 4u)) ^ state) * 277803737u;
    return (word >> 22u) ^ word;
}

static inline float unitFloat(uint h) {
    return float(h >> 8u) * (1.0 / 16777216.0);
}

static inline float4 hash3(int3 p) {
    uint a = pcg(uint(p.x) + pcg(uint(p.y) + pcg(uint(p.z))));
    uint b = pcg(a);
    uint c = pcg(b);
    uint d = pcg(c);
    return float4(unitFloat(a), unitFloat(b), unitFloat(c), unitFloat(d));
}

/// Up to one step of 8 bits, more often a small part of it. It belongs to the pixel and stands
/// still, so a gradient shows neither bands nor crawling noise.
static inline float dither(float2 pixel) {
    uint a = pcg(uint(int(pixel.x)) + pcg(uint(int(pixel.y))));
    return (unitFloat(a) - unitFloat(pcg(a))) * (1.0 / 255.0);
}

// MARK: The lamp

/// Towards the lamp, the bright side of the disk: x to the right, y down, z to the person.
constant float3 kLamp = float3(-0.62, -0.52, 0.59);

// MARK: Glowing gas

/// The colour of a body that glows at so many kelvin, in linear sRGB with the brightest part at
/// 1 and white at 6500 K. Fitted to Planck's law seen through the CIE 1931 curves. It is off by
/// one part in a hundred at most between 1500 and 40000 K.
static inline float3 glowing(float kelvin) {
    float m = 1000.0 / clamp(kelvin, 1500.0, 40000.0);
    float3 cool = float3(
        1.0,
        1.7143 + m * (-5.7617 + m * (7.8102 - 4.0310 * m)),
        m > 0.5 ? 0.0 : 3.7418 + m * (-28.6968 + m * (88.6715 + m * (-128.875 + 72.9024 * m)))
    );
    float3 hot = float3(
        0.3361 + m * (-0.1097 + 28.3711 * m),
        0.4700 + m * (1.1028 + 15.1459 * m),
        1.0
    );
    return saturate(m > 0.15375 ? cool : hot);
}

} // namespace hg

#endif
