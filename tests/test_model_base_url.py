import pytest

from agno_core.agents import get_tokenharbor_model, model_base_url


@pytest.mark.parametrize(
    "configured, expected",
    [
        ("https://integrate.api.nvidia.com/v1", "https://integrate.api.nvidia.com/v1"),
        ("https://integrate.api.nvidia.com/v1/", "https://integrate.api.nvidia.com/v1"),
        ("https://integrate.api.nvidia.com/v1/chat/completions", "https://integrate.api.nvidia.com/v1"),
        ("https://integrate.api.nvidia.com/v1/chat/completions/", "https://integrate.api.nvidia.com/v1"),
        (" https://api.example.test/v1/responses ", "https://api.example.test/v1"),
    ],
)
def test_model_base_url_drops_a_pasted_endpoint_path(configured, expected):
    assert model_base_url(configured) == expected


def test_the_model_uses_the_trimmed_base_url(monkeypatch):
    monkeypatch.delenv("TOKENHARBOR_BASE_URL", raising=False)
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.example.test/v1/chat/completions")
    assert get_tokenharbor_model().base_url == "https://api.example.test/v1"


def test_sampling_settings_come_from_the_environment(monkeypatch):
    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.example.test/v1")
    monkeypatch.setenv("EQUIVGATE_MODEL_TEMPERATURE", "1")
    monkeypatch.setenv("EQUIVGATE_MODEL_TOP_P", "0.95")
    monkeypatch.setenv("EQUIVGATE_MODEL_MAX_TOKENS", "16384")
    monkeypatch.setenv("EQUIVGATE_MODEL_SEED", "42")
    monkeypatch.setenv("EQUIVGATE_MODEL_THINKING", "on")
    model = get_tokenharbor_model()
    assert (model.temperature, model.top_p, model.max_tokens, model.seed) == (1.0, 0.95, 16384, 42)
    assert model.extra_body == {"chat_template_kwargs": {"enable_thinking": True}}


def test_sampling_settings_default_to_the_provider(monkeypatch):
    for name in ("TEMPERATURE", "TOP_P", "MAX_TOKENS", "SEED", "THINKING"):
        monkeypatch.delenv(f"EQUIVGATE_MODEL_{name}", raising=False)
    model = get_tokenharbor_model()
    assert model.temperature is None and model.top_p is None and model.extra_body is None
