"""Keep developer credentials and real endpoints out of the unit suite."""
import pytest


@pytest.fixture(autouse=True)
def isolated_model_env(monkeypatch):
    for name in ("NEURALDEEP_API_KEY", "MOEX_LLM_BASE_URL", "MOEX_LLM_API_KEY",
                 "MOEX_LLM_MODEL", "MOEX_LLM_MAX_TOKENS", "MOEX_LLM_TIMEOUT"):
        monkeypatch.delenv(name, raising=False)
