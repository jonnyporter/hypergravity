//
//  BlackHoleShader.metal
//  Hypergravity
//
//  A Schwarzschild black hole, ray traced per pixel. Lengths are in units of the
//  Schwarzschild radius (r_s = 1), so:
//
//      event horizon    r = 1
//      photon sphere    r = 1.5
//      ISCO             r = 3
//      shadow edge      b = 3*sqrt(3)/2 = 2.598   (critical impact parameter)
//
//  Light paths come from integrating   x'' = -1.5 * h^2 * x / r^5   with h = |x cross v|.
//  Substituting u = 1/r turns that into the Binet equation u'' + u = 1.5 * u^2, which is
//  the exact null geodesic equation of the Schwarzschild metric. The arch over the top of
//  the shadow, the thin image underneath it and the higher-order images all fall out of
//  that one line. None of them are drawn separately.
//

#include <metal_stdlib>
#include <SwiftUI/SwiftUI_Metal.h>

using namespace metal;

namespace hg {

constant float kTau = 6.28318530718;
constant float kCriticalImpact = 2.59807621135;

/// Camera distance from the hole, and the radius inside which rays are integrated.
constant float kCameraDistance = 26.0;
constant float kFieldRadius = 16.0;

/// Accretion disk extent. Material thins out quickly inside the ISCO.
constant float kDiskInner = 2.55;
constant float kISCO = 3.0;
constant float kDiskOuter = 11.0;

/// Length of one plasma advection cycle, in the same unit as `phase`. Must match
/// `BlackHoleDynamics.advectionCycle` in Swift.
constant float kAdvectionCycle = 60.0;

// MARK: Hashing and noise

static inline uint pcg(uint v) {
    uint state = v * 747796405u + 2891336453u;
    uint word = ((state >> ((state >> 28u) + 4u)) ^ state) * 277803737u;
    return (word >> 22u) ^ word;
}

static inline float unitFloat(uint h) {
    return float(h >> 8u) * (1.0 / 16777216.0);
}

static inline float hash2(int2 p) {
    return unitFloat(pcg(uint(p.x) + pcg(uint(p.y))));
}

static inline float4 hash3(int3 p) {
    uint a = pcg(uint(p.x) + pcg(uint(p.y) + pcg(uint(p.z))));
    uint b = pcg(a);
    uint c = pcg(b);
    uint d = pcg(c);
    return float4(unitFloat(a), unitFloat(b), unitFloat(c), unitFloat(d));
}

/// Value noise that repeats every `period` cells along x, so it closes around the disk.
static float ringNoise(float2 p, int period) {
    float2 cell = floor(p);
    float2 f = p - cell;
    float2 u = f * f * (3.0 - 2.0 * f);
    int x0 = int(cell.x) % period;
    if (x0 < 0) { x0 += period; }
    int x1 = (x0 + 1 == period) ? 0 : x0 + 1;
    int y0 = int(cell.y);
    float a = hash2(int2(x0, y0));
    float b = hash2(int2(x1, y0));
    float c = hash2(int2(x0, y0 + 1));
    float d = hash2(int2(x1, y0 + 1));
    return mix(mix(a, b, u.x), mix(c, d, u.x), u.y);
}

/// Unwrapped value noise for the backdrop.
static float planeNoise(float2 p) {
    float2 cell = floor(p);
    float2 f = p - cell;
    float2 u = f * f * (3.0 - 2.0 * f);
    int2 i = int2(cell);
    return mix(
        mix(hash2(i), hash2(i + int2(1, 0)), u.x),
        mix(hash2(i + int2(0, 1)), hash2(i + int2(1, 1)), u.x),
        u.y
    );
}

// MARK: Plasma

/// Blackbody chromaticity in linear RGB, brightest channel normalised to 1.
static float3 blackbody(float kelvin) {
    float t = clamp(kelvin, 1000.0, 20000.0) * 0.01;
    float3 c;
    if (t <= 66.0) {
        c.r = 1.0;
        c.g = 0.3901 * log(t) - 0.6318;
        c.b = 0.5432 * log(max(t - 10.0, 0.01)) - 1.1963;
    } else {
        c.r = 1.2929 * pow(t - 60.0, -0.1332);
        c.g = 1.1299 * pow(t - 60.0, -0.0755);
        c.b = 1.0;
    }
    return pow(saturate(c), float3(2.2));
}

/// How much of one octave to use when it is looked at every `apart` units: all of it while it
/// is resolved, fading out before it would turn into stripes.
static inline float resolved(float frequency, float apart) {
    return saturate(1.6 - 2.4 * frequency * apart);
}

/// Multi-octave filaments, much longer along the orbit than across it.
static float filaments(float r, float phi, float seed, int octaves, float apart) {
    float turn = phi / kTau;
    float warp = ringNoise(float2(turn * 8.0, r * 0.9 + seed), 8) - 0.5;
    float y = r + warp * 0.75;

    float sum = 0.50 * (ringNoise(float2(turn * 10.0, y * 1.6 + seed), 10) - 0.5);
    float norm = 0.50;
    if (octaves > 1) {
        float part = resolved(3.7, apart);
        if (part > 0.0) { sum += 0.27 * part * (ringNoise(float2(turn * 22.0, y * 3.7 + seed + 17.0), 22) - 0.5); }
        norm += 0.27;
    }
    if (octaves > 2) {
        float part = resolved(8.1, apart);
        if (part > 0.0) { sum += 0.15 * part * (ringNoise(float2(turn * 46.0, y * 8.1 + seed + 41.0), 46) - 0.5); }
        norm += 0.15;
    }
    if (octaves > 3) {
        float part = resolved(17.0, apart);
        if (part > 0.0) { sum += 0.09 * part * (ringNoise(float2(turn * 90.0, y * 17.0 + seed + 73.0), 90) - 0.5); }
        norm += 0.09;
    }
    return 0.5 + sum / norm;
}

/// Plasma density in the mid-plane, carried around by Keplerian rotation.
///
/// Differential rotation would wind a single noise field up without limit. Two copies are
/// advected over a finite cycle instead, half a cycle apart, and each is re-seeded at the
/// moment its weight reaches zero.
static float plasmaDensity(float r, float phi, float phase, float turbulence, int octaves, float apart) {
    float omega = 0.70710678 / (r * sqrt(r));
    float cycle = phase / kAdvectionCycle;
    float2 stage = float2(cycle, cycle + 0.5);
    float2 local = fract(stage);
    float2 generation = floor(stage);
    generation -= 64.0 * floor(generation / 64.0);

    float w0 = 1.0 - abs(2.0 * local.x - 1.0);
    float w1 = 1.0 - w0;

    float2 shift = omega * (local - 0.5) * kAdvectionCycle;
    float n = 0.0;
    if (w0 > 0.01) {
        n += w0 * filaments(r, phi + shift.x, 3.0 + generation.x * 13.7, octaves, apart);
    }
    if (w1 > 0.01) {
        n += w1 * filaments(r, phi + shift.y, 1009.0 + generation.y * 13.7, octaves, apart);
    }
    // Averaging two fields flattens the contrast, so restore it.
    n = 0.5 + (n - 0.5) / sqrt(w0 * w0 + w1 * w1);

    float strands = smoothstep(0.34, 0.78, n);
    float inner = smoothstep(kDiskInner, kISCO + 0.15, r);
    float outer = 1.0 - smoothstep(5.2, kDiskOuter, r);
    // The outer disk breaks into separate wisps. The inner disk stays nearly solid.
    float solidity = mix(0.42, 0.04, smoothstep(3.2, 8.5, r)) * (1.15 - 0.5 * turbulence);
    return inner * outer * (solidity + (0.8 + 0.7 * turbulence) * strands);
}

// MARK: Background stars

/// One layer of point stars on the celestial sphere. `sigma` is their angular radius.
static float3 starLayer(float3 dir, float cells, float sigma, float keep, float time) {
    float3 cell = floor(dir * cells);
    int3 id = int3(cell);
    float4 h = hash3(id);
    if (h.w > keep) { return float3(0.0); }
    float3 site = cell + 0.3 + 0.4 * h.xyz;
    float len = length(site);
    // Only sites close to the sphere's surface project back into their own cell.
    if (abs(len - cells) > 0.35) { return float3(0.0); }
    float d = length(dir - site / len) / sigma;
    if (d > 3.5) { return float3(0.0); }

    float4 k = hash3(id + int3(191, 47, 83));
    float magnitude = 0.18 + 0.82 * k.x * k.x * k.x;
    float twinkle = 0.88 + 0.12 * sin(time * (0.6 + 1.7 * k.y) + k.z * kTau);
    return blackbody(3600.0 + 8500.0 * k.w) * magnitude * twinkle * exp(-d * d);
}

// MARK: Geodesics

static inline float3 geodesicAcceleration(float3 p, float h2) {
    float r2 = dot(p, p);
    return p * (-1.5 * h2 / (r2 * r2 * sqrt(r2)));
}

} // namespace hg

// MARK: - Black hole

/// SwiftUI `colorEffect`. Returns premultiplied, display-encoded colour. Everything except
/// the shadow is as transparent as it is dark, so the hole sits on whatever is behind it.
///
///  - camera:  elevation above the disk plane, azimuth, roll (radians), half-extent in r_s
///  - plasma:  advection phase, inner-edge temperature (K), exposure, turbulence 0...1
///  - effects: time (s), shockwave age (s, < 0 off), star gain, where the edge starts to fade
///             (0...1 of the half width, above 1 for no fade)
///  - quality: max steps, step scale, noise octaves, pixels per point
[[ stitchable ]] half4 hypergravityBlackHole(
    float2 position,
    half4 currentColor,
    float4 bounds,
    float4 camera,
    float4 plasma,
    float4 effects,
    float4 quality
) {
    using namespace hg;

    float2 size = max(bounds.zw, float2(1.0));
    float halfMin = 0.5 * min(size.x, size.y);
    float2 centered = position - bounds.xy - 0.5 * size;
    float extent = camera.w;

    // Screen position in units of r_s at the hole, y up, and the size of one pixel there.
    float2 screen = float2(centered.x, -centered.y) * (extent / halfMin);
    float pixel = extent / (halfMin * max(quality.w, 1.0));
    float2 p = screen;

    // A gravitational wave passes through: a radial metric ripple with a quadrupole (h+)
    // pattern. It moves the rays themselves, so disk, ring and stars all distort together.
    float crest = 0.0;
    float shockAge = effects.y;
    if (shockAge >= 0.0) {
        float radius = length(p);
        float2 outward = p / max(radius, 1e-3);
        float x = radius - (1.6 + 9.5 * shockAge);
        float envelope = exp(-x * x * 0.8) * exp(-1.9 * shockAge);
        float quadrupole = 0.72 + 0.28 * (outward.x * outward.x - outward.y * outward.y);
        // Amplitude x wavenumber stays below 1, so the image stretches but never folds over.
        p += outward * (0.29 * sin(3.0 * x) * envelope * quadrupole);
        crest = envelope * quadrupole;
    }

    float sr = sin(camera.z), cr = cos(camera.z);
    p = float2(cr * p.x + sr * p.y, -sr * p.x + cr * p.y);

    // Camera frame. At azimuth 0 the camera sits on +z looking toward -z.
    float elevation = clamp(camera.x, -1.4, 1.4);
    float se = sin(elevation), ce = cos(elevation);
    float sa = sin(camera.y), ca = cos(camera.y);
    float3 toCamera = float3(ce * sa, se, ce * ca);
    float3 right = float3(ca, 0.0, -sa);
    float3 up = cross(toCamera, right);

    float3 origin = toCamera * kCameraDistance;
    float3 ray = normalize(right * p.x + up * p.y - origin);
    float along = -dot(origin, ray);
    float3 nearest = origin + ray * along;
    float impact = max(length(nearest), 1e-4);

    float3 light = float3(0.0);
    float3 haze = float3(0.0);
    float transmittance = 1.0;
    float frontTransmittance = 1.0;
    float3 exitDirection = ray;
    bool escaped = true;

    if (impact < kFieldRadius) {
        float chord = sqrt(kFieldRadius * kFieldRadius - impact * impact);
        float3 pos = origin + ray * (along - chord);
        float3 vel = ray;
        float3 momentum = cross(pos, vel);
        float h2 = dot(momentum, momentum);
        float3 acc = geodesicAcceleration(pos, h2);

        int steps = int(quality.x);
        int octaves = int(quality.z);
        float3 hazeColor = blackbody(plasma.y * 0.62);
        escaped = false;

        for (int i = 0; i < steps; ++i) {
            float r = length(pos);
            if (r < 1.02) { break; }
            if (r > kFieldRadius * 1.002 && dot(pos, vel) > 0.0) {
                escaped = true;
                break;
            }

            // Velocity Verlet, with the step growing with distance from the photon sphere.
            float dt = quality.y * max(r - 0.7, 0.4);
            float3 next = pos + vel * dt + acc * (0.5 * dt * dt);
            float3 nextAcc = geodesicAcceleration(next, h2);
            float3 nextVel = vel + (acc + nextAcc) * (0.5 * dt);

            // Clip this step to the disk slab analytically. The integration step can then be
            // much longer than the disk is thick without skipping it or banding. The slab grows
            // thicker outward, and following that slope keeps the rim free of stripes.
            float3 middle = 0.5 * (pos + next);
            float slabRadius = length(middle.xz);
            float height0 = 0.03 + 0.025 * length(pos.xz);
            float height1 = 0.03 + 0.025 * length(next.xz);
            float dy = next.y - pos.y;
            float dh = height1 - height0;
            float lo = 0.0, hi = 1.0;
            for (int face = 0; face < 2; ++face) {
                float sign = face == 0 ? 1.0 : -1.0;
                float start = sign * pos.y - height0;
                float slope = sign * dy - dh;
                if (slope > 1e-5) {
                    hi = min(hi, -start / slope);
                } else if (slope < -1e-5) {
                    lo = max(lo, -start / slope);
                } else if (start > 0.0) {
                    hi = -1.0;
                }
            }

            if (hi > lo && transmittance > 0.01) {
                float3 q = mix(pos, next, 0.5 * (lo + hi));
                float radius = length(q.xz);
                if (radius > kDiskInner && radius < kDiskOuter) {
                    // A long piece crosses many filaments, so it is looked at in a few places.
                    float across = abs(length(next.xz) - length(pos.xz)) * (hi - lo);
                    int samples = clamp(int(ceil(across / 0.2)), 1, 3);
                    float apart = across / float(samples);
                    float density = 0.0;
                    for (int k = 0; k < samples; ++k) {
                        float3 place = mix(pos, next, mix(lo, hi, (float(k) + 0.5) / float(samples)));
                        density += plasmaDensity(
                            length(place.xz), atan2(place.z, place.x), plasma.x, plasma.w, octaves, apart
                        );
                    }
                    density /= float(samples);
                    // The gas thins out toward the faces of the slab. Its mean over this piece
                    // of the ray does not depend on where the steps happen to end.
                    float a = (pos.y + lo * dy) / (height0 + lo * dh);
                    float b = (pos.y + hi * dy) / (height0 + hi * dh);
                    float column = density * 1.3 * saturate(1.0 - (a * a + a * b + b * b) / 3.0)
                        * (hi - lo) * length(next - pos);

                    // Orbital speed seen by a static observer, then the combined Doppler and
                    // gravitational shift for light leaving toward the camera.
                    float beta = sqrt(0.5 / (radius - 1.0));
                    float3 flow = float3(q.z, 0.0, -q.x) * (beta / radius);
                    float towardCamera = -dot(flow, normalize(nextVel));
                    float shift = sqrt(1.0 - beta * beta) / (1.0 - towardCamera)
                        * sqrt(1.0 - 1.0 / radius);

                    float falloff = kISCO / max(radius, kISCO);
                    float kelvin = plasma.y * pow(falloff, 0.75) * shift;
                    // Bolometric beaming goes as shift^4. At this inclination that hides the
                    // receding side completely, so the exponent is softened for display.
                    float radiance = 2.3 * pow(falloff, 1.9) * pow(shift, 2.2);

                    float opacity = 1.0 - exp(-2.6 * column);
                    light += transmittance * opacity * radiance * blackbody(kelvin);
                    transmittance *= 1.0 - opacity;
                }
            }

            // Light scattered by thin gas around the disk, which reads as bloom.
            float glow = exp(-1.5 * abs(middle.y)) * smoothstep(1.8, 3.4, slabRadius)
                * pow(kISCO / max(slabRadius, kISCO), 2.4);
            haze += hazeColor * (transmittance * glow * dt * 0.020);

            if (dot(pos, vel) < 0.0) { frontTransmittance = transmittance; }
            pos = next;
            vel = nextVel;
            acc = nextAcc;
        }
        exitDirection = normalize(vel);
    }

    // Whether a ray is captured depends only on its impact parameter, so the shadow edge can
    // be antialiased exactly instead of depending on how the integration ended.
    float outside = smoothstep(kCriticalImpact - pixel, kCriticalImpact + pixel, impact);
    light += haze * outside;

    // The infinite stack of higher-order images piles up at the critical impact parameter,
    // closer together than any pixel. Resolve that limit in closed form.
    float ringWidth = max(1.05 * pixel, 0.011);
    float ringOffset = (impact - kCriticalImpact - 0.5 * ringWidth) / ringWidth;
    float side = clamp(p.x / kCriticalImpact, -1.0, 1.0) * ce;
    float beaming = pow(1.0 - 0.42 * side, 2.2);
    float ring = 1.9 * exp(-ringOffset * ringOffset)
        + 0.20 * outside * exp(-max(impact - kCriticalImpact, 0.0) / 0.17);
    light += blackbody(plasma.y * 1.12 * (1.0 - 0.3 * side))
        * (ring * beaming * frontTransmittance);

    light *= plasma.z;

    // Lensed stars: look up the sky in the direction the ray actually leaves.
    float starGain = effects.z;
    if (starGain > 0.0 && escaped && transmittance > 0.02) {
        // Bending picked up outside the integrated sphere, so nothing jumps at its boundary.
        float residual = 2.0 / impact;
        if (impact < kFieldRadius) {
            float R = kFieldRadius;
            float X = sqrt(R * R - impact * impact);
            residual -= X * (3.0 * impact * impact + 2.0 * X * X) / (impact * R * R * R);
        }
        float3 sky = normalize(exitDirection - (nearest / impact) * residual);
        // Hold stars about one pixel wide radially. Lensing then stretches them tangentially.
        float sigma = 1.15 * pixel * (1.0 / kCameraDistance + 2.0 / (impact * impact));
        float3 stars = starLayer(sky, 23.0, sigma * 1.25, 0.17, effects.x)
            + 0.6 * starLayer(sky, 47.0, sigma, 0.12, effects.x);
        light += stars * (starGain * transmittance * outside);
    }

    light += blackbody(9000.0) * (0.05 * crest * outside);

    // Filmic shoulder, then display encoding.
    float3 color = pow(1.0 - exp(-1.15 * max(light, float3(0.0))), float3(1.0 / 2.2));

    // Dissolve toward the view's edge so there is never a visible rectangle. Inside a ring the
    // ring is the edge, and the picture runs right up to it.
    float2 edge = abs(centered) / (0.5 * size);
    float aspect = max(size.x, size.y) / min(size.x, size.y);
    float power = aspect > 1.08 ? 4.0 : 2.2;
    float rim = pow(pow(edge.x, power) + pow(edge.y, power), 1.0 / power);
    float fade = effects.w > 1.0 ? 1.0 : 1.0 - smoothstep(effects.w, 1.0, rim);

    float alpha = max(max(color.r, max(color.g, color.b)), 1.0 - outside);
    float grain = (hash2(int2(position * quality.w)) - 0.5) / 255.0;
    color = clamp(color + grain * saturate(alpha * 8.0) * outside, float3(0.0), float3(alpha));
    color *= fade;
    alpha *= fade;

    return half4(half3(color), half(alpha));
}

// MARK: - Deep-space backdrop

/// Opaque and time-independent, so SwiftUI renders it once and reuses the result.
[[ stitchable ]] half4 hypergravityBackdrop(
    float2 position,
    half4 currentColor,
    float4 bounds,
    float pixelsPerPoint
) {
    using namespace hg;

    float2 size = max(bounds.zw, float2(1.0));
    float2 local = position - bounds.xy;
    float2 uv = local / size;

    float3 color = mix(float3(0.019, 0.021, 0.031), float3(0.010, 0.011, 0.018), uv.y);

    // Faint dust, kept low enough that text contrast never depends on where it falls.
    float2 q = local / 210.0;
    float dust = 0.55 * planeNoise(q + 11.0)
        + 0.30 * planeNoise(q * 2.3 + 37.0)
        + 0.15 * planeNoise(q * 5.1 + 71.0);
    color += float3(0.020, 0.022, 0.040) * smoothstep(0.45, 0.85, dust);

    // The limb of something very large, just below the bottom edge.
    float dx = (uv.x - 0.5) * size.x / max(size.y, 1.0);
    float limb = (1.0 - uv.y) + 0.34 * dx * dx;
    color += float3(0.115, 0.066, 0.034) * exp(-limb * 15.0) * 0.55;
    color += float3(0.026, 0.028, 0.060) * exp(-limb * 4.2) * 0.55;

    // Stars: two sizes of grid, thinning out toward the reading area.
    float stars = 0.0;
    float warmth = 0.0;
    for (int layer = 0; layer < 2; ++layer) {
        float pitch = layer == 0 ? 58.0 : 31.0;
        float2 grid = local / pitch;
        int2 cell = int2(floor(grid));
        int2 key = cell + int2(layer * 977 + 13, layer * 431 + 29);
        float presence = hash2(key);
        if (presence > (layer == 0 ? 0.62 : 0.42)) { continue; }
        float2 site = 0.15 + 0.7 * float2(hash2(key + int2(101, 7)), hash2(key + int2(17, 211)));
        float distancePoints = length(fract(grid) - site) * pitch;
        float magnitude = hash2(key + int2(53, 149));
        float radius = max(0.42, 0.62 / max(pixelsPerPoint, 1.0)) * (0.8 + 0.5 * magnitude);
        float level = (layer == 0 ? 0.46 : 0.24) * (0.25 + 0.75 * magnitude * magnitude);
        float star = level * exp(-(distancePoints * distancePoints) / (radius * radius));
        stars += star;
        warmth += star * hash2(key + int2(307, 61));
    }
    stars *= mix(1.0, 0.45, smoothstep(0.05, 0.55, uv.y));
    color += stars * mix(float3(0.86, 0.92, 1.0), float3(1.0, 0.90, 0.78), saturate(warmth * 3.0));

    color += (hash2(int2(position * pixelsPerPoint)) - 0.5) / 255.0;
    return half4(half3(saturate(color)), 1.0h);
}
