"""Writes localmodels/suggested.json: the models we show to a person who has none.

    python tools/suggested.py <site-packages with mlx_lm and mlx_vlm>

Asks huggingface.co what each model is and how large, so the app knows it without asking anybody.
The order is that of the makers' and Artificial Analysis' tests for work on code. Run it again when
a better model comes out, and look at what has changed.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parents[1]))

from hypergravity_server.localmodels import families, hub
from hypergravity_server.localmodels.find import Found
from hypergravity_server.localmodels.library import Engines

# For each use the strongest first. A Mac is shown the first one of each use that fits, and no model
# twice. The licences are Apache-2.0, so anybody may use them for work.
_FROM = "lmstudio-community"
MODELS = [
    ("strong", "Muse Glimmer 1.5 30B", ["Muse-Glimmer-1.5-30B-GGUF", "Muse-Glimmer-1.5-30B-MLX-4bit"]),
    ("strong", "Qwen3.8 27B", ["Qwen3.8-27B-GGUF", "Qwen3.8-27B-MLX-4bit"]),
    ("fast", "Qwen4 35B A3B", ["Qwen4-35B-A3B-GGUF", "Qwen4-35B-A3B-MLX-4bit"]),
    ("fast", "Qwen3.6 35B A3B", ["Qwen3.6-35B-A3B-GGUF", "Qwen3.6-35B-A3B-MLX-4bit"]),
    ("all_round", "Qwen3.8 27B", ["Qwen3.8-27B-GGUF", "Qwen3.8-27B-MLX-4bit"]),
    ("all_round", "Gemma 4 12B", ["gemma-4-12B-it-QAT-GGUF", "gemma-4-12B-it-MLX-4bit"]),
    ("small", "Gemma 4 12B", ["gemma-4-12B-it-QAT-GGUF", "gemma-4-12B-it-MLX-4bit"]),
    ("small", "Qwen3.5 9B", ["Qwen3.5-9B-GGUF", "Qwen3.5-9B-MLX-4bit"]),
    ("small", "Qwen3.5 4B", ["Qwen3.5-4B-GGUF", "Qwen3.5-4B-MLX-4bit"]),
    ("tiny", "Qwen3.5 4B", ["Qwen3.5-4B-GGUF", "Qwen3.5-4B-MLX-4bit"]),
    ("tiny", "Gemma 4 E2B", ["gemma-4-E2B-it-GGUF"]),
    ("tiny", "Qwen3.5 2B", ["unsloth/Qwen3.5-2B-GGUF"]),
]
_FILE = Path(hub.__file__).with_name("suggested.json")


def _short(found: Found) -> dict[str, Any]:
    plain = Found("", "").as_dict()
    leave = ("files", "why", "owners", "publisher")
    return {k: v for k, v in found.as_dict().items() if k not in leave and v != plain[k]}


def _worth_it(variants: list[hub.Variant]) -> list[hub.Variant]:
    """One with about four bits and one with eight. All others are there when somebody looks."""
    order = hub._ORDER

    def way(v: hub.Variant) -> int:
        return next((i for i, end in enumerate(order) if v.found.quant.upper().endswith(f"_{end}")), 0)

    chosen = [
        min((v for v in variants if v.found.bits == bits), key=way, default=None) for bits in (4, 8)
    ]
    return [v for v in chosen if v] or variants[:1]


async def main(packages: Path) -> None:
    there = hub.Hub(Engines(mlx_families=families.mlx_families(packages)))
    models = []
    for note, title, repos in MODELS:
        variants, licence = [], ""
        for repo in repos:
            repo = repo if "/" in repo else f"{_FROM}/{repo}"
            try:
                offer = await there.offer(repo)
            except hub.HubError as exc:
                print(f"{repo}: {exc} {exc.status}")
                continue
            if offer is None or offer.gated:
                print(f"{repo}: nothing for our engines")
                continue
            licence = licence or offer.licence
            for v in _worth_it(offer.variants):
                variants.append({"repo": v.repo, "name": v.name, "found": _short(v.found)})
        models.append({"note": note, "title": title, "licence": licence, "variants": variants})
        sizes = ", ".join(f"{v['found']['quant']} {v['found']['size'] / 1e9:.1f}" for v in variants)
        print(f"{note}: {title}, {licence}, {sizes}")
    await there.close()
    _FILE.write_text(json.dumps({"models": models}, indent=1, sort_keys=True) + "\n")


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1])))
