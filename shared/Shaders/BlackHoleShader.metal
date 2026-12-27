//
//  BlackHoleShader.metal
//  Hypergravity
//
//  A Schwarzschild black hole with a disk of glowing gas, traced for every pixel. Lengths are
//  in Schwarzschild radii (r_s = 1), so:
//
//      event horizon          r = 1
//      photon sphere          r = 1.5
//      innermost stable orbit r = 3
//      edge of the shadow     b = 3 sqrt(3) / 2 = 2.598   (critical impact parameter)
//
//  A ray stays in one plane through the hole. With u = 1/r and the angle around the hole as its
//  clock it obeys u'' = 1.5 u^2 - u, which is exact in this metric. The angles at which that
//  plane meets the disk are known beforehand, so the ray goes there in a few long steps. What
//  one sees of the disk in front, over the top and from below, the thin ring, the bent sky and
//  the small body that circles the hole all follow from that one line. None is drawn separately.
//
//  Gas on a circular orbit is seen shifted by g = sqrt(1 - 1.5/r) / (1 - W l), W its angular
//  speed and l the angular momentum of the ray about the axis of the disk. A glowing body of
//  temperature T then looks like one of temperature g T, in colour and in brightness.
//  tests/Tests/SharedTests/BlackHoleLightTests.swift proves the numbers in this file.
//

#include <metal_stdlib>
#include <SwiftUI/SwiftUI_Metal.h>
#include "Light.h"

using namespace metal;

namespace hg {

constant float kCriticalImpact = 2.59807621135;
constant float kISCO = 3.0;

/// How far away the camera stands. Its nearness gives the disk its perspective.
constant float kCameraDistance = 26.0;

/// The gas thins out between these radii.
constant float kDiskInner = 2.55;
constant float kDiskOuter = 9.8;
/// Half the thickness of the disk over its radius.
constant float kOpening = 0.045;

/// How long one pattern of the gas lives, in the same unit as `phase`. Must match
/// `BlackHoleWorld.advectionCycle` in Swift.
constant float kAdvectionCycle = 60.0;

/// The table of `DiskGas` in Swift: so many places around the orbit, and so many across it.
constant int kAround = 128;
constant int kAcross = 256;

// MARK: Paths of light

/// A ray at some angle around the hole, counted from the camera: u, du/db, u' and du'/db. The
/// second and fourth say how far apart the rays of neighbouring pixels are.
struct Ray {
    float4 path;
    float angle;
    /// It fell in, or left for the sky.
    bool isLost;
};

/// x: how u is pulled, y: how its change with the impact parameter is.
static inline float2 pull(float2 u) {
    return float2(u.x * (1.5 * u.x - 1.0), (3.0 * u.x - 1.0) * u.y);
}

/// On to another angle, by Nystroem's rule of fourth order.
static inline void follow(thread Ray &ray, float to, int steps) {
    float h = (to - ray.angle) / float(steps);
    for (int i = 0; i < steps && !ray.isLost; ++i) {
        float2 u = ray.path.xy, v = ray.path.zw;
        float2 a = pull(u);
        float2 b = pull(u + h * (0.5 * v + 0.125 * h * a));
        float2 c = pull(u + h * (v + 0.5 * h * b));
        ray.path = float4(u + h * (v + h / 6.0 * (a + 2.0 * b)), v + h / 6.0 * (a + 4.0 * b + c));
        ray.isLost = ray.path.x <= 0.0 || ray.path.x >= 1.0;
    }
    ray.angle = to;
}

/// The higher images of the disk pile up at the edge of the shadow. For large angles a radius
/// lies where (b / critical - 1) e^angle has this value.
static inline float rung(float u) {
    return 14.5 + u * (-35.0 + 23.0 * u);
}

/// The disk over `rung` is a trapezoid. This is its mean over a pixel, so a ring thinner than a
/// pixel neither breaks up nor gets thicker than it is.
static inline float ringBand(float x, float wide) {
    const float4 corners = float4(4.7, 5.9, 7.6, 11.2);
    const float4 slopes = float4(1.0 / 1.2, -1.0 / 1.2, -1.0 / 3.6, 1.0 / 3.6);
    float w = max(wide, 0.3);
    float4 a = max(x + w - corners, 0.0), b = max(x - corners, 0.0), c = max(x - w - corners, 0.0);
    return saturate(dot(slopes, a * a * a - 2.0 * b * b * b + c * c * c) / (6.0 * w * w));
}

// MARK: Gas

/// Four sizes of turbulence at one place, each a normal distribution of width 1.
static inline float4 gasAt(device const uchar4 *gas, float2 at) {
    float2 q = at * float2(kAround, kAcross) - 0.5;
    float2 cell = floor(q);
    float2 f = q - cell;
    int2 i = int2(cell);
    int x0 = i.x & (kAround - 1), x1 = (i.x + 1) & (kAround - 1);
    int y0 = (i.y & (kAcross - 1)) * kAround, y1 = ((i.y + 1) & (kAcross - 1)) * kAround;
    float4 top = mix(float4(gas[y0 + x0]), float4(gas[y0 + x1]), f.x);
    float4 low = mix(float4(gas[y1 + x0]), float4(gas[y1 + x1]), f.x);
    return (mix(top, low, f.y) - 127.5) * (1.0 / 42.5);
}

/// The inner gas overtakes the outer, which winds every pattern up without limit. So two of
/// them are carried along for one cycle each, half a cycle apart, and each is exchanged for a
/// new one at the moment it cannot be seen.
struct Winding {
    float2 weight, age, seed;
};

static inline Winding windingAt(float phase) {
    float cycle = phase / kAdvectionCycle;
    float2 stage = float2(cycle, cycle + 0.5);
    float2 local = fract(stage);
    float w = 1.0 - abs(2.0 * local.x - 1.0);
    Winding now;
    now.weight = float2(w, 1.0 - w) / sqrt(w * w + (1.0 - w) * (1.0 - w));
    now.age = local * kAdvectionCycle;
    now.seed = floor(stage);
    return now;
}

/// How dense the gas is, as the logarithm: turbulence faster than sound is spread that way.
/// `foot` is the size of a pixel there, across the orbit and around it. A size that a pixel
/// cannot show fades out before it could flicker.
static inline float turbulence(
    device const uchar4 *gas, float r, float azimuth, Winding now, float2 foot, float2 layer, float4 strength
) {
    const float4 rings = float4(3.0, 12.0, 30.0, 66.0), turns = float4(2.5, 5.0, 10.0, 19.0);
    float omega = 0.70710678 / (r * sqrt(r));
    float depth = log(r) * 0.625;
    float4 across = rings * (foot.x * 0.625 / r);
    float sum = 0.0;
    for (int i = 0; i < 2; ++i) {
        float carried = now.age[i] * omega;
        float2 at = float2((azimuth - carried) / (2.0 * M_PI_F), depth)
            + layer + now.seed[i] * float2(0.3819, 0.2360) + float(i) * float2(0.5, 0.147);
        float4 around = turns * ((foot.y + 1.5 * carried * foot.x / r) / (2.0 * M_PI_F));
        float4 shown = saturate(1.5 - 3.6 * max(around, across));
        sum += now.weight[i] * dot(strength * shown, gasAt(gas, at));
    }
    return sum;
}

// MARK: Sky

/// How far a ray from far away is bent, and how that changes with the impact parameter. Right
/// at both ends, close to the hole and far away, and off by less than 0.002 between them.
static inline float2 bending(float b) {
    float x = kCriticalImpact / b;
    float gap = max(1.0 - x, 1e-6);
    return float2(
        -log(gap) - x * (0.2302 + x * (0.0637 + x * (0.0292 + x * 0.0771))),
        (1.0 / gap - 0.2302 - x * (0.1274 + x * (0.0876 + x * 0.3084))) * (-x / b)
    );
}

/// Stars in one grid of cells around the sky. Each is a tiny disk, so where the bent light magnifies the sky it is drawn out
/// into an arc, and as bright as before in every part of it.
///
///  - point: how much sky a point on the display covers where nothing is bent
///  - share: so many of the cells have a star
static inline float3 starsAt(
    float3 sky, float3 outward, float3 around, float2 foot, float cells, float width, float point, float share
) {
    float3 size = abs(sky);
    int axis = size.x > size.y ? (size.x > size.z ? 0 : 2) : (size.y > size.z ? 1 : 2);
    float side = sky[axis] > 0.0 ? 1.0 : -1.0;
    float2 face = (axis == 0 ? sky.yz : axis == 1 ? sky.xz : sky.xy) / size[axis] * cells;
    float2 cell = floor(face);
    float4 h = hash3(int3(int2(cell), axis * 2 + (side > 0.0 ? 1 : 0) + int(cells) * 16));
    if (h.w > share) { return float3(0.0); }
    float2 at = (cell + 0.2 + 0.6 * h.xy) / cells;
    float3 star = normalize(axis == 0 ? float3(side, at) : axis == 1 ? float3(at.x, side, at.y) : float3(at, side));
    float3 away = star - sky;
    // Many faint ones for each bright one, and a bright one is larger.
    float brightness = 0.05 + 0.95 * pow(h.w / share, 9.0);
    float own = (0.010 + 0.022 * sqrt(brightness)) / cells;
    float2 wide = foot * foot * (width * width) + own * own;
    float2 off = float2(dot(away, outward), dot(away, around));
    float apart = dot(off * off, 1.0 / wide);
    if (apart > 9.0) { return float3(0.0); }
    float peak = min((own * own + point * point) / sqrt(wide.x * wide.y), 3.0);
    return glowing(3400.0 + 9000.0 * h.z * h.z) * (brightness * peak * exp(-apart));
}

// MARK: Stars that were caught

/// The light of the stars that go round the hole, see `HoleSwarm`: each is one line of light or a few, seen through a point of
/// a certain size. The picture is divided into tiles, and each names the pieces that can be seen in it.
///
///  - p:       the place in r_s, before the roll of the camera
///  - at:      the same place, 0...1 of the picture
///  - through: how much light the disk lets through here
static inline float3 threads(float2 p, float2 at, float through, device const void *swarm) {
    const int columns = 32, rows = 20, places = 40;
    int2 tile = clamp(int2(at * float2(columns, rows)), int2(0), int2(columns - 1, rows - 1));
    device const uchar *named = static_cast<device const uchar *>(swarm) + (tile.y * columns + tile.x) * places;
    device const packed_float4 *pieces = reinterpret_cast<device const packed_float4 *>(
        static_cast<device const uchar *>(swarm) + columns * rows * places
    );
    float3 light = float3(0.0);
    for (int i = 0; i < places && named[i] > 0; ++i) {
        int first = 3 * (named[i] - 1);
        float4 ends = pieces[first], own = pieces[first + 1], place = pieces[first + 2];
        float2 along = ends.zw - ends.xy, away = p - ends.xy;
        float length = max(metal::length(along), 1e-4);
        along /= length;
        float side = dot(away, float2(-along.y, along.x)) / place.z, ahead = dot(away, along) / place.z, whole = length / place.z;
        float room = 3.0 * max(place.w / place.z, 1.0), middle = ahead - 0.5 * whole;
        if (abs(side) > 3.0 || abs(middle) > 0.5 * whole + room) { continue; }
        // A star is an ellipse. Of a thread, two pieces that touch give one line without a joint.
        float part = place.w > 0.0 ? exp(-middle * middle * (place.z * place.z) / (place.w * place.w))
            : 0.5 * (tanh(1.2 * clamp(whole - ahead, -5.0, 5.0)) + tanh(1.2 * clamp(ahead, -5.0, 5.0)));
        float on = saturate(ahead / whole), covered = mix(place.x, place.y, on);
        light += glowing(mix(own.z, own.w, on)) * (mix(own.x, own.y, on) * part * exp(-side * side) * mix(1.0, through, covered));
    }
    return light;
}

// MARK: The small body

/// What a ray meets besides the disk: at which angle, its light, and how much it hides.
struct Meeting {
    float angle;
    float3 light;
    float cover;
};

constant float kNever = 1e9;

/// The light of the small body or of its path, seen where they come towards us (`shift` above 1)
/// or leave: hotter and brighter, or cooler and redder. `age` cools what it left behind.
static inline float3 emberLight(float3 colour, float shift, float age) {
    float3 hotter = glowing(2600.0 * shift * age) / glowing(2600.0);
    return colour * float3(1.0, hotter.g, min(hotter.g, hotter.b)) * (shift * sqrt(shift));
}

/// The same light where there is little of it. A dark orange would look red, so it has more of
/// the colour that thin glowing gas has.
static inline float3 faintLight(float3 colour, float shift, float age) {
    float3 gas = glowing(2700.0 * shift * age) * (max(colour.r, max(colour.g, colour.b)) * shift * sqrt(shift));
    return mix(emberLight(colour, shift, age), gas, 0.6);
}

/// A rough look ahead: most rays pass nowhere near, and need no more than this.
static inline bool isNear(Ray ray, float to, float distance, float within) {
    follow(ray, to, 4);
    float lean = ray.path.z / ray.path.x;
    return !ray.isLost && abs(1.0 / ray.path.x - distance) < within * sqrt(1.0 + lean * lean);
}

/// A small sphere on a circular orbit. It glows by itself, and the disk lights the side that is
/// turned to the hole. Along its path it leaves a little light that cools behind it. Both are
/// looked up where this ray really passes them. So behind the hole the body becomes an arc over
/// the top and a second one below, and a ring in the moment it stands exactly there.
///
///  - body:   towards it (x right, y up, z to the camera), and its distance, 0 for none
///  - orbit:  the axis of its orbit, and its radius
///  - colour: its light, and how bright the line of its orbit is
///  - lit:    how much of its way stays lit behind it, in radians
static inline void meetBody(
    Ray start, float b, float2 way, float pixel, float4 body, float4 orbit, float4 colour, float lit, thread Meeting *found
) {
    float3 turn = float3(-way.y, way.x, 0.0);
    float spin = dot(orbit.xyz, turn);
    float distance = body.w, radius = orbit.w;
    // Compared with the body as it passes in front of us, so the colour there is the app's own.
    float shift = 1.0 / (1.0 + 0.70710678 / (distance * sqrt(distance)) * b * spin);
    float solid = 0.0;

    float sine = dot(body.xyz, turn);
    float off = distance * sine;
    float to = atan2(dot(body.xy, way), body.z);
    bool isOther = to < 0.0;
    if (abs(off) < 6.0 * radius && (isOther ? b > kCriticalImpact && b < 4.8 : isNear(start, to, distance, 7.5 * radius))) {
        Ray ray = start;
        to += isOther ? 2.0 * M_PI_F : 0.0;
        follow(ray, to, isOther ? 18 : 10);
        if (!ray.isLost) {
            float u = ray.path.x, lean = -ray.path.z / u;
            float across = 1.0 / sqrt(1.0 + lean * lean), outward = lean * across;
            float aside = (1.0 / u - distance * sqrt(1.0 - sine * sine)) * across;
            float2 foot = pixel * float2(abs(ray.path.y) / (u * u) * across, distance * abs(sin(to)) / b);
            float away = sqrt(aside * aside + off * off);
            float slope = length(float2(aside * foot.x, off * foot.y)) / max(away, 1e-4);
            solid = saturate(0.5 + (radius - away) / max(slope, 1e-4)) * saturate(2.0 * radius / foot.x);
            float face = sqrt(max(1.0 - away * away / (radius * radius), 0.0));
            float day = saturate(0.25 + 0.75 * (face * outward - clamp(aside / radius, -1.0, 1.0) * across));
            float far = away / radius;
            float glow = 0.035 * pow(saturate(1.0 - far / 6.0), 5.0);
            // Its edge has the app's colour. The middle is hotter, the lit side the hottest.
            float3 edge = emberLight(colour.rgb, shift, 1.0);
            float3 core = glowing(2800.0 * sqrt(shift)) * (shift * (1.5 * face * face * face + 2.4 * day * day));
            found[0] = { to, mix(faintLight(colour.rgb, shift, 1.0) * glow, edge * (0.42 + 0.45 * face) + core, solid), solid };
        }
    }

    float above = orbit.z < 0.0 ? -1.0 : 1.0;
    float rise = max(abs(orbit.z), 1e-3), along = dot(orbit.xy, way);
    float first = atan2(rise, -above * along);
    Ray ray = start;
    bool isFirst = isNear(start, first, distance, 1.0 + 0.3 / (rise + 0.05));
    bool isSecond = b > kCriticalImpact && b < 4.8;
    for (int image = isFirst || isSecond ? 0 : 2; image < (isSecond ? 2 : 1); ++image) {
        follow(ray, first + float(image) * M_PI_F, image == 0 ? 8 : 10);
        if (ray.isLost) { break; }
        float u = ray.path.x, v = ray.path.z;
        float sa = sin(ray.angle), ca = cos(ray.angle);
        float3 here = float3(sa * way, ca);
        float behind = atan2(dot(orbit.xyz, cross(here, body.xyz)), dot(here, body.xyz));
        behind += behind < 0.0 ? 2.0 * M_PI_F : 0.0;
        float through = dot(orbit.xyz, float3(ca * way, -sa));
        float flat = abs(through) / sqrt(through * through + v * v / (u * u) + 1e-6);
        float2 spread = float2(ray.path.y, v * rise * spin / ((rise * rise + along * along) * b)) * (pixel / (u * u));
        float foot = length(spread) * flat;
        float miss = (1.0 / u - distance) * flat;
        float done = lit > 0.0 ? 1.0 - smoothstep(lit - 0.04, lit, behind) : 0.0;
        float width = 0.010 + 0.030 * done + 0.50 * radius * exp(-behind / 0.30);
        float wide = width * width + 0.35 * foot * foot;
        float shape = width / sqrt(wide) * exp(-miss * miss / wide);
        float3 light = faintLight(colour.rgb, shift, 0.75 + 0.25 * exp(-behind / 0.35)) * (colour.w + 0.16 * done + 0.50 * exp(-behind / 0.26));
        found[1 + image] = { ray.angle, light * (shape * (1.0 - solid)), 0.0 };
    }
}


// MARK: - Black hole

/// SwiftUI `colorEffect`. Returns premultiplied colour, encoded for the display. Everything
/// except the shadow is as transparent as it is dark, so the hole sits on whatever is behind it.
///
///  - camera:  elevation above the disk, azimuth, roll (radians), half the view in r_s
///  - plasma:  advection phase, temperature at the inner edge (K), exposure, roughness of the gas
///  - effects: how strong the glare is, age of a wave (s, < 0 for none), how bright the stars are,
///             where the edge starts to fade (0...1 of the half width, above 1 for a round view)
///  - quality: layers through the disk, where the edge has faded out, how much of the small
///             body's way stays lit (radians), pixels per point
///  - body, orbit, colour: the small body, see `meetBody`
///  - table:   the turbulence, made once by `DiskGas`
///  - sky:     how many times as wide and as high as the hole the picture is, how far the sky has turned (radians), and how
///             many of its stars there are. All zero for a hole that ends with its own square
///  - swarm:   the stars that go round it, see `threads`
static inline half4 holeAt(
    float2 position,
    float4 bounds,
    float4 camera,
    float4 plasma,
    float4 effects,
    float4 quality,
    float4 body,
    float4 orbit,
    float4 colour,
    device const void *table,
    float4 sky,
    device const void *swarm
) {
    bool isWide = sky.x > 0.0;
    float2 whole = max(bounds.zw, float2(1.0));
    float2 size = isWide ? whole / sky.xy : whole;
    float halfMin = 0.5 * min(size.x, size.y);
    float2 centered = position - bounds.xy - 0.5 * whole;
    bool isRound = effects.w > 1.0;
    // The sky gets lost towards the outside, so it ends nowhere. Below the hole that is sooner, because words stand there.
    float2 out = centered / (0.5 * whole);
    float open = isWide ? 1.0 - smoothstep(0.30, 1.0, length(float2(out.x, out.y * (out.y > 0.0 ? 1.4 : 1.0)))) : 0.0;
    if (isWide && open <= 0.0) { return half4(0.0h); }

    // Free standing, it dissolves toward the edge of the view, so there is never a rectangle.
    float2 edge = abs(centered) / (0.5 * size);
    float rim = isRound ? length(edge) : pow(pow(edge.x, 2.2) + pow(edge.y, 2.2), 1.0 / 2.2);
    if (!isWide && rim >= (isRound ? 1.0 + 1.5 / halfMin : 1.0)) { return half4(0.0h); }

    float fade = isRound ? 1.0 : 1.0 - smoothstep(effects.w, quality.y, rim);

    // The place on the screen in r_s at the hole, y up, and the size of a pixel there.
    float extent = camera.w;
    float2 p = float2(centered.x, -centered.y) * (extent / halfMin);
    float pixel = extent / (halfMin * max(quality.w, 1.0));

    // A gravitational wave runs outward. It moves the rays themselves, so the disk, the ring and
    // the stars are stretched together: more along one axis than along the other, and each swing
    // has a fifth of the one before, as after two holes have merged.
    if (effects.y >= 0.0) {
        float reach = length(p);
        float2 outward = p / max(reach, 1e-3);
        float front = 1.2 + 17.0 * effects.y;
        float behind = (front - reach) / 3.4;
        if (behind > 0.0) {
            float swing = sin(2.0 * M_PI_F * behind) * exp(-1.5 * behind) * smoothstep(0.0, 0.3, behind);
            float lean = 0.72 + 0.28 * (outward.x * outward.x - outward.y * outward.y);
            // Amplitude times wave number stays below 1, so the picture never folds over.
            p += outward * (0.42 * swing * lean / (1.0 + 0.07 * front));
        }
    }

    float2 flat = p;
    float sr = sin(camera.z), cr = cos(camera.z);
    p = float2(cr * p.x + sr * p.y, -sr * p.x + cr * p.y);

    // The ray through this pixel stays in the plane of the hole, the camera and `way`.
    float reach = max(length(p), 1e-4);
    float2 way = p / reach;
    float b = reach * kCameraDistance / sqrt(kCameraDistance * kCameraDistance + reach * reach);
    float outside = smoothstep(kCriticalImpact - pixel, kCriticalImpact + pixel, b);

    float elevation = clamp(camera.x, -1.4, 1.4);
    float se = sin(elevation), ce = cos(elevation);
    float above = se < 0.0 ? -1.0 : 1.0;
    float rise = max(abs(se), 1e-3);
    // How steeply that plane stands on the disk, the angle at which they first meet, and where
    // on the disk that is.
    float steep2 = rise * rise + ce * ce * way.y * way.y, steep = sqrt(steep2);
    float first = atan2(rise, -above * ce * way.y);
    float azimuth = atan2(above * way.y, rise * way.x) + camera.y;
    // The angular momentum of the light about the axis of the disk.
    float momentum = -b * ce * way.x;

    device const uchar4 *gas = static_cast<device const uchar4 *>(table);
    Winding now = windingAt(plasma.x);
    float4 strength = plasma.w * float4(0.80, 0.50, 0.42, 0.34);

    float u0 = 1.0 / kCameraDistance;
    float v0 = sqrt(max(1.0 / (b * b) - u0 * u0 + u0 * u0 * u0, 1e-6));
    Ray ray = { float4(u0, 0.0, v0, -1.0 / (b * b * b * v0)), 0.0, false };

    Meeting found[3] = { { kNever, float3(0.0), 0.0 }, { kNever, float3(0.0), 0.0 }, { kNever, float3(0.0), 0.0 } };
    bool hasBody = body.w > 0.0 && b < body.w + 2.5;
    if (hasBody) { meetBody(ray, b, way, pixel, body, orbit, colour, quality.z, found); }

    // The light of the disk, that of the small body, and what still shines through them.
    float3 light = float3(0.0), ember = float3(0.0);
    float through = 1.0, hidden = 0.0;

    // Nothing of the disk is left out there, and no light that passes so far away comes near it.
    int images = fade > 0.0 && b < 11.5 ? 3 : 0;
    for (int image = 0; image < images; ++image) {
        float to = first + float(image) * M_PI_F;
        for (int i = 0; hasBody && i < 3; ++i) {
            if (found[i].angle >= to) { continue; }
            ember += through * found[i].light;
            hidden += through * found[i].cover;
            through *= 1.0 - found[i].cover;
            found[i].angle = kNever;
        }
        // Close to the shadow the images are thin and known in closed form.
        float known = image == 0 ? 0.0 : smoothstep(4.6, 5.2, to);
        float x = 0.0, wide = 0.0;
        if (known > 0.0) {
            if (abs(b - kCriticalImpact) > 0.30 + 2.0 * pixel) { break; }
            float grows = exp(to) / kCriticalImpact;
            x = (b - kCriticalImpact) * grows;
            wide = 1.2 * pixel * grows;
        }
        if (known < 1.0 && !ray.isLost) {
            if (image > 0 && (b > 7.0 || b < kCriticalImpact)) { break; }
            follow(ray, to, image == 0 ? 8 : 10);
        }
        if (ray.isLost && known == 0.0) { break; }

        float u = ray.isLost ? 0.2 : ray.path.x, v = ray.path.z;
        // One pixel on the disk: across the orbits and around them.
        float spreadB = ray.path.y * pixel / (u * u);
        float spreadA = v * (rise * ce * way.x / steep2) * pixel / (b * u * u);
        float2 foot = float2(sqrt(spreadB * spreadB + spreadA * spreadA), rise / steep2 * pixel / b);

        // How much of this image is too thin for its threads to be seen.
        float blurred = 0.0;
        if (image > 0) {
            float own = ray.isLost ? x : rung(u);
            x = mix(own, x, known);
            wide = mix(ray.isLost ? wide : 1.2 * abs(46.0 * u - 35.0) * u * u * foot.x, wide, known);
            float cover = ringBand(x, wide);
            blurred = max(known, smoothstep(0.35, 1.2, foot.x));
            if (blurred >= 1.0 && cover < 0.002) { continue; }
            if (blurred > 0.0) {
                // Its mean light, because a pixel holds many orbits.
                float at = clamp((35.0 - sqrt(max(1225.0 - 92.0 * (14.5 - x), 0.0))) / 46.0, 0.10, 0.33);
                at = mix(at, 0.21, saturate(wide / 3.0));
                float shift = sqrt(1.0 - 1.5 * at) / (1.0 - 0.70710678 * at * sqrt(at) * momentum);
                float heat = pow(min(kISCO * at, 1.0), 0.75) * shift;
                cover *= blurred;
                light += through * cover * heat * heat * glowing(plasma.y * heat);
                through *= 1.0 - cover;
                if (blurred >= 1.0) { continue; }
            }
        }

        // Through the disk in layers, from the near face to the far one. Each lies at a fixed
        // part of its height, so its threads stay sharp however flat one looks along it.
        int layers = image == 0 ? int(quality.x) : 3;
        float half0 = min(kOpening / steep, 0.97);
        float bend = 1.5 * u * u;
        float before = through;
        for (int k = 0; k < layers && through > 0.01; ++k) {
            float height = 1.0 - (2.0 * float(k) + 1.0) / float(layers);
            float sd = -height * half0, cd = sqrt(1.0 - sd * sd);
            // The ray near the disk, right to the second order in the curvature.
            float at = bend + (u - bend) * cd + v * sd;
            if (at <= 0.09 || at >= 0.44) { continue; }
            float slope = (v * cd - (u - bend) * sd) / at;
            float r = 1.0 / at;
            float side = azimuth + float(image) * M_PI_F + atan2(ce * way.x * sd, cd);
            float layer = 0.5 + 0.5 * above * height;
            float rough = turbulence(gas, r, side, now, foot, float2(0.62, 0.79) * layer, strength);

            float push = clamp(rough, -1.8, 1.8);
            // Soft over a few pixels, because the film curve takes the most of it away again.
            float ramp = max(0.50, 5.0 * foot.x);
            float inner = saturate((r * (1.0 + 0.045 * push) - kDiskInner + 0.4 * (ramp - 0.50)) / ramp);
            inner *= inner * inner * (4.0 - 3.0 * inner);
            float outer = 1.0 - smoothstep(4.0 - 0.5 * foot.x, kDiskOuter + 0.5 * foot.x, r * (1.0 - 0.10 * push));
            float density = outer * outer * exp(rough - 0.35) * (1.0 - height * height);
            float length = sqrt(1.0 + slope * slope) * 2.0 * half0 / (float(layers) * cd);
            float opacity = (1.0 - exp(-7.0 * density * length)) * inner * (1.0 - blurred);

            float shift = sqrt(max(1.0 - 1.5 * at, 0.02)) / (1.0 - 0.70710678 * at * sqrt(at) * momentum);
            // Cooler toward the faces, hotter in the dense threads.
            float heat = pow(min(kISCO * at, 1.0), 0.75) * shift * (1.0 - 0.10 * height * height);
            light += through * opacity * heat * heat * exp(0.45 * rough) * glowing(plasma.y * heat);
            through *= 1.0 - opacity;
        }
        if (hasBody) {
            // The gas near the small body catches a little of its light.
            float3 gap = float3(sin(to) * way, cos(to)) / u - body.xyz * body.w;
            float close = 1.0 / (1.0 + 4.0 * dot(gap, gap));
            ember += faintLight(colour.rgb, 1.0, 1.0) * ((before - through) * 0.16 * close * close * fade);
        }
    }
    for (int i = 0; hasBody && i < 3; ++i) {
        if (found[i].angle >= kNever) { continue; }
        ember += through * found[i].light;
        hidden += through * found[i].cover;
        through *= 1.0 - found[i].cover;
    }

    // Glare: bright light spreads a little in every eye and every lens. The disk is taken as a
    // flat ellipse and the light bent around the hole as a round one.
    if (effects.x > 0.0 && fade > 0.0) {
        float low = max(abs(se), 0.05) * 6.0;
        float over = max(abs(p.x) - 6.0, 0.0);
        float up = max(abs(p.y) - low * sqrt(max(1.0 - p.x * p.x / 36.0, 0.0)), 0.0);
        float around = max(reach - 4.4, 0.0);
        float2 away = float2(over * over + up * up, around * around);
        float2 wide = 1.0 / (1.0 + 0.55 * away), tight = 1.0 / (1.0 + 6.0 * away);
        float veil = dot(wide * wide, float2(0.12, 0.22)) + 0.5 * dot(tight * tight, float2(1.0));
        // The gas that comes toward the person is the brighter side.
        float side = 1.0 - 0.62 * ce * p.x / sqrt(p.x * p.x + 9.0);
        float clear = mix(0.03, 0.30 + 0.70 * smoothstep(2.6, 5.5, reach), outside);
        light += glowing(plasma.y * (0.30 + 0.25 * side)) * (effects.x * veil * side * clear * (1.0 - hidden));
    }

    light *= plasma.z * fade * fade;
    // Where the disk has faded out it covers nothing either.
    float clear = isWide ? mix(1.0, through, fade) : through;
    float shown = isWide ? open : fade * fade;

    // The sky, looked up where the ray really goes.
    if (effects.z > 0.0 && b > 3.6 && clear > 0.02) {
        float2 bent = bending(b);
        float past = M_PI_F + bent.x - asin(min(b / kCameraDistance, 1.0));
        // The hole floats along before the stars, so the whole sky turns behind it.
        float sa = sin(camera.y + sky.z), ca = cos(camera.y + sky.z), so = sin(past), co = cos(past);
        float3 toCamera = float3(ce * sa, se, ce * ca);
        float3 right = float3(ca, 0.0, -sa);
        float3 aside = right * way.x + cross(toCamera, right) * way.y;
        float3 there = toCamera * co + aside * so;
        float3 outward = aside * co - toCamera * so;
        float3 along = cross(toCamera, aside);
        float2 foot = pixel * float2(
            abs(bent.y - 1.0 / sqrt(max(kCameraDistance * kCameraDistance - b * b, 1.0))), abs(so) / b
        );
        float width = max(0.8, 0.42 * quality.w), point = pixel * width / kCameraDistance;
        float share = isWide ? sky.w : 0.5;
        float3 stars = starsAt(there, outward, along, foot, 11.0, width, point, share)
            + 0.45 * starsAt(there, outward, along, foot, 23.0, width, point, share);
        light += stars * (effects.z * clear * smoothstep(3.6, 5.0, b) * shown);
    }
    if (isWide) { light += threads(flat, 0.5 + 0.5 * out, through, swarm) * shown; }

    // Film: a little of each colour reaches its neighbours, so bright gas turns pale and not
    // yellow. Then the shoulder, which keeps threads apart that are many times brighter than
    // white, and the encoding for the display.
    light = mix(light, float3(dot(light, float3(0.35, 0.45, 0.20))), 0.07) + ember;
    float3 film = light * (1.0 + light / 25.0) / (light + 0.62);
    float3 color = pow(saturate(film), float3(1.0 / 2.2));

    float alpha = max(max(color.r, max(color.g, color.b)), max(1.0 - outside, hidden));
    color = max(color + dither(position * quality.w) * saturate(60.0 * alpha) * max(outside, hidden), float3(0.0));
    alpha = min(max(alpha, max(color.r, max(color.g, color.b))), 1.0);
    return half4(half3(color), half(alpha));
}

} // namespace hg

[[ stitchable ]] half4 hypergravityBlackHole(
    float2 position,
    half4 currentColor,
    float4 bounds,
    float4 camera,
    float4 plasma,
    float4 effects,
    float4 quality,
    float4 body,
    float4 orbit,
    float4 colour,
    device const void *table,
    int tableSize
) {
    return hg::holeAt(position, bounds, camera, plasma, effects, quality, body, orbit, colour, table, float4(0.0), table);
}

/// The same hole in a wider part of the sky, which it bends, and with the stars that it has caught.
[[ stitchable ]] half4 hypergravityHoleInSky(
    float2 position,
    half4 currentColor,
    float4 bounds,
    float4 camera,
    float4 plasma,
    float4 effects,
    float4 quality,
    float4 body,
    float4 orbit,
    float4 colour,
    float4 sky,
    device const void *table,
    int tableSize,
    device const void *swarm,
    int swarmSize
) {
    return hg::holeAt(position, bounds, camera, plasma, effects, quality, body, orbit, colour, table, sky, swarm);
}
