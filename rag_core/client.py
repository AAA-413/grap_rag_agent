"""Unified LLM client using OpenAI SDK — multi-provider, retry, fallback."""

from __future__ import annotations

import time
from typing import Any, Dict, List

from openai import OpenAI

from rag_core.config import ModelConfig


class LLMClient:
    """OpenAI-compatible client wrapper with retry + fallback chain."""

    def __init__(
        self,
        primary: ModelConfig,
        fallback: ModelConfig | None = None,
        max_retries: int = 3,
        timeout: int = 30,
    ):
        self._primary_cfg = primary
        self._fallback_cfg = fallback
        self._max_retries = max_retries
        self._timeout = timeout

    def _make_client(self, cfg: ModelConfig) -> OpenAI:
        return OpenAI(
            api_key=cfg.api_key,
            base_url=cfg.base_url,
            timeout=self._timeout,
            max_retries=0,  # we handle retries ourselves for fallback control
        )

    def chat(
        self,
        messages: List[Dict[str, str]],
        model: str | None = None,
        temperature: float = 0.1,
        max_tokens: int = 4096,
        response_format: Dict[str, str] | None = None,
    ) -> Dict[str, Any]:
        """Call chat completion with retry + fallback.

        Returns: {"content": str, "model": str, "usage": dict}
        """
        providers = [(self._primary_cfg, model or self._primary_cfg.model)]
        if self._fallback_cfg:
            providers.append((self._fallback_cfg, self._fallback_cfg.model))

        last_error = None
        for provider_cfg, resolved_model in providers:
            client = self._make_client(provider_cfg)
            for attempt in range(self._max_retries):
                try:
                    kwargs: Dict[str, Any] = dict(
                        model=resolved_model,
                        messages=messages,
                        temperature=temperature,
                        max_tokens=max_tokens,
                    )
                    if response_format:
                        kwargs["response_format"] = response_format

                    resp = client.chat.completions.create(**kwargs)
                    choice = resp.choices[0]
                    return {
                        "content": choice.message.content or "",
                        "model": resp.model,
                        "usage": {
                            "prompt_tokens": resp.usage.prompt_tokens if resp.usage else 0,
                            "completion_tokens": resp.usage.completion_tokens if resp.usage else 0,
                            "total_tokens": resp.usage.total_tokens if resp.usage else 0,
                        },
                    }
                except Exception as e:
                    last_error = e
                    if attempt < self._max_retries - 1:
                        time.sleep(min(2 ** attempt, 8))
                    continue

        raise RuntimeError(
            f"LLM call failed after all retries and fallbacks. Last error: {last_error}"
        )

    @property
    def primary_model(self) -> str:
        return self._primary_cfg.model
