"""The small model that guesses the next tokens for the large one.

It was trained for exactly this large model. It looks at what some of the large model's layers
have computed, and fills in a whole block of tokens at once. The network itself comes from
mlx-vlm (MIT). Here the context is taken up apart from the guessing, so that it can be kept,
marked and rolled back together with the large model's own state.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import mlx.core as mx
import mlx.nn as nn
from mlx.utils import tree_map

from . import verification
from .best import best
from .state import State
from .window import Window

# Goes from each guess to the best next one: what speaks for a candidate itself, and for it behind the last one.
# The number of places is no part of the template, or each new one would have to be compiled first.
_walk = mx.fast.metal_kernel(
    name="hypergravity_walk", input_names=["alone", "first", "pairs"], output_names=["path"],
    source=r"""
        uint last = 0;
        for (uint place = 0; place < uint(alone_shape[0]); ++place) {
            float most = -INFINITY;
            uint now = 0;
            for (uint n = 0; n < CHOICES; ++n) {
                const float edge = place ? float(pairs[((place - 1) * CHOICES + last) * CHOICES + n]) : float(first[n]);
                const float score = float(alone[place * CHOICES + n]) + edge;
                if (score > most) { most = score; now = n; }
            }
            path[place] = last = now;
        }
    """,
)


_SMALLER = 16


class Helper:
    def __init__(self, folder: Path, network: Any, *, pack: bool = False) -> None:
        from mlx_vlm.speculative.drafters.dflash2 import dflash2
        from mlx_vlm.speculative.drafters.dflash2.config import DFlash2Config

        if not hasattr(dflash2, "_convolve"):
            # Many small steps, always the same ones.
            dflash2._convolve = dflash2._grouped_dynamic_convolve
            dflash2._grouped_dynamic_convolve = mx.compile(dflash2._convolve)
        about = json.loads((folder / "config.json").read_text("utf-8"))
        self._config = config = DFlash2Config.from_dict(about)
        self._net = net = dflash2.DFlash2DraftModel(config)
        weights: dict[str, mx.array] = {}
        for file in sorted(folder.glob("*.safetensors")):
            weights |= mx.load(str(file))
        weights = net.sanitize(_from_int4(weights))
        packed = {name.removesuffix(".scales") for name in weights if name.endswith(".scales")}
        if packed:
            how = about.get("quantization") or {}
            nn.quantize(
                net, group_size=how.get("group_size", 64), bits=how.get("bits", 4),
                class_predicate=lambda path, _: path in packed,
            )
        net.load_weights(list(weights.items()))
        net.eval()
        net.bind(network)
        # What the layers add up gets too large for 16 bits in the last ones. Each of them first brings it to its size,
        # so with a sixteenth of everything the guesses are the same.
        net.embed_scale /= _SMALLER
        norms = [net.norm, *(norm for layer in net.layers for norm in (layer.input_layernorm, layer.post_attention_layernorm))]
        for norm in norms:
            norm.eps /= _SMALLER**2
        for layer in net.layers:
            for part in (layer.self_attn.o_proj, layer.mlp.down_proj):
                for name in ("scales", "biases") if "scales" in part else ("weight",):
                    part[name] = part[name] / _SMALLER
        # In the kind of numbers the large model computes in. When both kinds of 16 bits meet, MLX goes on in 32, and
        # a guess takes twice as long.
        table = net.embed_tokens
        kind = getattr(table, "scales", table.weight).dtype
        own = {name: part for name, part in net.parameters().items() if name not in ("embed_tokens", "lm_head")}
        net.update(tree_map(lambda a: a.astype(kind) if mx.issubdtype(a.dtype, mx.floating) else a, own))
        if pack and not packed:
            # Only the helper's projections. The vocabulary belongs to the large model.
            def projection(path: str, layer: nn.Module) -> bool:
                return path.split(".")[0] in own and isinstance(layer, nn.Linear) and layer.weight.shape[1] % 64 == 0

            nn.quantize(net, group_size=64, bits=4, class_predicate=projection)
        mx.eval(net.parameters())
        # Layers of the large model whose output it looks at.
        self.wanted = tuple(config.target_layer_ids)
        # The most tokens it can guess at once.
        self.most = config.block_size - 1
        # How many tokens it looks back.
        self.window = (config.sliding_window or 4096) - 1

    def caches(self) -> list[Window]:
        return [Window(self.window) for _ in self._net.layers]

    def follow(self, state: State, seen: list[mx.array]) -> None:
        """Takes up what the large model computed for the tokens it has just read."""
        new = seen[0].shape[1]
        begin = state.length - new
        skipped = max(0, new - self.window)
        hidden = mx.concatenate([layer[:, skipped:] for layer in seen], axis=-1)
        hidden = self._net.hidden_norm(self._net.fc(hidden))
        for layer, cache in zip(self._net.layers, state.helper, strict=True):
            if skipped or cache.offset != begin:
                # There is a hole before this. It goes on without what it had.
                cache.clear(begin + skipped)
            keys, values = _keys_and_values(layer.self_attn, hidden)
            cache.update_and_fetch(self._turn(layer, keys, cache.offset), values)

    def skip(self, state: State) -> None:
        """So much more follows that nothing of this would be left."""
        for cache in state.helper:
            cache.clear(state.length)

    def guess(self, state: State, token: mx.array, count: int) -> mx.array:
        """The `count` tokens after this one, which was written but not read yet."""
        hidden = self._hidden(state, token, count)
        return self._path(hidden, self._net._logits(hidden), token.reshape(1)).astype(token.dtype)

    def can_branch(self) -> bool:
        return self.most >= verification.ROWS - 1 and self._net.candidate_selector.top_k == 16

    def tree(self, state: State, token: mx.array) -> verification.Tree:
        hidden = self._hidden(state, token, verification.ROWS - 1)
        return verification.expand(token, *self._candidates(hidden, self._net._logits(hidden), token))

    def _hidden(self, state: State, token: mx.array, count: int) -> mx.array:
        net, config = self._net, self._config
        block = mx.concatenate([token.reshape(1), mx.full((count,), config.mask_token_id, token.dtype)])[None]
        hidden = net._embed_input_tokens(block)
        for layer, cache in zip(net.layers, state.helper, strict=True):
            hidden = layer._forward(hidden, lambda x, layer=layer, cache=cache: self._attend(layer, x, cache))
        return net.norm(hidden)[:, 1:]

    def _path(self, hidden: mx.array, logits: mx.array, token: mx.array) -> mx.array:
        """The best words for each place, and of those the ones that go well behind each other."""
        selector = self._net.candidate_selector
        if mx.default_device() != mx.gpu:
            return selector.select(hidden, logits, token, lambda scores: mx.argmax(scores, axis=-1))[0]
        words, alone, first, pairs = self._candidates(hidden, logits, token)
        places, choices = words.shape
        steps = _walk(
            inputs=[alone, first, pairs], template=[("CHOICES", choices)],
            grid=(1, 1, 1), threadgroup=(1, 1, 1), output_shapes=[(places,)], output_dtypes=[mx.uint32],
        )[0]
        return mx.take_along_axis(words, steps[:, None], axis=-1)[:, 0]

    def _candidates(
        self, hidden: mx.array, logits: mx.array, token: mx.array,
    ) -> tuple[mx.array, mx.array, mx.array, mx.array]:
        selector = self._net.candidate_selector
        words, alone = best(logits[0], selector.top_k)
        places, choices = words.shape
        about = selector.hidden_projection(hidden)[0]
        after = selector.successor_codebook(words) * about[:, None]
        before = selector.predecessor_codebook(mx.concatenate([token.astype(words.dtype), words[:-1].reshape(-1)]))
        first = (after[0] @ before[0]).astype(mx.float32)
        pairs = before[1:].reshape(places - 1, choices, -1) @ after[1:].swapaxes(-1, -2) if places > 1 else mx.zeros((1, 1, 1))
        return words, alone.astype(mx.float32), first, pairs.astype(mx.float32)

    def _attend(self, layer: Any, x: mx.array, cache: Window) -> mx.array:
        """Each token of the block looks at what was said before, and at the whole block."""
        attention = layer.self_attn
        size = x.shape[1]
        queries = attention.q_norm(attention.q_proj(x).reshape(1, size, attention.n_heads, -1)).transpose(0, 2, 1, 3)
        keys, values = _keys_and_values(attention, x)
        queries, keys = (self._turn(layer, a, cache.offset) for a in (queries, keys))
        if cache.keys is not None:
            first = max(0, cache._idx - self.window)
            keys = mx.concatenate([cache.keys[..., first : cache._idx, :], keys], axis=2)
            values = mx.concatenate([cache.values[..., first : cache._idx, :], values], axis=2)
        out = mx.fast.scaled_dot_product_attention(queries, keys, values, scale=attention.scale, mask=None)
        return attention.o_proj(out.transpose(0, 2, 1, 3).reshape(1, size, -1))

    def _turn(self, layer: Any, x: mx.array, position: int) -> mx.array:
        return self._net.rope(x, offset=position) if layer.use_rope else x


def _keys_and_values(attention: Any, x: mx.array) -> tuple[mx.array, mx.array]:
    shape = (1, x.shape[1], attention.n_kv_heads, -1)
    keys, values = attention.k_norm(attention.k_proj(x).reshape(shape)), attention.v_proj(x).reshape(shape)
    return keys.transpose(0, 2, 1, 3), values.transpose(0, 2, 1, 3)


def _from_int4(weights: dict[str, mx.array]) -> dict[str, mx.array]:
    """Meta packs its helper for 4-bit models in a form of its own.

    A weight is (number + offset) * scale there, for each 256 of a row. For MLX it is
    number * scale + bias, for each 64. The numbers lie in the same order.
    """
    result: dict[str, mx.array] = {}
    for name, value in weights.items():
        plain, _, part = name.rpartition(".")
        if part == "weight_packed":
            result[f"{plain}.weight"] = mx.view(value, mx.uint32)
        elif part == "weight_scale":
            offset = weights[f"{plain}.weight_offset"].astype(mx.float32)
            scale = value.astype(mx.float32)
            result[f"{plain}.scales"] = mx.repeat(scale, 4, axis=1).astype(value.dtype)
            result[f"{plain}.biases"] = mx.repeat(offset * scale, 4, axis=1).astype(value.dtype)
        elif part != "weight_offset":
            result[name] = value
    return result
