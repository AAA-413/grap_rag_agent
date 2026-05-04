"""Configuration loader: reads .env (secrets) + config.yaml (settings)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "config.yaml"
ENV_PATH = ROOT / ".env"


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


@dataclass
class ModelConfig:
    provider: str
    model: str
    api_key: str = ""
    base_url: str = ""

    @classmethod
    def from_dict(cls, d: dict) -> "ModelConfig":
        api_key = ""
        if "api_key_env" in d:
            api_key = os.environ.get(d["api_key_env"], "")
        base_url = d.get("base_url", "")
        if "base_url_env" in d:
            base_url = os.environ.get(d["base_url_env"], base_url)
        return cls(
            provider=d.get("provider", ""),
            model=d.get("model", ""),
            api_key=api_key,
            base_url=base_url,
        )


@dataclass
class AgentParams:
    temperature: float = 0.1
    max_tokens: int = 4096

    @classmethod
    def from_dict(cls, d: dict, defaults: dict) -> "AgentParams":
        return cls(
            temperature=float(d.get("temperature", defaults.get("temperature", 0.1))),
            max_tokens=int(d.get("max_tokens", defaults.get("max_tokens", 4096))),
        )


@dataclass
class AppConfig:
    kg_model: ModelConfig = field(default_factory=ModelConfig)
    qa_model: ModelConfig = field(default_factory=ModelConfig)
    fallback_model: ModelConfig = field(default_factory=ModelConfig)
    embedding_model: ModelConfig = field(default_factory=ModelConfig)
    max_rounds: int = 2
    retry: int = 3
    timeout: int = 30
    default_agent: AgentParams = field(default_factory=AgentParams)
    planner: AgentParams = field(default_factory=AgentParams)
    cypher: AgentParams = field(default_factory=AgentParams)
    answer: AgentParams = field(default_factory=AgentParams)
    verifier: AgentParams = field(default_factory=AgentParams)
    vector_top_k: int = 6
    parallel_timeout: int = 10
    trace_db_path: str = "data/trace.sqlite3"
    auto_report: bool = True
    neo4j_uri: str = "bolt://localhost:17687"
    neo4j_user: str = "neo4j"
    neo4j_password: str = ""
    profile_name: str = "fast"

    @classmethod
    def load(cls, config_path: Path | None = None) -> "AppConfig":
        _load_dotenv(ENV_PATH)

        path = config_path or CONFIG_PATH
        if not path.exists():
            raise FileNotFoundError(f"Config file not found: {path}")

        with open(path, encoding="utf-8") as f:
            raw = yaml.safe_load(f)

        agent_defaults = raw.get("agents", {})
        return cls(
            kg_model=ModelConfig.from_dict(raw.get("models", {}).get("kg", {})),
            qa_model=ModelConfig.from_dict(raw.get("models", {}).get("qa", {})),
            fallback_model=ModelConfig.from_dict(raw.get("models", {}).get("fallback", {})),
            embedding_model=ModelConfig.from_dict(raw.get("models", {}).get("embedding", {})),
            max_rounds=int(agent_defaults.get("max_rounds", 2)),
            retry=int(agent_defaults.get("retry", 3)),
            timeout=int(agent_defaults.get("timeout_seconds", 30)),
            default_agent=AgentParams.from_dict(agent_defaults, agent_defaults),
            planner=AgentParams.from_dict(agent_defaults.get("planner", {}), agent_defaults),
            cypher=AgentParams.from_dict(agent_defaults.get("cypher", {}), agent_defaults),
            answer=AgentParams.from_dict(agent_defaults.get("answer", {}), agent_defaults),
            verifier=AgentParams.from_dict(agent_defaults.get("verifier", {}), agent_defaults),
            vector_top_k=int(raw.get("retrieval", {}).get("vector_top_k", 6)),
            parallel_timeout=int(raw.get("retrieval", {}).get("parallel_timeout_seconds", 10)),
            trace_db_path=raw.get("trace", {}).get("db_path", "data/trace.sqlite3"),
            auto_report=raw.get("trace", {}).get("auto_report", True),
            neo4j_uri=raw.get("neo4j", {}).get("uri", "bolt://localhost:17687"),
            neo4j_user=os.environ.get(raw.get("neo4j", {}).get("user_env", "NEO4J_USER"), "neo4j"),
            neo4j_password=os.environ.get(
                raw.get("neo4j", {}).get("password_env", "NEO4J_PASSWORD"), ""
            ),
        )

    @property
    def resolved_trace_db_path(self) -> Path:
        p = Path(self.trace_db_path)
        if not p.is_absolute():
            p = ROOT / p
        p.parent.mkdir(parents=True, exist_ok=True)
        return p
