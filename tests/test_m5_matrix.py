from pathlib import Path

import pytest

from synditracker.eval.matrix import MatrizError, carregar_matriz

RAIZ = Path(__file__).parents[1]


def test_matriz_oficial_fixa_upstream_e_desliga_fallback() -> None:
    matriz = carregar_matriz(RAIZ / "config" / "sindical" / "benchmark_llms.yaml")

    assert {candidato.papel for candidato in matriz.candidatos} == {
        "incumbent",
        "desafiante",
        "forte_arbitro",
    }
    assert all(candidato.upstream_exigido == "deepinfra" for candidato in matriz.candidatos)
    assert all(not candidato.permitir_fallback for candidato in matriz.candidatos)
    assert matriz.candidato("arbitro-v4-pro").mode_instructor == "OPENROUTER_STRUCTURED_OUTPUTS"
    for candidato in matriz.candidatos:
        provider = candidato.request_options["extra_body"]["provider"]  # type: ignore[index]
        assert provider == {
            "only": ["deepinfra"],
            "allow_fallbacks": False,
            "require_parameters": True,
            "data_collection": "deny",
        }


def test_matriz_recusa_modelo_anthropic(tmp_path: Path) -> None:
    path = tmp_path / "matriz.yaml"
    path.write_text(
        """
versao: "1"
congelada_em: 2026-09-06
candidatos:
  - id: proibido
    papel: incumbent
    provider: openrouter
    endpoint: https://openrouter.ai/api/v1
    modelo: anthropic/claude-opus
    upstream_exigido: anthropic
    modo_structured_output: tools
    tarefas: [tier1]
    timeout_s: 30
    max_tokens: 1000
    permitir_fallback: false
    disponibilidade: disponivel
    disponibilidade_verificada_em: 2026-09-06
    fonte_disponibilidade: https://openrouter.ai/
    preco:
      input_cache_miss: 1
      output: 1
      verificado_em: 2026-09-06
      fonte: https://openrouter.ai/
""",
        encoding="utf-8",
    )

    with pytest.raises(MatrizError, match="Anthropic"):
        carregar_matriz(path)
