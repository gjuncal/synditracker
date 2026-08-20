from __future__ import annotations

from synditracker.extract.lang import detectar, multilingue


def test_detecta_portugues() -> None:
    resultado = detectar(
        "O sindicato dos trabalhadores anunciou uma greve geral para a próxima semana, "
        "exigindo melhores condições de trabalho e reajuste salarial para toda a categoria."
    )
    assert resultado.idioma == "pt"


def test_detecta_frances() -> None:
    resultado = detectar(
        "Le syndicat a annoncé une grève générale pour la semaine prochaine, exigeant de "
        "meilleures conditions de travail pour tous les employés du secteur."
    )
    assert resultado.idioma == "fr"


def test_texto_curto_demais_nao_detecta() -> None:
    resultado = detectar("oi")
    assert resultado.idioma is None


def test_texto_vazio_nao_detecta() -> None:
    assert detectar("").idioma is None


def test_multilingue_true_quando_mistura() -> None:
    amostras = [
        "O sindicato anunciou uma greve geral na fábrica na próxima semana em protesto.",
        "The union announced a general strike at the factory next week in protest today.",
        "Le syndicat a annoncé une grève générale à l'usine la semaine prochaine hier.",
    ]
    assert multilingue(amostras) is True


def test_multilingue_false_quando_dominante() -> None:
    amostras = [
        "O sindicato anunciou uma greve geral na fábrica na próxima semana em protesto.",
        "Os trabalhadores da fábrica se reuniram para discutir a paralisação total agora.",
        "A central sindical apoiou a greve dos metalúrgicos naquela cidade grande hoje.",
    ]
    assert multilingue(amostras) is False
