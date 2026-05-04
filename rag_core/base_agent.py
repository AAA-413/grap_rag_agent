"""BaseAgent + AgentRegistry — template-method pattern for LLM agents."""

from __future__ import annotations

import json
import re
import time
from typing import Any, Dict, List, Optional

from rag_core.client import LLMClient


class AgentError(Exception):
    """Raised when an agent fails unrecoverably."""


class AgentRegistry:
    """Named agent registry for dynamic lookup and routing."""

    _instance: Optional["AgentRegistry"] = None
    _agents: Dict[str, "BaseAgent"] = {}

    def __new__(cls) -> "AgentRegistry":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._agents = {}
        return cls._instance

    def register(self, name: str, agent: "BaseAgent") -> None:
        self._agents[name] = agent

    def get(self, name: str) -> Optional["BaseAgent"]:
        return self._agents.get(name)

    def list(self) -> List[str]:
        return list(self._agents.keys())

    def reset(self) -> None:
        self._agents.clear()


class BaseAgent:
    """Template-method base for all LLM agents.

    Subclasses override:
      - system_prompt (property)
      - _validate_output(output) -> bool
      - _parse_output(raw_content) -> dict
    """

    def __init__(
        self,
        name: str,
        client: LLMClient,
        temperature: float = 0.1,
        max_tokens: int = 4096,
        register: bool = True,
    ):
        self.name = name
        self.client = client
        self.temperature = temperature
        self.max_tokens = max_tokens
        if register:
            AgentRegistry().register(name, self)

    @property
    def system_prompt(self) -> str:
        raise NotImplementedError

    def _validate_output(self, output: Dict[str, Any]) -> bool:
        """Override to add agent-specific output validation."""
        return True

    def _parse_output(self, raw_content: str) -> Dict[str, Any]:
        """Parse LLM raw content into structured dict."""
        content = raw_content.strip()
        # Try direct JSON
        try:
            return json.loads(content)
        except json.JSONDecodeError:
            pass
        # Try markdown code block
        match = re.search(r"```(?:json)?\s*([\s\S]*?)```", content)
        if match:
            try:
                return json.loads(match.group(1))
            except json.JSONDecodeError:
                pass
        # Try to find JSON object in text
        match = re.search(r"\{[\s\S]*\}", content)
        if match:
            try:
                return json.loads(match.group(0))
            except json.JSONDecodeError:
                pass
        return {"_raw": content, "_parse_error": True}

    def run(self, user_message: str, **kwargs: Any) -> Dict[str, Any]:
        """Execute the agent: call LLM, parse, validate. Retries on parse failure."""
        messages = [
            {"role": "system", "content": self.system_prompt},
            {"role": "user", "content": user_message},
        ]

        temperature = kwargs.pop("temperature", self.temperature)
        max_tokens = kwargs.pop("max_tokens", self.max_tokens)
        max_retries = kwargs.pop("max_retries", 2)

        last_raw = ""
        for attempt in range(max_retries):
            t0 = time.perf_counter()
            resp = self.client.chat(
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
                **kwargs,
            )
            elapsed = time.perf_counter() - t0
            last_raw = resp["content"]
            output = self._parse_output(last_raw)

            if output.get("_parse_error"):
                messages.append({"role": "assistant", "content": last_raw})
                messages.append({
                    "role": "user",
                    "content": "你的输出不是有效的JSON格式。请严格只输出JSON，不要包含其他文字。",
                })
                continue

            output["_meta"] = {
                "agent": self.name,
                "model": resp["model"],
                "latency_ms": round(elapsed * 1000),
                "usage": resp.get("usage", {}),
                "attempt": attempt + 1,
            }

            if self._validate_output(output):
                return output

            messages.append({"role": "assistant", "content": last_raw})
            messages.append({
                "role": "user",
                "content": "输出校验失败。请检查关键字段是否齐全，格式是否正确。",
            })

        return {"_raw": last_raw, "_parse_error": True, "_meta": {"agent": self.name}}
