"""Paths e configuração de ambiente. Chaves de API vêm de variáveis de ambiente / .env,
nunca de arquivos versionados."""

from __future__ import annotations

from pathlib import Path

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    # env_file absoluto: relativo dependeria do cwd de quem chama `synditracker`, e o
    # launcher/wizard (review/routes/comecar.py) escreve a chave sempre no mesmo lugar.
    model_config = SettingsConfigDict(
        env_prefix="SYNDITRACKER_", env_file=str(REPO_ROOT / ".env"), extra="ignore"
    )

    config_dir: Path = Field(default=REPO_ROOT / "config" / "sindical")
    data_dir: Path = Field(default=REPO_ROOT / "data")
    db_path: Path | None = None
    # Campo, não @property — precisa ser sobrescrevível em teste. Um `@property` fixo
    # em REPO_ROOT/.env fez `comecar.py::salvar_chave` gravar por cima do `.env` real
    # do repositório quando exercido por teste (descoberto rodando a suíte: o teste
    # sobrescreveu a chave real de quem estiver com um `.env` configurado). Default
    # continua sendo o mesmo arquivo que `env_file` acima lê, para uso normal.
    env_path: Path = Field(default=REPO_ROOT / ".env")

    anthropic_api_key: str | None = None
    deepseek_api_key: str | None = None
    # Aceita a variável sem o prefixo do projeto — usuário já tem OPENROUTER_API_KEY
    # setada globalmente na máquina, não faz sentido duplicar em SYNDITRACKER_*.
    openrouter_api_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("SYNDITRACKER_OPENROUTER_API_KEY", "OPENROUTER_API_KEY"),
    )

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

    @property
    def ui_config_path(self) -> Path:
        """Preferências da UI web que não são segredo (modo avançado, teto de gasto) —
        review/uiconfig.py. Separado de `.env` porque não é credencial."""
        return self.data_dir / "ui_config.json"


def get_settings() -> Settings:
    return Settings()
