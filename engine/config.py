"""Configuration loading and CNY cost estimation for EssayMind Engine."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

# Indicative CNY per 1M tokens (verify live console rates before production billing).
DEFAULT_PRICE_PER_M_CNY: dict[str, tuple[float, float, float]] = {
    # model_keyword: (input_miss_cny, cache_hit_cny, output_cny)
    "deepseek-chat": (1.0, 0.1, 2.0),
    "deepseek-reasoner": (2.0, 0.2, 8.0),
    "qwen3.8-flash": (0.8, 0.16, 2.7),
    "qwen4-max": (10.0, 1.0, 30.0),
    "glm-4.7-flash": (0.0, 0.0, 0.0),
    "glm-4.5-flash": (0.0, 0.0, 0.0),
    "glm-4-flash": (0.0, 0.0, 0.0),
    "deepseek-ai/": (0.0, 0.0, 0.0),
    "qwen/qwen3.8-flash-next": (0.0, 0.0, 0.0),
    "qwen/qwen3.8-27b": (0.0, 0.0, 0.0),
    "shanghai_ai_laboratory/": (0.0, 0.0, 0.0),
}


def default_vault_path() -> Path:
    """Return the central private secrets file path outside the git repository."""
    override = os.environ.get("ESSAYMIND_SECRETS_FILE", "").strip()
    if override:
        return Path(override)
    return Path.home() / ".config" / "essaymind" / "secrets.env"


def _read_dotenv(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        values[key.strip()] = val.strip().strip('"').strip("'")
    return values


@dataclass(frozen=True)
class EngineConfig:
    repo_root: Path
    mode: Literal["mock", "live"]
    strong_base_url: str
    strong_api_key: str
    strong_model: str
    fast_base_url: str
    fast_api_key: str
    fast_model: str
    max_retries: int = 2
    max_tokens_fast: int = 12288
    max_tokens_strong: int = 12288
    unified_stage1: bool = True
    fast_pool_warmup: bool = True
    slim_strong_prefix: bool = True


def load_config(repo_root: Path, mode: str = "auto") -> EngineConfig:
    """Load engine settings from central vault (~/.config/essaymind/secrets.env), optional `.env.local`, and env."""
    merged_file_cfg = _read_dotenv(default_vault_path())
    merged_file_cfg.update(_read_dotenv(repo_root / ".env.local"))

    def get(name: str, default: str = "") -> str:
        if name in os.environ and os.environ[name].strip():
            return os.environ[name].strip()
        val = merged_file_cfg.get(name, "")
        return val.strip() if val else default

    fallback_url = get("LLM_BASE_URL", "https://api.deepseek.com/v1")
    fallback_key = get("LLM_API_KEY", "")
    fallback_models = [m.strip() for m in get("LLM_MODELS", "").split(",") if m.strip()]
    default_fast_model = fallback_models[0] if fallback_models else "deepseek-chat"

    strong_base_url = get("ESSAYMIND_STRONG_BASE_URL", fallback_url)
    strong_api_key = get("ESSAYMIND_STRONG_API_KEY", fallback_key)
    default_strong_model = "deepseek-reasoner" if "deepseek" in strong_base_url.lower() else default_fast_model
    strong_model = get("ESSAYMIND_STRONG_MODEL", default_strong_model)

    fast_base_url = get("ESSAYMIND_FAST_BASE_URL", fallback_url)
    fast_api_key = get("ESSAYMIND_FAST_API_KEY", fallback_key)
    fast_model = get("ESSAYMIND_FAST_MODEL", default_fast_model)

    if mode == "auto":
        resolved_mode: Literal["mock", "live"] = "live" if (strong_api_key and fast_api_key) else "mock"
    elif mode in ("mock", "live"):
        resolved_mode = mode  # type: ignore[assignment]
    else:
        raise ValueError(f"Unsupported mode: {mode}")

    def get_bool(name: str, default: bool = True) -> bool:
        raw = get(name, "")
        if not raw:
            return default
        return raw.lower() not in ("0", "false", "no", "off")

    return EngineConfig(
        repo_root=repo_root,
        mode=resolved_mode,
        strong_base_url=strong_base_url,
        strong_api_key=strong_api_key,
        strong_model=strong_model,
        fast_base_url=fast_base_url,
        fast_api_key=fast_api_key,
        fast_model=fast_model,
        unified_stage1=get_bool("ESSAYMIND_UNIFIED_STAGE1", True),
        fast_pool_warmup=get_bool("ESSAYMIND_FAST_POOL_WARMUP", True),
        slim_strong_prefix=get_bool("ESSAYMIND_SLIM_STRONG_PREFIX", True),
    )


def estimate_cost_cny(
    model_name: str,
    prompt_tokens: int,
    cached_tokens: int,
    completion_tokens: int,
) -> float:
    """Estimate call cost in CNY based on indicative rates."""
    key = model_name.lower()
    miss_rate, hit_rate, out_rate = (2.0, 0.2, 6.0)
    for prefix, rates in DEFAULT_PRICE_PER_M_CNY.items():
        if prefix in key:
            miss_rate, hit_rate, out_rate = rates
            break
    uncached = max(0, prompt_tokens - cached_tokens)
    total = (uncached * miss_rate + cached_tokens * hit_rate + completion_tokens * out_rate) / 1_000_000.0
    return round(total, 6)
