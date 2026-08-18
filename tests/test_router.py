from __future__ import annotations

from pathlib import Path

import pytest

from synditracker.llm.router import RouterError, load_tiers, resolver_tier
from synditracker.settings import get_settings


def test_carrega_tiers_yaml_real() -> None:
    """Decisão do usuário (2026-08-06): nenhum provider Anthropic é usado neste
    projeto — todos os tiers rodam em DeepSeek V4 Flash, sem fallback. Tier 6
    (teste_conexao) entrou com o assistente de primeira execução da UI web — não faz
    parte da cascata de coleta/codificação, só confirma que uma chave colada funciona.
    Roteado via OpenRouter desde 2026-08-17 (mesmo modelo, provider/endpoint diferente
    — ver tiers.yaml)."""
    settings = get_settings()
    config = load_tiers(settings.tiers_path)
    assert set(config.tiers) == {1, 2, 3, 4, 5, 6}

    for numero, tier in config.tiers.items():
        assert tier.provider == "openrouter", f"tier {numero} não é openrouter: {tier.provider}"
        assert tier.fallback is None, f"tier {numero} tem fallback — não deveria"

    tier1 = resolver_tier(config, 1)
    assert tier1.model == "deepseek/deepseek-v4-flash-0731"
    assert tier1.mode == "TOOLS"
    assert tier1.prompt == "tier1_triagem.jinja"
    assert tier1.preco_usd_por_milhao is not None
    assert tier1.preco_usd_por_milhao.input_cache_hit == pytest.approx(0.0028)

    tier3 = resolver_tier(config, 3)
    assert tier3.tarefa == "codificacao_pra_camada_b"
    assert tier3.prompt == "camada_b.jinja"

    tier4 = resolver_tier(config, 4)
    assert tier4.tarefa == "sorter_descoberta"
    assert tier4.prompt == "sorter.jinja"

    tier5 = resolver_tier(config, 5)
    assert tier5.tarefa == "codificacao_pra_camada_c"
    assert tier5.prompt == "camada_c.jinja"

    tier6 = resolver_tier(config, 6)
    assert tier6.tarefa == "teste_conexao"
    assert tier6.prompt == "teste_conexao.jinja"


def test_resolver_tier_inexistente_levanta_erro() -> None:
    settings = get_settings()
    config = load_tiers(settings.tiers_path)
    with pytest.raises(RouterError):
        resolver_tier(config, 99)


def test_arquivo_inexistente_levanta_router_error(tmp_path: Path) -> None:
    with pytest.raises(RouterError):
        load_tiers(tmp_path / "nao-existe.yaml")


def test_tiers_yaml_invalido_levanta_router_error(tmp_path: Path) -> None:
    ruim = tmp_path / "tiers.yaml"
    ruim.write_text(
        """
tiers:
  1:
    provider: deepseek
    model: deepseek-v4-flash
""",
        encoding="utf-8",
    )
    with pytest.raises(RouterError):
        load_tiers(ruim)
