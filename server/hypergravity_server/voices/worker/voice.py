"""From sounds to speech.

The model is Kokoro by hexgrad (Apache License 2.0), which grew out of StyleTTS 2 (MIT). The steps follow the version
for MLX in mlx-audio (MIT, mac/licenses/voices.txt), for one sentence at a time and without what only training needs.
Everything is (sentence, time, channels), and there is always one sentence.
"""

from __future__ import annotations

import mlx.core as mx

RATE = 24000
# The model knows 510 sounds at most, and takes its style from how many there are.
MOST_SOUNDS = 510
# Samples for each step of its pitch.
_STEP = 300
_HARMONICS = 9
# The last layer gives short overlapping waves of 20 samples, one every 5.
_WAVE, _HOP = 20, 5
_WINDOW = 0.5 * (1 - mx.cos(2 * mx.pi * mx.arange(_WAVE) / _WAVE))

_ONE_WAY = (("weight_ih_l0", "in"), ("weight_hh_l0", "own"), ("bias_ih_l0", "bias"))


def pack(raw: dict[str, mx.array]) -> dict[str, mx.array]:
    """The model as it is kept here: half as large as it comes, and ready for use."""
    packed: dict[str, mx.array] = {}
    for name, value in raw.items():
        base, _, last = name.rpartition(".")
        if last == "weight_g" or last.startswith("bias_hh") or name.startswith("bert.pooler") or last == "position_ids":
            continue
        if last == "weight_v":
            length = mx.sqrt((value * value).sum(axis=(1, 2), keepdims=True))
            name, value = f"{base}.weight", raw[f"{base}.weight_g"] * value / length
        elif last.startswith("bias_ih"):
            value = value + raw[f"{base}.{last.replace('_ih_', '_hh_')}"]
        elif last in ("gamma", "beta"):
            name = f"{base}.{'weight' if last == 'gamma' else 'bias'}"
        if ".alpha" in name:
            value = value.reshape(-1)
        elif ".ups." in name and value.ndim == 3:
            value = _all_at_once(value.transpose(1, 2, 0), 10 if ".ups.0." in name else 6)
        elif value.ndim == 3:
            value = value.transpose(0, 2, 1)
        packed[name] = value.astype(mx.float16)
    # The two directions of what remembers lie one upon the other, so that both are read at once.
    for name in [name for name in packed if name.endswith("weight_ih_l0")]:
        base = name.removesuffix("weight_ih_l0")
        for old, new in _ONE_WAY:
            packed[base + new] = mx.stack([packed.pop(base + old), packed.pop(f"{base}{old}_reverse")])
    return packed


def _all_at_once(weight: mx.array, times: int) -> mx.array:
    """For a layer that makes the sound `times` as long: the numbers of an ordinary layer that gives all new steps of
    one old step at once. The usual way needs 25 times as much memory."""
    ends = mx.zeros((weight.shape[0], times + times // 2, weight.shape[2]))
    weight = mx.concatenate([ends[:, : times // 2], weight, ends], axis=1)
    steps = [mx.stack([weight[:, (2 - i) * times + step] for i in range(3)], axis=1) for step in range(times)]
    return mx.concatenate(steps, axis=0)


@mx.compile
def _remember(x: mx.array, said: mx.array, kept: mx.array, own: mx.array) -> tuple[mx.array, mx.array]:
    let_in, keep, new, out = mx.split(x + said @ own, 4, axis=-1)
    kept = mx.sigmoid(keep) * kept + mx.sigmoid(let_in) * mx.tanh(new)
    return mx.sigmoid(out) * mx.tanh(kept), kept


def _leaky(x: mx.array, slope: float) -> mx.array:
    return mx.maximum(x, slope * x)


class Voice:
    def __init__(self, weights: dict[str, mx.array]) -> None:
        self._w = {name: value.astype(mx.float32) for name, value in weights.items()}
        mx.eval(self._w)

    def speak(self, sounds: list[int], style: mx.array, speed: float = 1.0) -> mx.array:
        """`style` is how the voice speaks a sentence of this length. Gives samples from -1 to 1."""
        tone, manner = style[:128].astype(mx.float32), style[128:].astype(mx.float32)
        ids = mx.array([[0, *sounds, 0]])
        told = self._durations(self._understand(ids), manner)
        lasts = mx.sigmoid(self._dense("predictor.duration_proj.linear_layer", self._both_ways("predictor.lstm", told)))
        steps = mx.clip(mx.round(lasts.sum(-1)[0] / speed), 1, 100).astype(mx.int32)
        # Which sound it is at each step.
        at = mx.array([i for i, count in enumerate(steps.tolist()) for _ in range(count)])
        heard = self._both_ways("predictor.shared", told[:, at])
        pitch, force = self._curve("F0", heard, manner), self._curve("N", heard, manner)
        letters = self._letters(ids)[:, at]
        mx.eval(pitch, force, letters)
        x = self._shape(letters, pitch, force, tone)
        mx.eval(x)
        return self._sound(x, pitch[0, :, 0], tone)

    # --- The pieces ---

    def _dense(self, name: str, x: mx.array) -> mx.array:
        return mx.addmm(self._w[f"{name}.bias"], x, self._w[f"{name}.weight"].T)

    def _norm(self, name: str, x: mx.array, eps: float) -> mx.array:
        return mx.fast.layer_norm(x, self._w[f"{name}.weight"], self._w[f"{name}.bias"], eps)

    def _conv(self, name: str, x: mx.array, *, stride: int = 1, apart: int = 1, pad: int | None = None) -> mx.array:
        weight = self._w[f"{name}.weight"]
        pad = (weight.shape[1] - 1) * apart // 2 if pad is None else pad
        x = mx.conv1d(x, weight, stride=stride, padding=pad, dilation=apart)
        return x + self._w[f"{name}.bias"] if f"{name}.bias" in self._w else x

    def _both_ways(self, name: str, x: mx.array) -> mx.array:
        """Reads it forwards and backwards, and remembers what matters."""
        own = self._w[f"{name}.own"].transpose(0, 2, 1)
        both = mx.stack([x[0], x[0, ::-1]]) @ self._w[f"{name}.in"].transpose(0, 2, 1) + self._w[f"{name}.bias"][:, None]
        said = kept = mx.zeros((2, 1, own.shape[1]))
        all_said = []
        for i in range(x.shape[1]):
            said, kept = _remember(both[:, i : i + 1], said, kept, own)
            all_said.append(said)
        ahead, back = mx.concatenate(all_said, axis=1)
        return mx.concatenate([ahead, back[::-1]], axis=-1)[None]

    def _styled(self, name: str, x: mx.array, style: mx.array, axis: int = 1) -> mx.array:
        more, plus = mx.split(self._dense(f"{name}.fc", style), 2)
        x = (x - x.mean(axis, keepdims=True)) * mx.rsqrt(x.var(axis, keepdims=True) + 1e-5)
        return (1 + more) * x + plus

    def _block(self, name: str, x: mx.array, style: mx.array, *, doubles: bool = False) -> mx.array:
        y = _leaky(self._styled(f"{name}.norm1", x, style), 0.2)
        if doubles:
            before, at, after = self._w[f"{name}.pool.weight"][:, :, 0].T
            later = mx.concatenate([y[:, 1:], mx.zeros_like(y[:, :1])], axis=1)
            y = mx.stack([y * at, y * after + later * before], axis=2).reshape(1, -1, len(at))
            y, x = y + self._w[f"{name}.pool.bias"], mx.repeat(x, 2, axis=1)
        y = _leaky(self._styled(f"{name}.norm2", self._conv(f"{name}.conv1", y), style), 0.2)
        if f"{name}.conv1x1.weight" in self._w:
            x = self._conv(f"{name}.conv1x1", x)
        return (x + self._conv(f"{name}.conv2", y)) * 0.5**0.5

    def _waves(self, name: str, x: mx.array, style: mx.array) -> mx.array:
        for i, apart in enumerate((1, 3, 5)):
            y = x
            for part, gap in ((1, apart), (2, 1)):
                y = self._styled(f"{name}.adain{part}.{i}", y, style)
                often = self._w[f"{name}.alpha{part}.{i}"]
                y = self._conv(f"{name}.convs{part}.{i}", y + mx.sin(often * y) ** 2 / often, apart=gap)
                # One after the other. All at once it is no faster, and needs four times as much memory.
                mx.eval(y)
            x = x + y
        return x

    # --- What is said, and how ---

    def _understand(self, ids: mx.array) -> mx.array:
        names = "bert.embeddings"
        x = self._w[f"{names}.word_embeddings.weight"][ids] + self._w[f"{names}.token_type_embeddings.weight"][0]
        x = self._norm(f"{names}.LayerNorm", x + self._w[f"{names}.position_embeddings.weight"][: ids.shape[1]], 1e-12)
        x = self._dense("bert.encoder.embedding_hidden_mapping_in", x)
        layer = "bert.encoder.albert_layer_groups.0.albert_layers.0"
        for _ in range(12):
            q, k, v = (
                self._dense(f"{layer}.attention.{part}", x).reshape(1, -1, 12, 64).transpose(0, 2, 1, 3)
                for part in ("query", "key", "value")
            )
            y = mx.fast.scaled_dot_product_attention(q, k, v, scale=64**-0.5).transpose(0, 2, 1, 3).reshape(x.shape)
            x = self._norm(f"{layer}.attention.LayerNorm", self._dense(f"{layer}.attention.dense", y) + x, 1e-12)
            y = self._dense(f"{layer}.ffn", x)
            y = 0.5 * y * (1 + mx.tanh((2 / mx.pi) ** 0.5 * (y + 0.044715 * y**3)))
            x = self._norm(f"{layer}.full_layer_layer_norm", self._dense(f"{layer}.ffn_output", y) + x, 1e-12)
        return self._dense("bert_encoder", x)

    def _durations(self, x: mx.array, manner: mx.array) -> mx.array:
        beside = mx.broadcast_to(manner, (*x.shape[:2], manner.size))
        for i in (0, 2, 4):
            x = self._both_ways(f"predictor.text_encoder.lstms.{i}", mx.concatenate([x, beside], axis=-1))
            x = self._styled(f"predictor.text_encoder.lstms.{i + 1}", x, manner, axis=-1)
        return mx.concatenate([x, beside], axis=-1)

    def _curve(self, name: str, x: mx.array, manner: mx.array) -> mx.array:
        for i in range(3):
            x = self._block(f"predictor.{name}.{i}", x, manner, doubles=i == 1)
        return self._conv(f"predictor.{name}_proj", x)

    def _letters(self, ids: mx.array) -> mx.array:
        x = self._w["text_encoder.embedding.weight"][ids]
        for i in range(3):
            x = _leaky(self._norm(f"text_encoder.cnn.{i}.1", self._conv(f"text_encoder.cnn.{i}.0", x), 1e-5), 0.2)
        return self._both_ways("text_encoder.lstm", x)

    # --- The sound ---

    def _shape(self, letters: mx.array, pitch: mx.array, force: mx.array, tone: mx.array) -> mx.array:
        pitch, force = self._conv("decoder.F0_conv", pitch, stride=2), self._conv("decoder.N_conv", force, stride=2)
        x = self._block("decoder.encode", mx.concatenate([letters, pitch, force], axis=-1), tone)
        letters = self._conv("decoder.asr_res.0", letters)
        for i in range(4):
            x = mx.concatenate([x, letters, pitch, force], axis=-1)
            x = self._block(f"decoder.decode.{i}", x, tone, doubles=i == 3)
        return x

    def _sound(self, x: mx.array, pitch: mx.array, tone: mx.array) -> mx.array:
        name = "decoder.generator"
        hum = _spectrum(self._hum(pitch))
        for i in range(2):
            bias = self._w[f"{name}.ups.{i}.bias"]
            x = mx.conv1d(_leaky(x, 0.1), self._w[f"{name}.ups.{i}.weight"], padding=1).reshape(1, -1, len(bias)) + bias
            if i == 1:
                x = mx.concatenate([x[:, 1:2], x], axis=1)
            y = self._conv(f"{name}.noise_convs.{i}", hum, stride=(6, 1)[i], pad=(3, 0)[i])
            x = x + self._waves(f"{name}.noise_res.{i}", y, tone)
            total = mx.zeros_like(x)
            for j in range(3 * i, 3 * i + 3):
                total = total + self._waves(f"{name}.resblocks.{j}", x, tone)
                mx.eval(total)
            x = total / 3
        x = self._conv(f"{name}.conv_post", _leaky(x, 0.01))[0]
        half = _WAVE // 2 + 1
        size, turn = mx.exp(x[:, :half]), mx.sin(x[:, half:])
        return _joined(mx.fft.irfft(size * (mx.cos(turn) + 1j * mx.sin(turn)), n=_WAVE) * _WINDOW)

    def _hum(self, pitch: mx.array) -> mx.array:
        """What the vocal cords do: a tone with its overtones, or a hiss."""
        turns = (pitch[:, None] * mx.arange(1, _HARMONICS + 1) / RATE) % 1 * _STEP
        # Whole turns make no difference, and left out they leave room for the exact place.
        there = mx.cumsum(turns % 1, axis=0)
        place = mx.clip((mx.arange(len(pitch) * _STEP) + 0.5) / _STEP - 0.5, 0, len(pitch) - 1)
        first = mx.floor(place).astype(mx.int32)
        way = (place - first)[:, None] * turns[mx.minimum(first + 1, len(pitch) - 1)]
        is_tone = mx.repeat(pitch > 10, _STEP)[:, None]
        tones = 0.1 * mx.sin(2 * mx.pi * (there[first] + way)) * is_tone
        hiss = mx.where(is_tone, 0.003, 0.1 / 3) * mx.random.normal(tones.shape)
        return mx.tanh(self._dense("decoder.generator.m_source.l_linear", tones + hiss))[:, 0]


def _spectrum(x: mx.array) -> mx.array:
    half = _WAVE // 2
    x = mx.concatenate([x[1 : half + 1][::-1], x, x[-half - 1 : -1][::-1]])
    waves = mx.as_strided(x, ((len(x) - _WAVE) // _HOP + 1, _WAVE), (_HOP, 1))
    parts = mx.fft.rfft(waves * _WINDOW)
    return mx.concatenate([mx.abs(parts), mx.arctan2(parts.imag, parts.real)], axis=-1)[None]


def _joined(waves: mx.array) -> mx.array:
    """Lays the short waves over each other."""
    count, often = len(waves), _WAVE // _HOP
    parts = waves.reshape(count, often, _HOP)
    weight = (_WINDOW**2).reshape(often, _HOP)
    total, weights = mx.zeros((count + often - 1, _HOP)), mx.zeros((count + often - 1, _HOP))
    for i in range(often):
        total[i : i + count] += parts[:, i]
        weights[i : i + count] += weight[i]
    edge = often // 2
    return (total[edge : 1 - edge] / mx.maximum(weights[edge : 1 - edge], 1e-8)).reshape(-1)[: _HOP * (count - 1)]
