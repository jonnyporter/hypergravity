"""Tiny models of random numbers, one for each family. They say nonsense, but always the same."""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

WORDS = 300
SEEN = 298

_QWEN: dict[str, Any] = {
    "hidden_size": 64, "num_hidden_layers": 4, "num_attention_heads": 4, "num_key_value_heads": 2, "head_dim": 16,
    "linear_num_value_heads": 4, "linear_num_key_heads": 4, "linear_key_head_dim": 8, "linear_value_head_dim": 8,
    "linear_conv_kernel_dim": 4, "rms_norm_eps": 1e-6, "vocab_size": WORDS, "max_position_embeddings": 4096,
    "full_attention_interval": 4, "eos_token_id": 299,
    "rope_parameters": {
        "mrope_interleaved": True, "mrope_section": [1, 1, 0], "partial_rotary_factor": 0.25, "rope_theta": 10000000,
        "rope_type": "default",
    },
}
_QWEN_EYES: dict[str, Any] = {
    "depth": 1, "hidden_size": 32, "intermediate_size": 32, "num_heads": 2, "num_position_embeddings": 16,
    "out_hidden_size": 64, "patch_size": 16, "spatial_merge_size": 2, "temporal_patch_size": 2, "in_channels": 3,
}
_QWEN_MARKS = {"image_token_id": SEEN, "video_token_id": 297, "vision_start_token_id": 296, "vision_end_token_id": 295}
_GEMMA: dict[str, Any] = {
    "model_type": "gemma4_text", "hidden_size": 64, "intermediate_size": 96, "num_hidden_layers": 6, "num_attention_heads": 4,
    "num_key_value_heads": 2, "head_dim": 16, "global_head_dim": 32, "sliding_window": 64, "vocab_size": WORDS,
    "vocab_size_per_layer_input": WORDS, "layer_types": ["sliding_attention", "sliding_attention", "full_attention"] * 2,
    "use_double_wide_mlp": False, "final_logit_softcapping": 30.0, "tie_word_embeddings": True,
    "rope_parameters": {
        "full_attention": {"partial_rotary_factor": 0.25, "rope_theta": 1000000.0, "rope_type": "proportional"},
        "sliding_attention": {"rope_theta": 10000.0, "rope_type": "default"},
    },
}
_GEMMA_EYES: dict[str, Any] = {
    "hidden_size": 32, "intermediate_size": 32, "num_hidden_layers": 1, "num_attention_heads": 2, "num_key_value_heads": 2,
    "head_dim": 16, "global_head_dim": 16, "patch_size": 16, "position_embedding_size": 64, "pooling_kernel_size": 3,
    "default_output_length": 280,
}
_GEMMA_MARKS = {"image_token_id": SEEN, "video_token_id": 297, "audio_token_id": 296}

TINY: dict[str, dict[str, Any]] = {
    "muse": {
        "model_type": "muse_glimmer",
        "image_token_id": SEEN, "video_token_id": 297, "out_hidden_size": 128, "projector_hidden_size": 32,
        "text_config": {
            "model_type": "muse_glimmer_text", "vocab_size": WORDS, "hidden_size": 64, "intermediate_size": 96,
            "num_hidden_layers": 6, "num_attention_heads": 4, "num_key_value_heads": 2, "head_dim": 16,
            "sliding_window": 64, "eos_token_id": 299,
        },
        "vision_config": {
            "hidden_size": 32, "intermediate_size": 32, "num_attention_heads": 2, "num_hidden_layers": 1,
            "video_compression_ratio": 4,
        },
    },
    "gemma": {
        "model_type": "gemma4", **_GEMMA_MARKS, "vision_config": _GEMMA_EYES,
        "text_config": {
            **_GEMMA, "attention_k_eq_v": True, "enable_moe_block": True, "hidden_size_per_layer_input": 0,
            "moe_intermediate_size": 48, "num_experts": 8, "top_k_experts": 2, "num_global_key_value_heads": 1,
            "num_kv_shared_layers": 0,
        },
    },
    # Its last layers have no memory of their own, and each layer gets something from each word.
    "small gemma": {
        "model_type": "gemma4", **_GEMMA_MARKS, "vision_config": _GEMMA_EYES,
        "text_config": {**_GEMMA, "hidden_size_per_layer_input": 8, "num_kv_shared_layers": 2},
    },
    "qwen": {
        "model_type": "qwen3_5", **_QWEN_MARKS, "vision_config": _QWEN_EYES,
        "text_config": {**_QWEN, "model_type": "qwen3_5_text", "intermediate_size": 96},
    },
    "qwen with experts": {
        "model_type": "qwen3_5_moe", **_QWEN_MARKS, "vision_config": _QWEN_EYES,
        "text_config": {
            **_QWEN, "model_type": "qwen3_5_moe_text", "moe_intermediate_size": 48, "num_experts": 8,
            "num_experts_per_tok": 2, "shared_expert_intermediate_size": 48,
        },
    },
    "flint": {
        "model_type": "flint", "hidden_size": 64, "intermediate_size": 96, "num_hidden_layers": 5, "num_attention_heads": 4,
        "num_key_value_heads": 2, "head_dim": 16, "vocab_size": WORDS, "sliding_window": 65, "mlp_only_layers": [0],
        "layer_types": ["full_attention", "sliding_attention", "sliding_attention", "full_attention", "sliding_attention"],
        "no_rope_layer_indices": [0, 3], "num_experts": 8, "num_experts_per_tok": 2, "moe_intermediate_size": 48,
        "shared_expert_intermediate_size": 48, "eos_token_id": 299,
    },
    # Goes three times through the layers in the middle, and keeps something of each time.
    "inkling": {
        "model_type": "inkling2_loop", "image_token_id": SEEN, "eos_token_id": 299,
        "text_config": {
            "model_type": "inkling2_loop_text", "hidden_size": 64, "num_hidden_layers": 6, "vocab_size": WORDS,
            "unpadded_vocab_size": WORDS, "num_attention_heads": 4, "num_key_value_heads": 2, "head_dim": 16,
            "swa_num_attention_heads": 4, "swa_num_key_value_heads": 2, "swa_head_dim": 16, "sliding_window_size": 64,
            "local_layer_ids": [0, 1, 2, 4], "d_rel": 4, "rel_extent": 64, "log_scaling_n_floor": 512,
            "intermediate_size": 48, "n_routed_experts": 8, "num_experts_per_tok": 2, "n_layers_per_attn_res_block": 2,
            "loop_config": {"core_start": 2, "core_end": 4, "num_passes": 3, "gate_rank": 4},
        },
        "vision_config": {
            "hidden_size": 32, "num_hidden_layers": 1, "num_attention_heads": 2, "projection_hidden_dim": 32,
            "posemb_grid_size": 8,
        },
    },
}


def write(folder: Path, config: dict[str, Any], network: Any) -> None:
    """The files of such a model."""
    import mlx.core as mx
    from mlx.utils import tree_flatten

    def some(a: Any) -> Any:
        """Norms stay near what they are, else nothing but the last token would count."""
        if not mx.issubdtype(a.dtype, mx.floating):
            return a
        return mx.random.normal(a.shape) * 0.3 if a.ndim > 1 else a + mx.random.normal(a.shape) * 0.05

    mx.random.seed(7)
    named = {name: some(a) for name, a in tree_flatten(network.parameters())}
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "config.json").write_text(json.dumps(config))
    mx.save_safetensors(str(folder / "model.safetensors"), named, {"format": "mlx"})


def machine(folder: Path, family: str) -> Any:
    from importlib import import_module

    from hypergravity_server.localmodels.mlx_worker import machine as machines
    from hypergravity_server.localmodels.mlx_worker.networks import open_networks

    open_networks()
    config = json.loads(json.dumps(TINY[family]))
    package = import_module(f"mlx_vlm.models.{config['model_type'].removesuffix('_loop')}")
    settings = package.ModelConfig.from_dict(json.loads(json.dumps(config)))
    # The library fills in the parts only when it loads a model.
    from mlx_vlm.utils import update_module_configs

    whole = json.loads(json.dumps(config))
    settings = update_module_configs(settings, package, whole, ["text", "vision"])
    write(folder, config, package.Model(settings))
    return machines.Machine(folder, lambda share: None)


def words(count: int, seed: int = 1) -> list[int]:
    dice = random.Random(seed)
    return [dice.randrange(WORDS - 10) for _ in range(count)]
