"""Pictures in a conversation.

For a model a picture is a row of many tokens that all look the same, and what they mean comes from
the part of the network that sees. Here each of them is a number below zero instead, which says
which picture it is and which part of it. So a conversation with pictures is compared, kept and
taken up again like any other. How each family wants its pictures is the same as in mlx-vlm (MIT)
and Transformers (Apache 2.0).
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import io
import itertools
import math
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import mlx.core as mx
import numpy as np

from .prompt import FIRST, PLACES, Message, Unreadable
from .state import Spot
from .watch import Watch

_NAME = re.compile("\ue000([0-9a-f]+)\ue001")


@dataclass
class Picture:
    data: bytes
    rows: int
    columns: int
    # What the network makes of it: some thousand numbers for each token.
    seen: mx.array | None = None


class Eyes:
    """The part of a model that sees. It is brought into memory with the first picture."""

    def __init__(self, network: Any, way: _Way, name: str) -> None:
        self._network, self._way = network, way
        self._token = network.config.image_token_id
        # What the template of this family writes for a picture.
        self.name = name
        tower = network.vision_tower
        # Take the list while all layers are still visible as modules.
        self._weights = tower.parameters()
        holder, part = next((m, n) for m in tower.modules() for n in ("layers", "blocks") if n in m)
        self._watch = Watch(holder[part])
        self._pictures: dict[int, Picture] = {}
        if way.looks_both_ways:
            _look_both_ways(network.language_model.model)

    def prepare(self) -> None:
        """Bring the weights into memory while the hands take the first picture."""
        if self._weights:
            mx.async_eval(self._weights)
            self._weights = {}

    def look(self, messages: list[Message]) -> list[Message]:
        """The same messages, with a name for each picture. They are kept until the next time."""
        before, self._pictures = self._pictures, {}

        def named(part: Any) -> Any:
            if not isinstance(part, dict) or part.get("type") != "image_url":
                return part
            data = _data(part["image_url"]["url"])
            number = int(hashlib.sha256(data).hexdigest()[:11], 16)
            if (picture := self._pictures.get(number) or before.get(number)) is None:
                picture = Picture(data, *self._way.shape(*_size(data)))
            self._pictures[number] = picture
            return {"type": "image", "name": f"{number:x}"}

        return [
            {**message, "content": [named(part) for part in message["content"]]}
            if isinstance(message.get("content"), list)
            else message
            for message in messages
        ]

    def encode(self, text: str, encode: Callable[[str], list[int]]) -> list[int]:
        """The tokens of a text with names of pictures in it."""
        tokens: list[int] = []
        for n, part in enumerate(_NAME.split(text)):
            if n % 2:
                number = int(part, 16)
                picture = self._pictures[number]
                first = -(number * PLACES + FIRST)
                tokens += [
                    *self._way.before,
                    *range(first, first - picture.rows * picture.columns, -1),
                    *self._way.after,
                ]
            elif part:
                tokens += encode(part)
        return tokens

    def meaning(self, tokens: Sequence[int], told: Callable[[], None]) -> tuple[mx.array, dict[str, Any], list[Spot]]:
        """These tokens as the language model wants them, and the pictures that begin among them.

        `told` is called many times while it looks at a picture, and may raise something to stop it.
        """
        ids = mx.array([[self._token if token < 0 else token for token in tokens]])
        words = self._network.get_input_embeddings(ids)
        hidden, spots, at = words.inputs_embeds, [], 0
        while at < len(tokens):
            if tokens[at] >= 0:
                at += 1
                continue
            number, place = divmod(-tokens[at] - FIRST, PLACES)
            picture = self._pictures[number]
            some = self._see(picture, told)[place : place + len(tokens) - at]
            hidden[0, at : at + len(some)] = some.astype(hidden.dtype)
            if place == 0:
                spots.append(Spot(at, picture.rows, picture.columns))
            at += len(some)
        given = {"inputs_embeds": hidden}
        if getattr(words, "per_layer_inputs", None) is not None:
            given["per_layer_inputs"] = words.per_layer_inputs
        if self._way.looks_both_ways:
            given["mm_token_type_ids"] = (ids == self._token).astype(mx.int32)
        return ids, given, spots

    def _see(self, picture: Picture, told: Callable[[], None]) -> mx.array:
        if picture.seen is None:
            self._watch.begin(lambda share: told())
            try:
                seen = self._way.see(self._network, _open(picture.data, self._way.keeps_holes), picture)
                mx.eval(seen)
            finally:
                self._watch.end()
            picture.seen = seen.reshape(-1, seen.shape[-1])
            assert len(picture.seen) == picture.rows * picture.columns
        return picture.seen

    def rest(self) -> None:
        """What was seen is in the conversation now."""
        for picture in self._pictures.values():
            picture.seen = None


# --- The files ---------------------------------------------------------------------------------


def _data(url: str) -> bytes:
    kind, _, data = url.partition(",")
    try:
        if kind.startswith("data:") and kind.endswith(";base64"):
            return base64.b64decode(data, validate=True)
    except binascii.Error:
        pass
    raise Unreadable


def _load(data: bytes) -> Any:
    from PIL import Image

    try:
        return Image.open(io.BytesIO(data))
    except (OSError, ValueError, Image.DecompressionBombError) as why:
        raise Unreadable from why


def _size(data: bytes) -> tuple[int, int]:
    """Width and height, as a person sees it. Photos often lie on their side in the file."""
    image = _load(data)
    return image.size[::-1] if image.getexif().get(0x0112, 1) >= 5 else image.size


def _open(data: bytes, keeps_holes: bool) -> Any:
    from PIL import Image, ImageOps

    try:
        image = ImageOps.exif_transpose(_load(data))
        if not image.has_transparency_data:
            return image.convert("RGB")
        image = image.convert("RGBA")
    except (OSError, ValueError, SyntaxError) as why:
        raise Unreadable from why
    if keeps_holes:
        return image
    # What is behind a window or an icon is white, not black.
    return Image.alpha_composite(Image.new("RGBA", image.size, "white"), image).convert("RGB")


# --- What each family wants ----------------------------------------------------------------------


class _Way:
    """How large a picture of this family is, in tokens, and how the network gets it."""

    # The tokens before and behind each picture that the template does not write.
    before: tuple[int, ...] = ()
    after: tuple[int, ...] = ()
    looks_both_ways = False
    keeps_holes = False

    def __init__(self, settings: dict[str, Any]) -> None:
        self.patch = int(settings.get("patch_size") or 16)

    def shape(self, width: int, height: int) -> tuple[int, int]:
        raise NotImplementedError

    def see(self, network: Any, image: Any, picture: Picture) -> mx.array:
        raise NotImplementedError

    def _numbers(self, image: Any, picture: Picture, side: int, resample: int) -> np.ndarray:
        """The picture in its new size, as (3, height, width) from 0 to 1."""
        size = (picture.columns * side, picture.rows * side)
        image = image if image.size == size else image.resize(size, resample=resample)
        return np.asarray(image, np.float32).transpose(2, 0, 1) * np.float32(1 / 255)


class _Muse(_Way):
    def __init__(self, settings: dict[str, Any], before: int, after: int) -> None:
        super().__init__({"patch_size": 14} | settings)
        self.before, self.after = (before,), (after,)
        self._most = int(settings.get("max_image_tokens") or 4096)

    def shape(self, width: int, height: int) -> tuple[int, int]:
        high, wide = height / (2 * self.patch), width / (2 * self.patch)
        if high * wide > self._most:
            ratio = wide / high
            high = math.sqrt(self._most / ratio)
            wide = high * ratio
        near = set(itertools.product((math.floor(high), math.ceil(high)), (math.floor(wide), math.ceil(wide))))
        fitting = [
            (rows, columns) for rows, columns in near if rows >= 1 and columns >= 1 and rows * columns <= self._most
        ]
        return min(
            fitting or [(max(1, round(high)), max(1, round(wide)))],
            key=lambda grid: abs(grid[0] / grid[1] - height / width),
        )

    def see(self, network: Any, image: Any, picture: Picture) -> mx.array:
        side, rows, columns = self.patch, 2 * picture.rows, 2 * picture.columns
        # 1 is Lanczos.
        x = (self._numbers(image, picture, 2 * side, 1) - 0.5) / 0.5
        patches = x.reshape(3, rows, side, columns, side).transpose(1, 3, 0, 2, 4)
        # The network was made for films too, and gets the picture as two frames.
        patches = np.repeat(patches[:, :, None], 2, axis=2).reshape(rows * columns, -1)
        return network._encode_vision(mx.array(patches), mx.array([[1, rows, columns]]))


class _Gemma(_Way):
    def __init__(self, settings: dict[str, Any], before: int, after: int, looks_both_ways: bool) -> None:
        super().__init__(settings)
        self.before, self.after, self.looks_both_ways = (before,), (after,), looks_both_ways
        self._pool = int(settings.get("pooling_kernel_size") or 3)
        self._most = int(settings.get("max_soft_tokens") or 280)

    def shape(self, width: int, height: int) -> tuple[int, int]:
        """The largest with these proportions that has no more tokens. Small pictures grow too."""
        side = self.patch * self._pool
        factor = math.sqrt(self._most * side * side / (height * width))
        rows, columns = math.floor(factor * height / side), math.floor(factor * width / side)
        if not rows:
            return 1, min(max(1, width // height), self._most)
        if not columns:
            return min(max(1, height // width), self._most), 1
        return rows, columns

    def see(self, network: Any, image: Any, picture: Picture) -> mx.array:
        # 3 is bicubic.
        return network.encode_image(mx.array(self._numbers(image, picture, self.patch * self._pool, 3))[None])


class _Qwen(_Way):
    def __init__(self, settings: dict[str, Any]) -> None:
        super().__init__(settings)
        size = settings.get("size") or {}
        self._least = int(settings.get("min_pixels") or size.get("shortest_edge") or 65536)
        self._most = int(settings.get("max_pixels") or size.get("longest_edge") or 16777216)

    def shape(self, width: int, height: int) -> tuple[int, int]:
        side = 2 * self.patch
        rows, columns = round(height / side), round(width / side)
        if rows * columns * side * side > self._most:
            shrink = math.sqrt(height * width / self._most)
            rows, columns = (max(1, math.floor(length / shrink / side)) for length in (height, width))
        elif rows * columns * side * side < self._least:
            grow = math.sqrt(self._least / (height * width))
            rows, columns = (math.ceil(length * grow / side) for length in (height, width))
        return rows, columns

    def see(self, network: Any, image: Any, picture: Picture) -> mx.array:
        side, rows, columns = self.patch, picture.rows, picture.columns
        x = (self._numbers(image, picture, 2 * side, 3) - 0.5) / 0.5
        # Four patches that become one token stand behind each other.
        patches = x.reshape(3, rows, 2, side, columns, 2, side).transpose(1, 4, 2, 5, 0, 3, 6)
        patches = np.repeat(patches[..., None, :, :], 2, axis=-3).reshape(4 * rows * columns, -1)
        kind = network.vision_tower.patch_embed.proj.weight.dtype
        return network.vision_tower(mx.array(patches).astype(kind), mx.array([[1, 2 * rows, 2 * columns]]))[0]


class _Inkling(_Way):
    """Takes every picture in its own size, and fills up the last row and column."""

    keeps_holes = True

    def __init__(self, settings: dict[str, Any]) -> None:
        super().__init__({"patch_size": (settings.get("size") or {}).get("height") or 40})

    def shape(self, width: int, height: int) -> tuple[int, int]:
        return math.ceil(height / self.patch), math.ceil(width / self.patch)

    def see(self, network: Any, image: Any, picture: Picture) -> mx.array:
        x, side = np.asarray(image), self.patch
        height, width, colours = x.shape
        if colours == 4:
            down, across = np.indices((height, width))
            behind = np.where((down // 8 + across // 8) % 2 == 0, 204, 153)[..., None]
            deep = x.astype(np.int32)
            x = (deep[..., :3] * deep[..., 3:] + behind * (255 - deep[..., 3:]) + 127) // 255
        full = np.full((picture.rows * side, picture.columns * side, 3), -1, np.float32)
        full[:height, :width] = x
        full = (full * np.float32(1 / 255) - 0.5) / 0.5
        patches = (
            full.reshape(picture.rows, side, picture.columns, side, 3)
            .transpose(0, 2, 1, 3, 4)
            .reshape(-1, side, side, 3)
        )
        return network.vision_tower(mx.array(patches), image_grid_thw=mx.array([[1, picture.rows, picture.columns]]))


def eyes_of(
    network: Any,
    config: dict[str, Any],
    settings: dict[str, Any],
    number: Callable[[str], int | None],
    name: Callable[[int], str],
) -> Eyes | None:
    """Nothing where the model has none, or where we don't know this kind."""
    if getattr(network, "vision_tower", None) is None:
        return None
    family, way = config.get("model_type", ""), None
    if family == "muse_glimmer":
        before, after = number("<|image_start|>"), number("<|image_end|>")
        way = _Muse(settings, before, after) if before is not None and after is not None else None
    elif family == "gemma4":
        both = (config.get("text_config") or {}).get("use_bidirectional_attention") == "vision"
        way = _Gemma(settings, config.get("boi_token_id", 255999), config.get("eoi_token_id", 258882), both)
    elif family in ("qwen3_5", "qwen3_5_moe"):
        way = _Qwen(settings)
    elif family.startswith("inkling2"):
        way = _Inkling(settings)
    return Eyes(network, way, name(network.config.image_token_id)) if way else None


def _look_both_ways(model: Any) -> None:
    """Every token of a picture looks at all the others of it, also at those behind it.

    The library does that only for pictures at the very beginning of a conversation.
    """
    from mlx_vlm.models.base import create_attention_mask

    usual = model._make_masks

    def masks(hidden: mx.array, caches: list[Any], kinds: mx.array | None = None) -> list[Any]:
        if kinds is None:
            return usual(hidden, caches)
        count = hidden.shape[1]
        picture = model._block_sequence_ids_for_mask(kinds)[0]
        together = (picture[:, None] == picture[None]) & (picture[:, None] >= 0)
        made: dict[str, mx.array] = {}
        for layer, cache in zip(model.layers, caches, strict=True):
            if layer.layer_type not in made:
                window = model.window_size if layer.layer_type == "sliding_attention" else None
                mask = create_attention_mask(hidden, cache, window_size=window, return_array=True)
                old = mask.shape[-1] - count
                made[layer.layer_type] = mx.concatenate([mask[..., :old], mask[..., old:] | together], axis=-1)
        return [made[layer.layer_type] for layer in model.layers]

    model._make_masks = masks
