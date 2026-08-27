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


def test_todo_tier_real_declara_limites_de_chamada() -> None:
    """Regressão do bug de 2026-08-25: sem `timeout_s`/`max_tokens` a cadeia da UI
    travava em "Extraindo eventos" por minutos, sem erro e sem log — o cliente HTTP
    herdava os defaults da SDK da OpenAI (600 s × 3 tentativas).

    Os dois limites pegam coisas diferentes e ambos precisam existir: `timeout_s` pega
    a conexão parada, `max_tokens` pega a geração longa. O teto por tentativa é o
    SEGUNDO — um read timeout não corta uma resposta que está chegando, só uma que
    parou. Por isso o assert de tempo abaixo é sobre `max_tokens`, não sobre
    `timeout_s`: medido em 2026-08-25, ~55 tokens/s de saída neste modelo.
    """
    config = load_tiers(get_settings().tiers_path)
    TOKENS_POR_SEGUNDO = 55  # medido em 2026-08-25, deepseek-v4-flash via OpenRouter
    TETO_POR_DOCUMENTO_S = 300  # acima disso a UI volta a parecer congelada

    for numero, tier in config.tiers.items():
        assert tier.max_tokens is not None, f"tier {numero} sem max_tokens em tiers.yaml"
        tentativas = 1 + tier.max_retries
        por_tentativa_s = tier.max_tokens / TOKENS_POR_SEGUNDO
        assert tentativas * por_tentativa_s <= TETO_POR_DOCUMENTO_S, (
            f"tier {numero} pode gerar por {tentativas * por_tentativa_s:.0f}s "
            f"({tentativas} tentativa(s) × {tier.max_tokens} tokens)"
        )
        # O timeout ainda precisa existir para o caso "conexão parada" — é ele que
        # impede a espera de 600 s do default da SDK.
        assert tier.timeout_s <= 120, f"tier {numero} com timeout_s alto demais"
