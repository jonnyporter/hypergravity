// Hypergravity Windows
// 1:1 WGSL port of shared/Shaders/Light.h and shared/Shaders/BlackHoleShader.metal.
// Copyright 2026 Oovra Corp. Apache-2.0.

struct BlackHoleUniforms {
    bounds: vec4f,
    camera: vec4f,
    plasma: vec4f,
    effects: vec4f,
    quality: vec4f,
    body: vec4f,
    orbit: vec4f,
    colour: vec4f,
    sky: vec4f,
}

struct SwarmData {
    words: array<u32>,
}

@group(0) @binding(0)
var<uniform> uniforms: BlackHoleUniforms;

@group(0) @binding(1)
var gasTexture: texture_2d<u32>;

@group(0) @binding(2)
var<storage, read> swarmData: SwarmData;

// -----------------------------------------------------------------------------
// Constants
// -----------------------------------------------------------------------------

const PI: f32 = 3.14159265358979323846;
const TAU: f32 = 6.28318530717958647692;

const kLamp = vec3f(-0.62, -0.52, 0.59);

const kCriticalImpact: f32 = 2.59807621135;
const kISCO: f32 = 3.0;
const kCameraDistance: f32 = 26.0;

const kDiskInner: f32 = 2.55;
const kDiskOuter: f32 = 9.8;
const kOpening: f32 = 0.045;

const kAdvectionCycle: f32 = 60.0;
const kAround: i32 = 128;
const kAcross: i32 = 256;

const kNever: f32 = 1e9;

const kColumns: i32 = 32;
const kRows: i32 = 20;
const kPlaces: i32 = 40;

const kTileWords: u32 = 6400u;
const kPieceWords: u32 = 12u;

// -----------------------------------------------------------------------------
// Fullscreen triangle
// -----------------------------------------------------------------------------

@vertex
fn vsMain(@builtin(vertex_index) index: u32) -> @builtin(position) vec4f {
    let x = f32((index << 1u) & 2u);
    let y = f32(index & 2u);

    return vec4f(
        x * 2.0 - 1.0,
        y * 2.0 - 1.0,
        0.0,
        1.0
    );
}

// -----------------------------------------------------------------------------
// Light.h
// -----------------------------------------------------------------------------

fn sat(x: f32) -> f32 {
    return clamp(x, 0.0, 1.0);
}

fn pcg(v: u32) -> u32 {
    let state = v * 747796405u + 2891336453u;

    let word =
        ((state >> ((state >> 28u) + 4u)) ^ state)
        * 277803737u;

    return (word >> 22u) ^ word;
}

fn unitFloat(h: u32) -> f32 {
    return f32(h >> 8u) * (1.0 / 16777216.0);
}

fn hash3(p: vec3i) -> vec4f {
    let a = pcg(
        bitcast<u32>(p.x)
        + pcg(
            bitcast<u32>(p.y)
            + pcg(bitcast<u32>(p.z))
        )
    );

    let b = pcg(a);
    let c = pcg(b);
    let d = pcg(c);

    return vec4f(
        unitFloat(a),
        unitFloat(b),
        unitFloat(c),
        unitFloat(d)
    );
}

fn dither(pixel: vec2f) -> f32 {
    let x = bitcast<u32>(i32(pixel.x));
    let y = bitcast<u32>(i32(pixel.y));

    let a = pcg(x + pcg(y));

    return (unitFloat(a) - unitFloat(pcg(a)))
        * (1.0 / 255.0);
}

fn glowing(kelvin: f32) -> vec3f {
    let m = 1000.0 / clamp(kelvin, 1500.0, 40000.0);

    let cool = vec3f(
        1.0,
        1.7143 + m * (
            -5.7617 + m * (
                7.8102 - 4.0310 * m
            )
        ),
        select(
            3.7418 + m * (
                -28.6968 + m * (
                    88.6715 + m * (
                        -128.875 + 72.9024 * m
                    )
                )
            ),
            0.0,
            m > 0.5
        )
    );

    let hot = vec3f(
        0.3361 + m * (-0.1097 + 28.3711 * m),
        0.4700 + m * (1.1028 + 15.1459 * m),
        1.0
    );

    return clamp(
        select(hot, cool, m > 0.15375),
        vec3f(0.0),
        vec3f(1.0)
    );
}

// -----------------------------------------------------------------------------
// Schwarzschild geodesics
// -----------------------------------------------------------------------------

struct Ray {
    path: vec4f,
    angle: f32,
    lost: bool,
}

// path = [u, du/db, u', du'/db]

fn pull(u: vec2f) -> vec2f {
    return vec2f(
        u.x * (1.5 * u.x - 1.0),
        (3.0 * u.x - 1.0) * u.y
    );
}

// Fourth-order Nystroem integrator.

fn follow(initial: Ray, destination: f32, steps: i32) -> Ray {
    var ray = initial;

    let h = (destination - ray.angle) / f32(steps);

    for (var i = 0; i < steps; i++) {
        if (ray.lost) {
            break;
        }

        let u = ray.path.xy;
        let v = ray.path.zw;

        let a = pull(u);

        let b = pull(
            u + h * (
                0.5 * v + 0.125 * h * a
            )
        );

        let c = pull(
            u + h * (
                v + 0.5 * h * b
            )
        );

        ray.path = vec4f(
            u + h * (
                v + h / 6.0 * (a + 2.0 * b)
            ),
            v + h / 6.0 * (
                a + 4.0 * b + c
            )
        );

        ray.lost =
            ray.path.x <= 0.0 ||
            ray.path.x >= 1.0;
    }

    ray.angle = destination;

    return ray;
}

fn rung(u: f32) -> f32 {
    return 14.5 + u * (-35.0 + 23.0 * u);
}

// Pixel-integrated trapezoid for higher-order images.

fn ringBand(x: f32, wide: f32) -> f32 {
    let corners = vec4f(4.7, 5.9, 7.6, 11.2);

    let slopes = vec4f(
        1.0 / 1.2,
        -1.0 / 1.2,
        -1.0 / 3.6,
        1.0 / 3.6
    );

    let w = max(wide, 0.3);

    let a = max(
        vec4f(x + w) - corners,
        vec4f(0.0)
    );

    let b = max(
        vec4f(x) - corners,
        vec4f(0.0)
    );

    let c = max(
        vec4f(x - w) - corners,
        vec4f(0.0)
    );

    return sat(
        dot(
            slopes,
            a * a * a
            - 2.0 * b * b * b
            + c * c * c
        ) / (6.0 * w * w)
    );
}

// -----------------------------------------------------------------------------
// Gas texture
// -----------------------------------------------------------------------------

fn gasByte(x: i32, y: i32) -> vec4f {
    return vec4f(
        textureLoad(gasTexture, vec2i(x, y), 0)
    );
}

fn gasAt(at: vec2f) -> vec4f {
    let q = at * vec2f(
        f32(kAround),
        f32(kAcross)
    ) - vec2f(0.5);

    let cell = floor(q);
    let f = q - cell;
    let i = vec2i(cell);

    let x0 = i.x & (kAround - 1);
    let x1 = (i.x + 1) & (kAround - 1);

    let y0 = i.y & (kAcross - 1);
    let y1 = (i.y + 1) & (kAcross - 1);

    let top = mix(
        gasByte(x0, y0),
        gasByte(x1, y0),
        f.x
    );

    let low = mix(
        gasByte(x0, y1),
        gasByte(x1, y1),
        f.x
    );

    return (
        mix(top, low, f.y) - vec4f(127.5)
    ) * (1.0 / 42.5);
}

struct Winding {
    weight: vec2f,
    age: vec2f,
    seed: vec2f,
}

fn windingAt(phase: f32) -> Winding {
    let cycle = phase / kAdvectionCycle;
    let stage = vec2f(cycle, cycle + 0.5);
    let local = fract(stage);

    let w = 1.0 - abs(2.0 * local.x - 1.0);

    return Winding(
        vec2f(w, 1.0 - w) /
            sqrt(w * w + (1.0 - w) * (1.0 - w)),
        local * kAdvectionCycle,
        floor(stage)
    );
}

fn turbulence(
    r: f32,
    azimuth: f32,
    now: Winding,
    foot: vec2f,
    layer: vec2f,
    strength: vec4f
) -> f32 {
    let rings = vec4f(3.0, 12.0, 30.0, 66.0);
    let turns = vec4f(2.5, 5.0, 10.0, 19.0);

    let omega = 0.70710678 / (r * sqrt(r));
    let depth = log(r) * 0.625;

    let across = rings * (foot.x * 0.625 / r);

    var sum = 0.0;

    for (var i = 0; i < 2; i++) {
        let carried = now.age[i] * omega;

        let at = vec2f(
            (azimuth - carried) / TAU,
            depth
        )
        + layer
        + now.seed[i] * vec2f(0.3819, 0.2360)
        + f32(i) * vec2f(0.5, 0.147);

        let around = turns * (
            (foot.y + 1.5 * carried * foot.x / r)
            / TAU
        );

        let shown = clamp(
            vec4f(1.5) - 3.6 * max(around, across),
            vec4f(0.0),
            vec4f(1.0)
        );

        sum += now.weight[i] *
            dot(strength * shown, gasAt(at));
    }

    return sum;
}

// -----------------------------------------------------------------------------
// Background sky lensing
// -----------------------------------------------------------------------------

fn bending(b: f32) -> vec2f {
    let x = kCriticalImpact / b;
    let gap = max(1.0 - x, 1e-6);

    return vec2f(
        -log(gap) - x * (
            0.2302 + x * (
                0.0637 + x * (
                    0.0292 + x * 0.0771
                )
            )
        ),
        (
            1.0 / gap - 0.2302
            - x * (
                0.1274 + x * (
                    0.0876 + x * 0.3084
                )
            )
        ) * (-x / b)
    );
}

fn starsAt(
    sky: vec3f,
    outward: vec3f,
    around: vec3f,
    foot: vec2f,
    cells: f32,
    width: f32,
    pointSize: f32,
    share: f32
) -> vec3f {
    let size = abs(sky);

    var axis = 2;

    if (size.x > size.y) {
        axis = select(2, 0, size.x > size.z);
    } else {
        axis = select(2, 1, size.y > size.z);
    }

    let side = select(-1.0, 1.0, sky[axis] > 0.0);

    var face = sky.xy;

    if (axis == 0) {
        face = sky.yz;
    } else if (axis == 1) {
        face = sky.xz;
    }

    face = face / size[axis] * cells;

    let cell = floor(face);

    let h = hash3(vec3i(
        vec2i(cell),
        axis * 2
            + select(0, 1, side > 0.0)
            + i32(cells) * 16
    ));

    if (h.w > share || share <= 0.0) {
        return vec3f(0.0);
    }

    let at = (
        cell + vec2f(0.2) + 0.6 * h.xy
    ) / cells;

    var star = vec3f(at, side);

    if (axis == 0) {
        star = vec3f(side, at);
    } else if (axis == 1) {
        star = vec3f(at.x, side, at.y);
    }

    star = normalize(star);

    let away = star - sky;

    let brightness =
        0.05 + 0.95 * pow(h.w / share, 9.0);

    let own =
        (0.010 + 0.022 * sqrt(brightness)) / cells;

    let wide = foot * foot * (width * width)
        + vec2f(own * own);

    let off = vec2f(
        dot(away, outward),
        dot(away, around)
    );

    let apart = dot(
        off * off,
        vec2f(1.0) / wide
    );

    if (apart > 9.0) {
        return vec3f(0.0);
    }

    let peak = min(
        (own * own + pointSize * pointSize)
            / sqrt(wide.x * wide.y),
        3.0
    );

    return glowing(3400.0 + 9000.0 * h.z * h.z)
        * (brightness * peak * exp(-apart));
}

// -----------------------------------------------------------------------------
// Captured swarm
// -----------------------------------------------------------------------------

fn swarmByte(byteOffset: u32) -> u32 {
    let word = swarmData.words[byteOffset >> 2u];

    return (
        word >> ((byteOffset & 3u) * 8u)
    ) & 255u;
}

fn swarmFloat4(wordOffset: u32) -> vec4f {
    return bitcast<vec4f>(
        vec4u(
            swarmData.words[wordOffset],
            swarmData.words[wordOffset + 1u],
            swarmData.words[wordOffset + 2u],
            swarmData.words[wordOffset + 3u]
        )
    );
}

fn threads(
    p: vec2f,
    at: vec2f,
    through: f32
) -> vec3f {
    let tile = clamp(
        vec2i(
            at * vec2f(f32(kColumns), f32(kRows))
        ),
        vec2i(0),
        vec2i(kColumns - 1, kRows - 1)
    );

    let begin = u32(
        (tile.y * kColumns + tile.x) * kPlaces
    );

    var light = vec3f(0.0);

    for (var i = 0; i < kPlaces; i++) {
        let named = swarmByte(begin + u32(i));

        if (named == 0u) {
            break;
        }

        let first = kTileWords
            + (named - 1u) * kPieceWords;

        let ends = swarmFloat4(first);
        let own = swarmFloat4(first + 4u);
        let place = swarmFloat4(first + 8u);

        var along = ends.zw - ends.xy;
        let away = p - ends.xy;

        let segmentLength = max(length(along), 1e-4);

        along /= segmentLength;

        let side = dot(
            away,
            vec2f(-along.y, along.x)
        ) / place.z;

        let ahead = dot(away, along) / place.z;
        let whole = segmentLength / place.z;

        let room = 3.0 * max(place.w / place.z, 1.0);

        let middle = ahead - 0.5 * whole;

        if (
            abs(side) > 3.0 ||
            abs(middle) > 0.5 * whole + room
        ) {
            continue;
        }

        var part = 0.0;

        if (place.w > 0.0) {
            part = exp(
                -middle * middle
                * (place.z * place.z)
                / (place.w * place.w)
            );
        } else {
            part = 0.5 * (
                tanh(
                    1.2 * clamp(
                        whole - ahead, -5.0, 5.0
                    )
                )
                + tanh(
                    1.2 * clamp(ahead, -5.0, 5.0)
                )
            );
        }

        let on = sat(ahead / whole);
        let covered = mix(place.x, place.y, on);

        light += glowing(mix(own.z, own.w, on))
            * (
                mix(own.x, own.y, on)
                * part
                * exp(-side * side)
                * mix(1.0, through, covered)
            );
    }

    return light;
}

// -----------------------------------------------------------------------------
// Companion and trail
// -----------------------------------------------------------------------------

struct Meeting {
    angle: f32,
    light: vec3f,
    cover: f32,
}

fn emptyMeeting() -> Meeting {
    return Meeting(kNever, vec3f(0.0), 0.0);
}

fn emberLight(
    colour: vec3f,
    shift: f32,
    age: f32
) -> vec3f {
    let hotter =
        glowing(2600.0 * shift * age)
        / glowing(2600.0);

    return colour * vec3f(
        1.0,
        hotter.g,
        min(hotter.g, hotter.b)
    ) * (shift * sqrt(shift));
}

fn faintLight(
    colour: vec3f,
    shift: f32,
    age: f32
) -> vec3f {
    let gas = glowing(2700.0 * shift * age)
        * (
            max(colour.r, max(colour.g, colour.b))
            * shift
            * sqrt(shift)
        );

    return mix(
        emberLight(colour, shift, age),
        gas,
        0.6
    );
}

fn isNear(
    initial: Ray,
    destination: f32,
    distanceToBody: f32,
    within: f32
) -> bool {
    let ray = follow(initial, destination, 4);

    if (ray.lost) {
        return false;
    }

    let lean = ray.path.z / ray.path.x;

    return abs(
        1.0 / ray.path.x - distanceToBody
    ) < within * sqrt(1.0 + lean * lean);
}

fn meetBody(
    startRay: Ray,
    b: f32,
    way: vec2f,
    pixel: f32,
    body: vec4f,
    orbit: vec4f,
    colour: vec4f,
    lit: f32
) -> array<Meeting, 3> {
    var found = array<Meeting, 3>(
        emptyMeeting(),
        emptyMeeting(),
        emptyMeeting()
    );

    let turn = vec3f(-way.y, way.x, 0.0);

    let spin = dot(orbit.xyz, turn);
    let distanceToBody = body.w;
    let radius = orbit.w;

    let shift = 1.0 / (
        1.0 + 0.70710678
        / (distanceToBody * sqrt(distanceToBody))
        * b * spin
    );

    var solid = 0.0;

    let sine = dot(body.xyz, turn);
    let off = distanceToBody * sine;

    var destination = atan2(
        dot(body.xy, way),
        body.z
    );

    let isOther = destination < 0.0;

    var possible = false;

    if (abs(off) < 6.0 * radius) {
        if (isOther) {
            possible = b > kCriticalImpact && b < 4.8;
        } else {
            possible = isNear(
                startRay,
                destination,
                distanceToBody,
                7.5 * radius
            );
        }
    }

    if (possible) {
        if (isOther) {
            destination += TAU;
        }

        let ray = follow(
            startRay,
            destination,
            select(10, 18, isOther)
        );

        if (!ray.lost) {
            let u = ray.path.x;
            let lean = -ray.path.z / u;

            let across = 1.0 / sqrt(1.0 + lean * lean);
            let outward = lean * across;

            let aside = (
                1.0 / u
                - distanceToBody
                * sqrt(max(0.0, 1.0 - sine * sine))
            ) * across;

            let foot = pixel * vec2f(
                abs(ray.path.y) / (u * u) * across,
                distanceToBody * abs(sin(destination)) / b
            );

            let away = sqrt(aside * aside + off * off);

            let slope = length(
                vec2f(aside * foot.x, off * foot.y)
            ) / max(away, 1e-4);

            solid = sat(
                0.5 + (radius - away) / max(slope, 1e-4)
            ) * sat(
                2.0 * radius / max(foot.x, 1e-9)
            );

            let face = sqrt(
                max(
                    1.0 - away * away / (radius * radius),
                    0.0
                )
            );

            let day = sat(
                0.25 + 0.75 * (
                    face * outward
                    - clamp(aside / radius, -1.0, 1.0)
                    * across
                )
            );

            let farRatio = away / radius;

            let glow = 0.035
                * pow(sat(1.0 - farRatio / 6.0), 5.0);

            let edge = emberLight(colour.rgb, shift, 1.0);

            let core = glowing(2800.0 * sqrt(shift))
                * (
                    shift * (
                        1.5 * face * face * face
                        + 2.4 * day * day
                    )
                );

            found[0] = Meeting(
                destination,
                mix(
                    faintLight(colour.rgb, shift, 1.0) * glow,
                    edge * (0.42 + 0.45 * face) + core,
                    solid
                ),
                solid
            );
        }
    }

    let above = select(1.0, -1.0, orbit.z < 0.0);

    let rise = max(abs(orbit.z), 1e-3);
    let along = dot(orbit.xy, way);

    let first = atan2(rise, -above * along);

    var ray = startRay;

    let isFirst = isNear(
        startRay,
        first,
        distanceToBody,
        1.0 + 0.3 / (rise + 0.05)
    );

    let isSecond = b > kCriticalImpact && b < 4.8;

    let begin = select(2, 0, isFirst || isSecond);
    let count = select(1, 2, isSecond);

    for (var image = begin; image < count; image++) {
        ray = follow(
            ray,
            first + f32(image) * PI,
            select(10, 8, image == 0)
        );

        if (ray.lost) {
            break;
        }

        let u = ray.path.x;
        let v = ray.path.z;

        let sa = sin(ray.angle);
        let ca = cos(ray.angle);

        let here = vec3f(sa * way, ca);

        var behind = atan2(
            dot(orbit.xyz, cross(here, body.xyz)),
            dot(here, body.xyz)
        );

        if (behind < 0.0) {
            behind += TAU;
        }

        let through = dot(
            orbit.xyz,
            vec3f(ca * way, -sa)
        );

        let flatness = abs(through) / sqrt(
            through * through
            + v * v / (u * u)
            + 1e-6
        );

        let spread = vec2f(
            ray.path.y,
            v * rise * spin
            / ((rise * rise + along * along) * b)
        ) * (pixel / (u * u));

        let foot = length(spread) * flatness;
        let miss = (1.0 / u - distanceToBody) * flatness;

        var done = 0.0;

        if (lit > 0.0) {
            done = 1.0 - smoothstep(
                lit - 0.04,
                lit,
                behind
            );
        }

        let width =
            0.010
            + 0.030 * done
            + 0.50 * radius * exp(-behind / 0.30);

        let wide = width * width + 0.35 * foot * foot;

        let shape = width / sqrt(wide)
            * exp(-miss * miss / wide);

        let light = faintLight(
            colour.rgb,
            shift,
            0.75 + 0.25 * exp(-behind / 0.35)
        ) * (
            colour.w
            + 0.16 * done
            + 0.50 * exp(-behind / 0.26)
        );

        found[1 + image] = Meeting(
            ray.angle,
            light * (shape * (1.0 - solid)),
            0.0
        );
    }

    return found;
}

// -----------------------------------------------------------------------------
// Main black hole
// -----------------------------------------------------------------------------

fn holeAt(position: vec2f) -> vec4f {
    let bounds = uniforms.bounds;

    let camera = uniforms.camera;
    let plasma = uniforms.plasma;
    let effects = uniforms.effects;
    let quality = uniforms.quality;

    let body = uniforms.body;
    let orbit = uniforms.orbit;
    let colour = uniforms.colour;

    let sky = uniforms.sky;

    let isWide = sky.x > 0.0;

    let whole = max(bounds.zw, vec2f(1.0));

    var size = whole;

    if (isWide) {
        size = whole / sky.xy;
    }

    let halfMin = 0.5 * min(size.x, size.y);

    let centered = position
        - bounds.xy
        - 0.5 * whole;

    let isRound = effects.w > 1.0;

    let normalized = centered / (0.5 * whole);

    var openness = 0.0;

    if (isWide) {
        openness = 1.0 - smoothstep(
            0.30,
            1.0,
            length(vec2f(
                normalized.x,
                normalized.y
                * select(1.0, 1.4, normalized.y > 0.0)
            ))
        );

        if (openness <= 0.0) {
            return vec4f(0.0);
        }
    }

    let edge = abs(centered) / (0.5 * size);

    var rim = pow(
        pow(edge.x, 2.2) + pow(edge.y, 2.2),
        1.0 / 2.2
    );

    if (isRound) {
        rim = length(edge);
    }

    let boundary = select(
        1.0,
        1.0 + 1.5 / halfMin,
        isRound
    );

    if (!isWide && rim >= boundary) {
        return vec4f(0.0);
    }

    var fade = 1.0;

    if (!isRound) {
        fade = 1.0 - smoothstep(
            effects.w,
            quality.y,
            rim
        );
    }

    let extent = camera.w;

    var p = vec2f(centered.x, -centered.y)
        * (extent / halfMin);

    let pixel = extent / (
        halfMin * max(quality.w, 1.0)
    );

    // Gravitational wave.

    if (effects.y >= 0.0) {
        let waveReach = length(p);

        let outward = p / max(waveReach, 1e-3);

        let front = 1.2 + 17.0 * effects.y;

        let behind = (front - waveReach) / 3.4;

        if (behind > 0.0) {
            let swing =
                sin(TAU * behind)
                * exp(-1.5 * behind)
                * smoothstep(0.0, 0.3, behind);

            let lean = 0.72 + 0.28 * (
                outward.x * outward.x
                - outward.y * outward.y
            );

            p += outward * (
                0.42 * swing * lean
                / (1.0 + 0.07 * front)
            );
        }
    }

    let beforeRoll = p;

    let sr = sin(camera.z);
    let cr = cos(camera.z);

    p = vec2f(
        cr * p.x + sr * p.y,
        -sr * p.x + cr * p.y
    );

    let reach = max(length(p), 1e-4);
    let way = p / reach;

    let b = reach * kCameraDistance / sqrt(
        kCameraDistance * kCameraDistance
        + reach * reach
    );

    let outside = smoothstep(
        kCriticalImpact - pixel,
        kCriticalImpact + pixel,
        b
    );

    let elevation = clamp(camera.x, -1.4, 1.4);

    let se = sin(elevation);
    let ce = cos(elevation);

    let above = select(1.0, -1.0, se < 0.0);

    let rise = max(abs(se), 1e-3);

    let steep2 =
        rise * rise + ce * ce * way.y * way.y;

    let steep = sqrt(steep2);

    let first = atan2(
        rise,
        -above * ce * way.y
    );

    var azimuth = camera.y;

    if (dot(way, way) > 0.0) {
        azimuth += atan2(
            above * way.y,
            rise * way.x
        );
    }

    let momentum = -b * ce * way.x;

    let now = windingAt(plasma.x);

    let strength =
        plasma.w * vec4f(0.80, 0.50, 0.42, 0.34);

    let u0 = 1.0 / kCameraDistance;

    let v0 = sqrt(max(
        1.0 / (b * b)
        - u0 * u0
        + u0 * u0 * u0,
        1e-6
    ));

    var ray = Ray(
        vec4f(
            u0,
            0.0,
            v0,
            -1.0 / (b * b * b * v0)
        ),
        0.0,
        false
    );

    var found = array<Meeting, 3>(
        emptyMeeting(),
        emptyMeeting(),
        emptyMeeting()
    );

    let hasBody = body.w > 0.0 && b < body.w + 2.5;

    if (hasBody) {
        found = meetBody(
            ray,
            b,
            way,
            pixel,
            body,
            orbit,
            colour,
            quality.z
        );
    }

    var light = vec3f(0.0);
    var ember = vec3f(0.0);

    var through = 1.0;
    var hidden = 0.0;

    let images = select(
        0,
        3,
        fade > 0.0 && b < 11.5
    );

    for (var image = 0; image < images; image++) {
        let destination = first + f32(image) * PI;

        if (hasBody) {
            for (var i = 0; i < 3; i++) {
                if (found[i].angle >= destination) {
                    continue;
                }

                ember += through * found[i].light;
                hidden += through * found[i].cover;

                through *= 1.0 - found[i].cover;

                found[i].angle = kNever;
            }
        }

        var known = 0.0;

        if (image != 0) {
            known = smoothstep(4.6, 5.2, destination);
        }

        var x = 0.0;
        var wide = 0.0;

        if (known > 0.0) {
            if (
                abs(b - kCriticalImpact)
                > 0.30 + 2.0 * pixel
            ) {
                break;
            }

            let grows = exp(destination)
                / kCriticalImpact;

            x = (b - kCriticalImpact) * grows;
            wide = 1.2 * pixel * grows;
        }

        if (known < 1.0 && !ray.lost) {
            if (
                image > 0 &&
                (b > 7.0 || b < kCriticalImpact)
            ) {
                break;
            }

            ray = follow(
                ray,
                destination,
                select(10, 8, image == 0)
            );
        }

        if (ray.lost && known == 0.0) {
            break;
        }

        let u = select(ray.path.x, 0.2, ray.lost);
        let v = ray.path.z;

        let spreadB = ray.path.y * pixel / (u * u);

        let spreadA = v
            * (rise * ce * way.x / steep2)
            * pixel / (b * u * u);

        let foot = vec2f(
            sqrt(
                spreadB * spreadB
                + spreadA * spreadA
            ),
            rise / steep2 * pixel / b
        );

        var blurred = 0.0;

        if (image > 0) {
            let own = select(rung(u), x, ray.lost);

            x = mix(own, x, known);

            wide = mix(
                select(
                    1.2 * abs(46.0 * u - 35.0)
                        * u * u * foot.x,
                    wide,
                    ray.lost
                ),
                wide,
                known
            );

            var cover = ringBand(x, wide);

            blurred = max(
                known,
                smoothstep(0.35, 1.2, foot.x)
            );

            if (blurred >= 1.0 && cover < 0.002) {
                continue;
            }

            if (blurred > 0.0) {
                var at = clamp(
                    (
                        35.0 - sqrt(max(
                            1225.0 - 92.0 * (14.5 - x),
                            0.0
                        ))
                    ) / 46.0,
                    0.10,
                    0.33
                );

                at = mix(at, 0.21, sat(wide / 3.0));

                let shift = sqrt(1.0 - 1.5 * at)
                    / (
                        1.0
                        - 0.70710678 * at * sqrt(at)
                        * momentum
                    );

                let heat = pow(
                    min(kISCO * at, 1.0),
                    0.75
                ) * shift;

                cover *= blurred;

                light += through * cover
                    * heat * heat
                    * glowing(plasma.y * heat);

                through *= 1.0 - cover;

                if (blurred >= 1.0) {
                    continue;
                }
            }
        }

        // Volumetric disk integration.

        let layers = select(
            3,
            i32(quality.x),
            image == 0
        );

        let halfOpening = min(
            kOpening / steep,
            0.97
        );

        let bend = 1.5 * u * u;

        let before = through;

        for (var k = 0; k < layers; k++) {
            if (through <= 0.01) {
                break;
            }

            let height = 1.0
                - (2.0 * f32(k) + 1.0)
                / f32(layers);

            let sd = -height * halfOpening;
            let cd = sqrt(1.0 - sd * sd);

            let at = bend + (u - bend) * cd + v * sd;

            if (at <= 0.09 || at >= 0.44) {
                continue;
            }

            let slope =
                (v * cd - (u - bend) * sd) / at;

            let r = 1.0 / at;

            let side = azimuth
                + f32(image) * PI
                + atan2(ce * way.x * sd, cd);

            let layer = 0.5 + 0.5 * above * height;

            let rough = turbulence(
                r,
                side,
                now,
                foot,
                vec2f(0.62, 0.79) * layer,
                strength
            );

            let push = clamp(rough, -1.8, 1.8);
            let ramp = max(0.50, 5.0 * foot.x);

            var inner = sat(
                (
                    r * (1.0 + 0.045 * push)
                    - kDiskInner
                    + 0.4 * (ramp - 0.50)
                ) / ramp
            );

            inner *= inner * inner
                * (4.0 - 3.0 * inner);

            let outer = 1.0 - smoothstep(
                4.0 - 0.5 * foot.x,
                kDiskOuter + 0.5 * foot.x,
                r * (1.0 - 0.10 * push)
            );

            let density = outer * outer
                * exp(rough - 0.35)
                * (1.0 - height * height);

            let pathLength = sqrt(
                1.0 + slope * slope
            ) * 2.0 * halfOpening
                / (f32(layers) * cd);

            let opacity = (
                1.0 - exp(-7.0 * density * pathLength)
            ) * inner * (1.0 - blurred);

            let shift = sqrt(
                max(1.0 - 1.5 * at, 0.02)
            ) / (
                1.0
                - 0.70710678 * at * sqrt(at) * momentum
            );

            let heat = pow(
                min(kISCO * at, 1.0),
                0.75
            ) * shift * (1.0 - 0.10 * height * height);

            light += through * opacity
                * heat * heat
                * exp(0.45 * rough)
                * glowing(plasma.y * heat);

            through *= 1.0 - opacity;
        }

        if (hasBody) {
            let gap = vec3f(
                sin(destination) * way,
                cos(destination)
            ) / u - body.xyz * body.w;

            let closeness =
                1.0 / (1.0 + 4.0 * dot(gap, gap));

            ember += faintLight(colour.rgb, 1.0, 1.0)
                * (
                    (before - through)
                    * 0.16
                    * closeness
                    * closeness
                    * fade
                );
        }
    }

    if (hasBody) {
        for (var i = 0; i < 3; i++) {
            if (found[i].angle >= kNever) {
                continue;
            }

            ember += through * found[i].light;
            hidden += through * found[i].cover;

            through *= 1.0 - found[i].cover;
        }
    }

    // Optical glare.

    if (effects.x > 0.0 && fade > 0.0) {
        let low = max(abs(se), 0.05) * 6.0;
        let over = max(abs(p.x) - 6.0, 0.0);

        let up = max(
            abs(p.y) - low * sqrt(max(
                1.0 - p.x * p.x / 36.0,
                0.0
            )),
            0.0
        );

        let around = max(reach - 4.4, 0.0);

        let away = vec2f(
            over * over + up * up,
            around * around
        );

        let wide = vec2f(1.0) / (
            vec2f(1.0) + 0.55 * away
        );

        let tight = vec2f(1.0) / (
            vec2f(1.0) + 6.0 * away
        );

        let veil = dot(
            wide * wide,
            vec2f(0.12, 0.22)
        ) + 0.5 * dot(
            tight * tight,
            vec2f(1.0)
        );

        let side = 1.0
            - 0.62 * ce * p.x
            / sqrt(p.x * p.x + 9.0);

        let visibility = mix(
            0.03,
            0.30 + 0.70 * smoothstep(2.6, 5.5, reach),
            outside
        );

        light += glowing(
            plasma.y * (0.30 + 0.25 * side)
        ) * (
            effects.x
            * veil
            * side
            * visibility
            * (1.0 - hidden)
        );
    }

    light *= plasma.z * fade * fade;

    let clearLight = select(
        through,
        mix(1.0, through, fade),
        isWide
    );

    let shown = select(
        fade * fade,
        openness,
        isWide
    );

    // Background sky.

    if (
        effects.z > 0.0 &&
        b > 3.6 &&
        clearLight > 0.02
    ) {
        let bent = bending(b);

        let past = PI + bent.x
            - asin(min(b / kCameraDistance, 1.0));

        let sa = sin(camera.y + sky.z);
        let ca = cos(camera.y + sky.z);

        let so = sin(past);
        let co = cos(past);

        let toCamera = vec3f(ce * sa, se, ce * ca);
        let right = vec3f(ca, 0.0, -sa);

        let aside = right * way.x
            + cross(toCamera, right) * way.y;

        let there = toCamera * co + aside * so;
        let outward = aside * co - toCamera * so;
        let along = cross(toCamera, aside);

        let foot = pixel * vec2f(
            abs(
                bent.y - 1.0 / sqrt(max(
                    kCameraDistance * kCameraDistance
                    - b * b,
                    1.0
                ))
            ),
            abs(so) / b
        );

        let width = max(0.8, 0.42 * quality.w);

        let pointSize =
            pixel * width / kCameraDistance;

        let share = select(0.5, sky.w, isWide);

        let stars = starsAt(
            there,
            outward,
            along,
            foot,
            11.0,
            width,
            pointSize,
            share
        ) + 0.45 * starsAt(
            there,
            outward,
            along,
            foot,
            23.0,
            width,
            pointSize,
            share
        );

        light += stars * (
            effects.z
            * clearLight
            * smoothstep(3.6, 5.0, b)
            * shown
        );
    }

    if (isWide) {
        light += threads(
            beforeRoll,
            vec2f(0.5) + 0.5 * normalized,
            through
        ) * shown;
    }

    // Hypergravity film response.

    light = mix(
        light,
        vec3f(dot(light, vec3f(0.35, 0.45, 0.20))),
        0.07
    ) + ember;

    let film = light
        * (vec3f(1.0) + light / 25.0)
        / (light + vec3f(0.62));

    var color = pow(
        clamp(film, vec3f(0.0), vec3f(1.0)),
        vec3f(1.0 / 2.2)
    );

    var alpha = max(
        max(color.r, max(color.g, color.b)),
        max(1.0 - outside, hidden)
    );

    let noise = dither(position * quality.w)
        * sat(60.0 * alpha)
        * max(outside, hidden);

    color = max(
        color + vec3f(noise),
        vec3f(0.0)
    );

    alpha = min(
        max(
            alpha,
            max(color.r, max(color.g, color.b))
        ),
        1.0
    );

    return vec4f(color, alpha);
}

@fragment
fn fsMain(@builtin(position) frag: vec4f) -> @location(0) vec4f {
    let position = frag.xy
        / max(uniforms.quality.w, 1.0);

    return holeAt(position);
}
