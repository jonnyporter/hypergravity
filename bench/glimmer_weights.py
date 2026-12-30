"""Compare the language tensors in the published Glimmer INT4 model and its MLX conversion."""

from __future__ import annotations

import argparse
import json
import struct
from pathlib import Path
from typing import NamedTuple

import numpy as np


class Tensor(NamedTuple):
    path: Path
    offset: int
    size: int
    shape: tuple[int, ...]
    dtype: str

    def half(self) -> np.ndarray:
        if self.dtype != "F16" or self.size != 2 * np.prod(self.shape):
            raise ValueError(f"Expected FP16 metadata in {self.path}")
        return np.memmap(self.path, mode="r", dtype="<f2", shape=self.shape, offset=self.offset)


def tensors(folder: Path) -> dict[str, Tensor]:
    found = {}
    for path in sorted(folder.glob("model*.safetensors")):
        with path.open("rb") as stream:
            length, = struct.unpack("<Q", stream.read(8))
            if not 0 < length <= 100_000_000:
                raise ValueError(f"Invalid safetensors header in {path}")
            header = json.loads(stream.read(length))
        size = path.stat().st_size
        for key, value in header.items():
            if key == "__metadata__":
                continue
            start, stop = value["data_offsets"]
            if key in found or not 0 <= start < stop <= size - length - 8:
                raise ValueError(f"Invalid tensor {key} in {path}")
            found[key] = Tensor(path, 8 + length + start, stop - start, tuple(value["shape"]), value["dtype"])
    return found


def same_bytes(left: Tensor, right: Tensor) -> bool:
    if left.size != right.size:
        return False
    with left.path.open("rb") as one, right.path.open("rb") as two:
        one.seek(left.offset)
        two.seek(right.offset)
        remaining = left.size
        while remaining:
            block = min(remaining, 8 * 1024**2)
            if one.read(block) != two.read(block):
                return False
            remaining -= block
    return True


def compare(original: Path, converted: Path) -> None:
    source = tensors(original)
    target = {k: v for k, v in tensors(converted).items() if k.startswith("language_model.")}
    names = {"weight_packed": "weight", "weight_scale": "scales", "weight_offset": "biases"}
    matrices = matched = 0
    for name, tensor in source.items():
        if not name.startswith(("model.language_model.", "lm_head.")):
            continue
        key = name.replace("model.language_model.", "language_model.model.", 1)
        if key.startswith("lm_head."):
            key = "language_model." + key
        layer, part = key.rsplit(".", 1)
        other = target.pop(layer + "." + names.get(part, part))
        if part in ("weight_scale", "weight_offset"):
            expected = tensor.half()
            if part == "weight_offset":
                scales = source[name.removesuffix("offset") + "scale"].half()
                expected = (expected.astype(np.float32) * scales.astype(np.float32)).astype(np.float16)
            actual = other.half()
            same = all(np.array_equal(expected, actual[:, i::4]) for i in range(4))
        elif part == "weight_packed":
            same = (
                tensor.dtype == "U8" and other.dtype == "U32"
                and tensor.shape == (other.shape[0], other.shape[1] * 4)
                and same_bytes(tensor, other)
            )
            matrices += 1
        else:
            same = tensor.dtype == other.dtype and tensor.shape == other.shape and same_bytes(tensor, other)
        if not same:
            raise ValueError(f"Weight mismatch at {name}")
        matched += 1
    if target or matched != 1463 or matrices != 418:
        raise ValueError(f"Unexpected Glimmer inventory. Matched {matched}, matrices {matrices}, extra {len(target)}")
    print(f"Matched {matched} language tensors, including {matrices} packed matrices.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("int4", type=Path)
    parser.add_argument("mlx", type=Path)
    args = parser.parse_args()
    compare(args.int4, args.mlx)
