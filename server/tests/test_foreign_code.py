"""Models that name program code of their author: Studio takes one only if MLX has its own program for it, and never runs theirs."""

import json
import threading
from types import SimpleNamespace

import pytest

from studio_server import compatibility, hub, platform_support

# As on the page of mlx-community/Nemotron-Labs-Cascade-3-30B-A3B-MLX-4bit, which has none of these files
AUTO_MAP = {"AutoConfig": "configuration_nemotron_h.NemotronHConfig", "AutoModel": "modeling_nemotron_h.NemotronHForCausalLM",
            "AutoModelForCausalLM": "modeling_nemotron_h.NemotronHForCausalLM"}
NEMOTRON = {
    "architectures": ["NemotronHForCausalLM"], "attention_bias": False, "auto_map": AUTO_MAP, "bos_token_id": 1, "conv_kernel": 4,
    "eos_token_id": [2, 11], "expand": 2, "head_dim": 128, "hidden_size": 2688,
    "hybrid_override_pattern": "MEMEM*EMEMEM*EMEMEM*EMEMEM*EMEMEM*EMEMEMEM*EMEMEMEME", "intermediate_size": 1856,
    "layer_norm_epsilon": 1e-05, "mamba_head_dim": 64, "mamba_num_heads": 64, "mamba_proj_bias": False,
    "max_position_embeddings": 1048576, "mlp_bias": False, "model_type": "nemotron_h", "moe_intermediate_size": 1856,
    "moe_shared_expert_intermediate_size": 3712, "n_group": 1, "n_groups": 8, "n_routed_experts": 128, "n_shared_experts": 1,
    "norm_topk_prob": True, "num_attention_heads": 32, "num_experts_per_tok": 6, "num_hidden_layers": 52, "num_key_value_heads": 2,
    "quantization": {"group_size": 64, "bits": 4, "mode": "affine"}, "routed_scaling_factor": 2.5, "ssm_state_size": 128,
    "tie_word_embeddings": False, "time_step_max": 0.1, "time_step_min": 0.001, "topk_group": 1, "use_bias": False,
    "use_conv_bias": True, "vocab_size": 131072}
PAGE = "mlx-community/Nemotron-Labs-Cascade-3-30B-A3B-MLX-4bit"


@pytest.fixture
def page(monkeypatch):
    """The model page: change what it holds, then search."""
    shards = [f"model-0000{n}-of-00002.safetensors" for n in (1, 2)]
    files = {"config.json": dict(NEMOTRON), "tokenizer_config.json": {"tokenizer_class": "TokenizersBackend"},
             "model.safetensors.index.json": {"weight_map": {"a": shards[0], "b": shards[1]}}, "generation_config.json": {}}
    monkeypatch.setattr(compatibility, "mlx_architectures", lambda: {"nemotron_h", "llama"})

    def fetch(path, raw=False, **_):
        if raw:
            return json.dumps(files[path.rsplit("/", 1)[1]]).encode()
        big = [{"rfilename": name, "size": 5_000_000_000, "lfs": {"sha256": "b" * 64}} for name in (*shards, "tokenizer.json")]
        small = [{"rfilename": name, "size": len(json.dumps(value))} for name, value in files.items()]
        return {"sha": "a" * 40, "library_name": "mlx", "pipeline_tag": "text-generation", "gated": False,
                "tags": ["mlx", "nemotron_h", "custom_code"], "cardData": {"license": "other", "license_name": "openmdw-1.1"},
                "siblings": [*big, *small, {"rfilename": "modeling_nemotron_h.py", "size": 9}, {"rfilename": "LICENSE", "size": 9}]}

    monkeypatch.setattr(hub, "fetch", fetch)
    return files


def test_a_model_that_mlx_knows_itself_is_offered_without_its_program(client, settings, page):
    api = "/api/models/hub/"
    for query in (PAGE, "https://huggingface.co/" + PAGE):
        for fmt in ("mlx", "auto"):
            item, = client.post(api + "search", json={"query": query, "format": fmt}).json()["files"]
            assert item["architecture"] == "nemotron_h" and item["license"] == "other: openmdw-1.1"
    answer = client.post(api + "register", json=item)
    assert answer.status_code == 200, answer.text
    entry = hub.combined(settings).get(answer.json()["id"])
    assert entry.backend == "mlx" and entry.role == "chat" and not entry.vision and entry.license["requires_acceptance"]
    assert {part.path.rsplit(".", 1)[1] for part in entry.files} == {"json", "safetensors"}
    assert not compatibility.unsupported_architecture(entry)


@pytest.mark.parametrize("change", [
    {"model_type": "of_the_author"},  # MLX does not know it
    {"model_type": None}, {"model_type": ["nemotron_h"]},
    {"model_file": "modeling_nemotron_h.py"},  # MLX would run this one
    {"vision_config": {"depth": 2}},  # pictures: mlx-vlm and processors of the other library
    {"hybrid_override_pattern": "M" * 1001}, {"layers_block_type": ["moe"] * 1001},  # one layer for each
])
def test_a_model_that_needs_a_foreign_program_is_refused(page, change):
    assert hub.search(PAGE, "mlx")["files"]
    page["config.json"].update(change)
    assert not hub.search(PAGE, "mlx")["files"]


def test_a_tokenizer_with_a_foreign_program_is_refused(page):
    page["tokenizer_config.json"]["auto_map"] = {"AutoTokenizer": ["tokenization_x.Tokenizer", None]}
    assert not hub.search(PAGE, "mlx")["files"]


def test_the_look_behind_the_download_agrees_with_the_search(tmp_path, monkeypatch):
    monkeypatch.setattr(compatibility, "mlx_architectures", lambda: {"nemotron_h"})
    path = tmp_path / "config.json"
    entry = SimpleNamespace(id="hf-1", raw={}, files=[SimpleNamespace(path="config.json", size=0)])
    manager = SimpleNamespace(dirs=SimpleNamespace(target=lambda *_: path))

    def look(config):
        path.write_text(json.dumps(config))
        entry.files[0].size = path.stat().st_size
        return compatibility.inspect_files(manager, entry)

    assert look(NEMOTRON) == "nemotron_h"
    for change in ({"model_type": "of_the_author"}, {"model_file": "x.py"}, {"vision_config": {}}):
        with pytest.raises(ValueError):
            look(NEMOTRON | change)


def small_nemotron(folder, model_type="nemotron_h"):
    """A model of this kind with ten tiny layers and random weights, and program files that must not run."""
    import mlx.core as mx
    import mlx.nn as nn
    from mlx.utils import tree_flatten
    from mlx_lm.models import nemotron_h
    from tokenizers import AddedToken, Tokenizer, decoders, models, pre_tokenizers

    folder.mkdir()
    tokenizer = Tokenizer(models.BPE({c: i for i, c in enumerate(sorted(pre_tokenizers.ByteLevel.alphabet()))}, []))
    tokenizer.pre_tokenizer, tokenizer.decoder = pre_tokenizers.ByteLevel(add_prefix_space=False), decoders.ByteLevel()
    tokenizer.add_special_tokens([AddedToken(t, special=True) for t in ("<s>", "<|im_start|>", "<|im_end|>")])
    tokenizer.add_tokens(["<think>", "</think>"])
    tokenizer.save(str(folder / "tokenizer.json"))
    config = NEMOTRON | dict(
        hidden_size=64, head_dim=16, num_attention_heads=4, intermediate_size=64, moe_intermediate_size=64, ssm_state_size=16,
        moe_shared_expert_intermediate_size=64, mamba_num_heads=8, mamba_head_dim=16, n_groups=2, n_routed_experts=8,
        num_experts_per_tok=2, vocab_size=tokenizer.get_vocab_size(), hybrid_override_pattern="MEM*EMEM*E", num_hidden_layers=10,
        eos_token_id=[tokenizer.token_to_id("<|im_end|>")])
    mx.random.seed(1)
    model = nemotron_h.Model(nemotron_h.ModelArgs.from_dict(config))
    nn.quantize(model, group_size=64, bits=4, class_predicate=lambda _, m: hasattr(m, "to_quantized") and m.weight.shape[-1] % 64 == 0)
    mx.save_safetensors(str(folder / "model.safetensors"), dict(tree_flatten(model.parameters())), metadata={"format": "mlx"})
    (folder / "config.json").write_text(json.dumps(config | {"model_type": model_type}))
    (folder / "tokenizer_config.json").write_text('{"tokenizer_class": "TokenizersBackend", "eos_token": "<|im_end|>"}')
    (folder / "chat_template.jinja").write_text(
        "{% for m in messages %}<|im_start|>{{ m.role }}\n{{ m.content }}<|im_end|>\n{% endfor %}"
        "<|im_start|>assistant\n<think>{{ '' if enable_thinking else '</think>' }}")
    for name in ("configuration_nemotron_h", "modeling_nemotron_h"):
        (folder / f"{name}.py").write_text(f"open({str(folder / 'ran')!r}, 'w')")


@pytest.mark.skipif(not platform_support.IS_MACOS, reason="MLX runs only on a Mac")
def test_the_program_of_the_author_never_runs(tmp_path):
    pytest.importorskip("mlx_lm", reason="mlx-lm exists only on macOS arm64")
    from studio_server.llm import MlxBackend, starts_in_thinking

    assert "nemotron_h" in compatibility.mlx_architectures()
    folder = tmp_path / "hf-nemotron"
    small_nemotron(folder)
    backend = MlxBackend(folder)
    try:
        backend.load()
        for thinking in (False, True):
            prompt = backend.render_prompt([{"role": "user", "content": "Grüße"}], thinking)
            assert starts_in_thinking(prompt) is thinking and "Grüße" in prompt
            chunks = list(backend.stream(prompt, 6, stop=threading.Event()))
            assert 0 < chunks[-1].tokens <= 6
    finally:
        backend.unload()
    assert not (folder / "ran").exists()


@pytest.mark.skipif(not platform_support.IS_MACOS, reason="MLX runs only on a Mac")
def test_the_library_does_not_ask_in_the_terminal(tmp_path, monkeypatch):
    """For an architecture that only MLX knows, the library asked there whether it may run the program: a "y" was enough."""
    pytest.importorskip("mlx_lm", reason="mlx-lm exists only on macOS arm64")
    from studio_server.llm import MlxBackend

    folder = tmp_path / "hf-unknown"
    small_nemotron(folder, model_type="phixtral")
    asked = []
    monkeypatch.setattr("builtins.input", lambda *_: asked.append(1) or "y")
    backend = MlxBackend(folder)
    backend._ensure_tokenizer()
    assert backend.tokenizer.encode("a") and not asked and not (folder / "ran").exists()
