"""LLM provider facade."""
from __future__ import annotations

from typing import Any

from llcode.config import (
    Config,
    LLMProvider,
    is_real_llm_api_key,
    reasoning_levels_for,
    remove_provider_from_config,
    save_provider_to_config,
    set_orchestrator_setting,
    test_llm_connection,
)

from .dto import provider_dto


class ProviderService:
    def __init__(self, config: Config, *, config_path: str | None = None):
        self.config = config
        self.config_path = config_path

    @staticmethod
    def mask_key(key: str) -> str:
        key = key or ""
        if len(key) <= 8:
            return "****" if key else ""
        return key[:4] + "***" + key[-4:]

    def active(self) -> LLMProvider | None:
        return self.config.active_provider()

    def list(self) -> list[dict[str, Any]]:
        active = self.active()
        items = []
        for name, provider in self.config.providers.items():
            items.append(provider_dto(
                provider,
                active=bool(active and active.name == name),
                key_masked=self.mask_key(provider.api_key),
                reasoning_levels=reasoning_levels_for(provider.model),
            ))
        if is_real_llm_api_key(self.config.llm.api_key):
            items.append(provider_dto(
                LLMProvider(
                    name="default(旧式)",
                    base_url=self.config.llm.base_url,
                    api_key=self.config.llm.api_key,
                    model=self.config.llm.model,
                    max_tokens=0,
                ),
                active=bool(active and active.name == "default"),
                key_masked=self.mask_key(self.config.llm.api_key),
                legacy=True,
            ))
        return items

    def save(self, data: dict[str, Any]) -> tuple[bool, str]:
        provider = LLMProvider(
            name=(data.get("name") or "").strip(),
            base_url=(data.get("base_url") or "https://api.openai.com/v1").strip(),
            api_key=(data.get("api_key") or "").strip(),
            model=(data.get("model") or "gpt-4o-mini").strip(),
            max_tokens=int(data.get("max_tokens") or 128000),
        )
        ok, msg = True, ""
        if data.get("test", True) and provider.is_real_key:
            ok, msg = test_llm_connection(provider)
        save_provider_to_config(provider, self.config_path)
        if data.get("activate"):
            set_orchestrator_setting("main_provider", provider.name, self.config_path)
        return ok, msg

    def remove(self, name: str) -> None:
        remove_provider_from_config(name, self.config_path)

    def activate(self, name: str) -> None:
        set_orchestrator_setting("main_provider", name, self.config_path)

    def test(self, data: dict[str, Any]) -> tuple[bool, str]:
        name = (data.get("name") or "").strip()
        if name in self.config.providers:
            return test_llm_connection(self.config.providers[name])
        provider = LLMProvider(
            name=name or "test",
            base_url=(data.get("base_url") or "").strip(),
            api_key=(data.get("api_key") or "").strip(),
            model=(data.get("model") or "gpt-4o-mini").strip(),
        )
        return test_llm_connection(provider)
