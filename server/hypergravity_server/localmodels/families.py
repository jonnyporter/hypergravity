"""Which families of models our two engines can run, and which files are no chat models at all."""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

# What llama.cpp 1.2.0 knows and a person can talk to, from its src/llama-arch.cpp. Families for
# speech, search and guessing ahead are left out. `test_local_models.py` compares the list with a
# checkout of llama.cpp, where there is one.
LLAMA_FAMILIES = frozenset(
    """
    llama llama4 deci falcon grok gpt2 gptj gptneox mpt baichuan starcoder refact bloom stablelm
    qwen qwen2 qwen2moe qwen2vl qwen3 flint qwen3moe clover_moe qwen3next qwen3vl qwen3vlmoe qwen35
    qwen35moe qwen4exp phi2 phi3 phimoe plamo plamo2 plamo3 codeshell orion internlm2 minicpm
    minicpm3 minicpm5_moe gemma gemma2 gemma3 gemma3n gemma4 starcoder2 mamba mamba2 maple jamba
    falcon-h1 xverse command-r cohere2 cohere2moe dbrx olmo olmo2 olmoe muse-glimmer muse-spark
    openelm arctic deepseek deepseek2 deepseek32 deepseek4 deepseek41 xing4_0 chatglm glm4 glm4moe
    glm-dsa glm5-next bitnet jais jais2 nemotron nemotron_h nemotron_h_moe metis16 exaone exaone4
    exaone-moe rwkv6 rwkv6qwen2 rwkv7 arwkv7 granite granitemoe granitehybrid graniteswitch
    granite_swa chameleon plm bailingmoe bailingmoe2 bailingmoe3 dots1 dots3note arcee afmoe laguna
    ernie4_5 ernie4_5-moe hunyuan-moe hunyuan-dense hunyuan_vl hy_v3 hy_v4 hy_v4_flash smollm3
    gpt-oss lfm2 lfm2moe lfm3 zaya1 smallthinker seed_oss grovemoe apertus minimax-01 minimax-m2
    minimax-m3 hrm_text limite cogvlm pangu-embedded mistral3 mistral4 mistral-large4 mimo2 step35
    spark2_5 maincoder maion-coder kimi-linear kimi-k3 kimi-k31 talkie mellum nanbeige k2-horizon
    beam ergo bienenelfe1 kolibri1 ricursive inkling2 inkling2_loop domynedge
    """.split()
)

# Families where the place of a word is told by how far it is from each other one. llama.cpp has no
# short way for that on Apple's chips, so it needs working memory for each pair of words.
BY_DISTANCE = frozenset({"inkling2", "inkling2_loop"})

# Names for one family that the MLX libraries map to another one.
_MLX_ALSO = {
    "mistral": "llama", "kimi_k2": "deepseek_v3", "minimax_m2": "minimax", "xverse": "llama",
    "falcon_mamba": "mamba", "iquestcoder": "llama", "joyai_llm_flash": "deepseek_v3",
    "inkling2_loop": "inkling2", "inkling_mm_model": "inkling", "muse_spark_open": "muse_spark",
    "nemotron-nas": "nemotron_nas", "lfm2-vl": "lfm2_vl", "cohere2moe": "cohere2_moe",
    "phi-msft": "phixtral", "lille-130m": "lille_130m", "nemotron_h_puzzle": "nemotron_h",
}

SPEECH, PICTURES, SEARCH, HELPER = "speech", "pictures", "search", "helper"

# Told by the name of the family, since such files often look like chat models otherwise.
_OTHER_JOBS = (
    (SPEECH, r"tts|asr|whisper|parakeet|kokoro|moshi|chatterbox|voxtral|wav2vec|wavtoken|vocos|"
             r"codec|musicgen|audio|speech|voice|zonos|bark|encodec|canary|^csm|^sesame|outetts"),
    (SEARCH, r"bert|embed|colqwen|colidefics|rerank|minilm|^t5|t5gemma|^clip|siglip|gliner|"
             r"sentence|encoder|privacy_filter"),
    (PICTURES, r"flux|diffusion|^sd\d|sdxl|z_image|qwen_image|ernie_image|ming_image|vae|^sam\d|"
               r"rfdetr|rt_detr|yolo|depth|dinov|sapiens|ideogram|mage_flow|^clef"),
    (HELPER, r"^mmproj$|^clip$|assistant|dflash|eagle\d|dspark|_mtp$|drafter|speculator|lora"),
)
_OTHER_JOBS_RE = tuple((job, re.compile(words)) for job, words in _OTHER_JOBS)


# How makers call the file that guesses ahead, when they put it beside the model it is for.
AHEAD_RE = re.compile(r"^(mtp|dflash|dspark|eagle3)-", re.IGNORECASE)


def shown(text: str, most: int = 200) -> str:
    """A text that came with a model, as it can be shown: in one line, and without signs that hide
    something or turn the line around."""
    line = "".join(sign if sign.isprintable() else " " for sign in text[: 4 * most])
    return " ".join(line.split())[:most]


def other_job(family: str) -> str:
    """What a family does where it is no chat model, otherwise nothing."""
    name = family.lower()
    if name in ("clip", "mmproj"):
        return HELPER
    return next((job for job, words in _OTHER_JOBS_RE if words.search(name)), "")


@lru_cache(maxsize=4)
def mlx_families(packages: Path) -> frozenset[str]:
    """The families in the MLX libraries at this place. Read from their folders, not run."""
    names: set[str] = set()
    for folder in (packages / "mlx_vlm/models", packages / "mlx_lm/models"):
        try:
            for entry in folder.iterdir():
                if entry.is_dir() and (entry / "__init__.py").exists():
                    names.add(entry.name)
                elif entry.suffix in (".py", ".pyc") and entry.stem != "__init__":
                    names.add(entry.stem)
        except OSError:
            continue
    names |= {name for name, same in _MLX_ALSO.items() if same in names}
    return frozenset(name for name in names if not other_job(name))


# `general.file_type` of a GGUF file, from include/llama.h.
FILE_TYPES = {
    0: "F32", 1: "F16", 2: "Q4_0", 3: "Q4_1", 7: "Q8_0", 8: "Q5_0", 9: "Q5_1", 10: "Q2_K",
    11: "Q3_K_S", 12: "Q3_K_M", 13: "Q3_K_L", 14: "Q4_K_S", 15: "Q4_K_M", 16: "Q5_K_S",
    17: "Q5_K_M", 18: "Q6_K", 19: "IQ2_XXS", 20: "IQ2_XS", 21: "Q2_K_S", 22: "IQ3_XS",
    23: "IQ3_XXS", 24: "IQ1_S", 25: "IQ4_NL", 26: "IQ3_S", 27: "IQ3_M", 28: "IQ2_S", 29: "IQ2_M",
    30: "IQ4_XS", 31: "IQ1_M", 32: "BF16", 36: "TQ1_0", 37: "TQ2_0", 38: "MXFP4", 39: "NVFP4",
    40: "Q1_0", 41: "Q2_0", 42: "F8_E4M3",
}
_QUANT_RE = re.compile(
    r"(?:^|[-_.@])((?:UD-)?(?:IQ\d_[A-Z0-9]+(?:_[A-Z]+)?|Q\d_K(?:_[SMLX]+)?|Q\d_\d|T?Q\d_\d|"
    r"BF16|F16|F32|MXFP4|NVFP4))(?=$|[-_.])",
    re.IGNORECASE,
)


def quant_of(name: str, file_type: object = None) -> str:
    """How strongly the weights are compressed, as makers of GGUF files write it."""
    if match := _QUANT_RE.search(name):
        return match.group(1).upper().removeprefix("UD-")
    return FILE_TYPES.get(file_type, "") if isinstance(file_type, int) else ""


def bits_of(quant: str) -> float:
    if quant.upper() in ("MXFP4", "NVFP4"):
        return 4
    found = re.search(r"\d+", quant)
    return float(found.group()) if found else 0


_PARAMS_RE = re.compile(r"(?:^|[-_ .])(\d+x)?(E?\d+(?:\.\d+)?)B(?:[-_ ]?A(\d+(?:\.\d+)?)B)?(?=$|[-_ .@])", re.IGNORECASE)


def params_of(name: str) -> str:
    """The number of parameters in a name: "30B", "35B-A3B", "8x7B"."""
    found = _PARAMS_RE.search(name)
    if not found:
        return ""
    many, size, active = found.groups()
    return f"{many or ''}{size.upper()}B" + (f"-A{active}B" if active else "")
