"""Preferências da UI web — não são segredo (isso é `.env`), por isso vivem em JSON
solto em `data/`, não em variável de ambiente nem em tabela do banco.

Arquivo ausente = defaults (modo simples, sem teto de gasto) — não é erro, é o estado
de quem nunca abriu Configuração.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, fields
from pathlib import Path


@dataclass(frozen=True)
class UIConfig:
    modo_avancado: bool = False
    orcamento_mensal_usd: float | None = None
    # Coleta automática (jobs/agendador.py). Desligada por default: subir o app nunca
    # deve começar a gastar rede e LLM sozinho — quem quer isso liga em Configuração.
    coleta_automatica: bool = False
    intervalo_automatico_h: int = 6

    # Orçamento da varredura de descoberta. Separado do teto de gasto mensal de
    # propósito: aquele é dinheiro (LLM), este é EDUCAÇÃO — quantas requisições a
    # sites de terceiros a varredura pode fazer numa execução. A coleta de rotina
    # fala com fontes que o usuário escolheu; a varredura fala com quem ela achar,
    # e por isso o número fica visível na tela em vez de embutido no código.
    orcamento_fetches_varredura: int = 300
    k_alvos_varredura: int = 25


def carregar(path: Path) -> UIConfig:
    """Lê os campos a partir da PRÓPRIA dataclass, não de uma lista escrita à mão.

    A versão anterior enumerava os quatro campos que conhecia. Consequência: acrescentar
    uma preferência nova fazia `salvar` gravá-la e `carregar` devolvê-la como default,
    para sempre, sem erro nenhum — a tela mostrava o valor salvo até a primeira releitura
    e depois voltava ao padrão sozinha. Foi exatamente o que aconteceu com o orçamento da
    varredura em 2026-08-27, e é a mesma classe de defeito que o docstring de
    `routes/config.py::_atualizar` já descreve do outro lado.

    Derivar de `fields()` é o que torna "acrescentar um campo à dataclass" suficiente.
    """
    if not path.exists():
        return UIConfig()
    try:
        bruto = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return UIConfig()
    if not isinstance(bruto, dict):
        return UIConfig()

    valores: dict[str, object] = {}
    for campo in fields(UIConfig):
        if campo.name not in bruto:
            continue
        convertido = _converter(campo.type, bruto[campo.name])
        if convertido is not _INVALIDO:
            valores[campo.name] = convertido
    return UIConfig(**valores)  # type: ignore[arg-type]


_INVALIDO = object()


def _converter(tipo: object, valor: object) -> object:
    """Converte pelo tipo declarado no campo. Valor que não converte é DESCARTADO (cai
    no default da dataclass) em vez de virar zero ou False — um JSON corrompido à mão
    não deve desligar a coleta automática em silêncio."""
    texto = str(tipo)
    if valor is None:
        return None if "None" in texto else _INVALIDO
    if "bool" in texto:
        return bool(valor)
    # JSON só produz str/int/float aqui; qualquer outra coisa é arquivo adulterado.
    if not isinstance(valor, str | int | float):
        return _INVALIDO
    try:
        if "int" in texto:
            return int(valor)
        if "float" in texto:
            return float(valor)
    except (TypeError, ValueError):
        return _INVALIDO
    return valor


def salvar(path: Path, config: UIConfig) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(config), ensure_ascii=False, indent=2), encoding="utf-8")
