"""Paths e configuração de ambiente. Chaves de API vêm de variáveis de ambiente / .env,
nunca de arquivos versionados."""

from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SYNDITRACKER_", env_file=".env", extra="ignore")

    config_dir: Path = Field(default=REPO_ROOT / "config" / "sindical")
    data_dir: Path = Field(default=REPO_ROOT / "data")
    db_path: Path | None = None

    anthropic_api_key: str | None = None
    deepseek_api_key: str | None = None

    review_host: str = "127.0.0.1"
    review_port: int = 8420

    @property
    def resolved_db_path(self) -> Path:
        return self.db_path or (self.data_dir / "synditracker.db")

    @property
    def sources_path(self) -> Path:
        return self.config_dir / "sources.yaml"

    @property
    def codebook_path(self) -> Path:
        return self.config_dir / "codebook.yaml"

    @property
    def gazetteer_path(self) -> Path:
        return self.config_dir / "gazetteer.yaml"

    @property
    def gazetteer_descoberta_path(self) -> Path:
        return self.config_dir / "gazetteer_descoberta.yaml"

    @property
    def consultas_path(self) -> Path:
        return self.config_dir / "consultas.yaml"

    @property
    def tiers_path(self) -> Path:
        return self.config_dir / "tiers.yaml"

    @property
    def prompts_dir(self) -> Path:
        return self.config_dir / "prompts"

    @property
    def raw_data_dir(self) -> Path:
        """Base do HTML bruto arquivado (ingest/store_raw.py) — Tier 2/3 e reextract."""
        return self.data_dir / "raw"


def get_settings() -> Settings:
    return Settings()
