"""Which voices there are, and the files they are made of."""

from __future__ import annotations

from typing import Literal, NamedTuple


class Voice(NamedTuple):
    id: str
    name: str
    english: Literal["american", "british"]
    person: Literal["woman", "man"]


class Part(NamedTuple):
    """One file of the voices: where it is on the site, and what it becomes here."""

    name: str
    path: str
    size: int
    sum: str
    # Its size on this Mac.
    kept: int


class Source(NamedTuple):
    repo: str
    revision: str
    parts: tuple[Part, ...]


VOICES = (
    Voice("af_heart", "Heart", "american", "woman"),
    Voice("af_bella", "Bella", "american", "woman"),
    Voice("af_nova", "Nova", "american", "woman"),
    Voice("am_michael", "Michael", "american", "man"),
    Voice("am_fenrir", "Fenrir", "american", "man"),
    Voice("am_puck", "Puck", "american", "man"),
    Voice("bf_emma", "Emma", "british", "woman"),
    Voice("bm_george", "George", "british", "man"),
)
_SUMS = {
    "af_heart": "2c1c733b0e6576c810e268d3e440c21dea4e0f0131a3ba4cfc98d7fe6136d094",
    "af_bella": "112d310468cbb3cf23404d3d0b50ad3adf017b87bf38bf9edd15f4ad572df6a3",
    "af_nova": "242b9a0a01eac1ac2865c69fc617a756b20d86df82d5fae3970533e2312ca50e",
    "am_michael": "3940147ded35deba0bb52e8132f89b719298e0520258c34584358aa5a24da2ea",
    "am_fenrir": "9abed964b906c4cae6f404d9849e76260689aea862bc6ca85fc3f5207ba96538",
    "am_puck": "9a8c2e56413bd2063f814cb4c3885fc425876157369117c3f8258d03c8a9ad89",
    "bf_emma": "8878a75a6661305849eeb1d6293a7177250193616e161b4c3100636434dfe69f",
    "bm_george": "a3d9b8995cbbe5536f954b6be2a0f1f312f077118ba0d4d2178fc41dc8306672",
}
# Kokoro by hexgrad (Apache License 2.0), in the form for MLX. Always exactly these files.
KOKORO = Source("mlx-community/Kokoro-82M-bf16", "a71e4d38b236d968966a2002c4c895dbd12b1c3c", (
    Part("model", "kokoro-v1_0.safetensors", 327_115_152,
         "4e9ecdf03b8b6cf906070390237feda473dc13327cb8d56a43deaa374c02acd8", 165_318_472),
    *(Part(voice.id, f"voices/{voice.id}.safetensors", 522_320, _SUMS[voice.id], 261_224) for voice in VOICES),
))
