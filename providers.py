"""OpenAI-compatible provider profiles management and secure credential storage."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import os
from typing import Any, Optional

from app_paths import get_providers_path

try:
    import keyring
except Exception:
    keyring = None

PROVIDERS_PATH = get_providers_path()
KEYRING_SERVICE = "TradutorNativo"


@dataclass
class ProviderProfile:
    id: str
    name: str
    base_url: str
    model: str
    cache_namespace: str
    workers: int = 1
    max_batch_chars: int = 2800
    max_batch_items: int = 16
    temperature: float = 0.2
    timeout: int = 180
    is_custom: bool = False
    compact_format: bool = False
    reasoning_effort: str = ""

    def get_api_key(self) -> str:
        if not keyring:
            return ""
        try:
            return keyring.get_password(KEYRING_SERVICE, f"profile_{self.id}") or ""
        except Exception:
            return ""

    def set_api_key(self, key: str) -> None:
        if not keyring:
            return
        try:
            clean_key = (key or "").strip()
            if clean_key:
                keyring.set_password(KEYRING_SERVICE, f"profile_{self.id}", clean_key)
            else:
                try:
                    keyring.delete_password(KEYRING_SERVICE, f"profile_{self.id}")
                except Exception:
                    pass
        except Exception:
            pass

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ProviderProfile":
        return cls(
            id=data.get("id", "custom").strip(),
            name=data.get("name", "Custom").strip(),
            base_url=data.get("base_url", "http://localhost:11434/v1").strip(),
            model=data.get("model", "").strip().removeprefix("models/"),
            cache_namespace=data.get("cache_namespace", "openai").strip(),
            workers=max(1, int(data.get("workers", 1))),
            max_batch_chars=int(data.get("max_batch_chars", 2800)),
            max_batch_items=int(data.get("max_batch_items", 16)),
            temperature=float(data.get("temperature", 0.2)),
            timeout=int(data.get("timeout", 180)),
            is_custom=bool(data.get("is_custom", False)),
            compact_format=bool(data.get("compact_format", False)),
            reasoning_effort=(data.get("reasoning_effort") or "").strip().lower(),
        )


DEFAULT_PROFILES: list[ProviderProfile] = [
    ProviderProfile(
        id="ollama_local",
        name="Ollama Local (v1)",
        base_url="http://localhost:11434/v1",
        model="qwen2.5:7b",
        cache_namespace="ollama",
        workers=1,
        max_batch_chars=3200,
        max_batch_items=20,
        compact_format=True,
    ),
    ProviderProfile(
        id="lmstudio_local",
        name="LM Studio Local (v1)",
        base_url="http://localhost:1234/v1",
        model="local-model",
        cache_namespace="lmstudio",
        workers=1,
        max_batch_chars=3200,
        max_batch_items=20,
        compact_format=True,
    ),
    ProviderProfile(
        id="gemini_flash",
        name="Google Gemini Flash (Nuvem /v1)",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        model="gemini-2.5-flash",
        cache_namespace="openai:gemini-flash",
        workers=2,
        max_batch_chars=12000,
        max_batch_items=50,
        compact_format=True,
        reasoning_effort="none",
    ),
    ProviderProfile(
        id="groq",
        name="Groq Cloud (Nuvem /v1)",
        base_url="https://api.groq.com/openai/v1",
        model="llama-3.3-70b-versatile",
        cache_namespace="openai:groq",
        workers=2,
        max_batch_chars=6000,
        max_batch_items=30,
        compact_format=True,
    ),
    ProviderProfile(
        id="openrouter",
        name="OpenRouter (Universal /v1)",
        base_url="https://openrouter.ai/api/v1",
        model="google/gemini-2.0-flash-001",
        cache_namespace="openai:openrouter",
        workers=3,
        max_batch_chars=10000,
        max_batch_items=40,
        compact_format=True,
    ),
    ProviderProfile(
        id="custom",
        name="Personalizado / Outro Servidor (/v1)",
        base_url="http://localhost:8080/v1",
        model="default",
        cache_namespace="openai:custom",
        workers=1,
        max_batch_chars=4000,
        max_batch_items=24,
        is_custom=True,
        compact_format=False,
    ),
]


def load_profiles() -> list[ProviderProfile]:
    """Load profiles from providers.json, merging with defaults. Never reads keys from JSON."""
    profiles_by_id = {p.id: ProviderProfile(**asdict(p)) for p in DEFAULT_PROFILES}

    if os.path.exists(PROVIDERS_PATH):
        try:
            with open(PROVIDERS_PATH, "r", encoding="utf-8") as f:
                saved = json.load(f)
            if isinstance(saved, list):
                for item in saved:
                    if isinstance(item, dict) and "id" in item:
                        prof = ProviderProfile.from_dict(item)
                        profiles_by_id[prof.id] = prof
        except Exception:
            pass

    return list(profiles_by_id.values())


def save_profiles(profiles: list[ProviderProfile]) -> None:
    """Save profiles to providers.json without any sensitive keys."""
    try:
        data = [p.to_dict() for p in profiles]
        with open(PROVIDERS_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def get_profile_by_id(profile_id: str) -> Optional[ProviderProfile]:
    for p in load_profiles():
        if p.id == profile_id:
            return p
    return None


def reset_default_profiles() -> list[ProviderProfile]:
    """Reset providers.json to DEFAULT_PROFILES and return them."""
    save_profiles(DEFAULT_PROFILES)
    return load_profiles()
