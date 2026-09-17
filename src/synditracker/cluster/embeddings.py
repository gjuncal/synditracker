"""Embeddings multilíngues locais — sem custo por token, sem chave de API.
IMPLEMENTATION_PLAN.md §7 M5 / §8.

Modelo verificado nesta sessão, não presumido: `paraphrase-multilingual-MiniLM-L12-v2`
baixa e roda de verdade (~1min no primeiro carregamento, cacheado depois), 384
dimensões, similaridade cross-lingual pt/en para a mesma frase = 0.986. É menor que
BGE-M3/multilingual-e5-large (recomendação de produção do DESIGN.md §8) — troca
qualidade marginal por caber no tempo desta sessão. Nome do modelo é parâmetro, não
hardcoded fundo: trocar por BGE-M3 depois é mudar uma string, não reescrever nada.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np
from sentence_transformers import SentenceTransformer

MODELO_PADRAO = "paraphrase-multilingual-MiniLM-L12-v2"


class GeradorEmbeddings:
    """Uma instância por processo — carregar o modelo custa dezenas de segundos, não
    é para recriar por documento. `cache_dir`, se dado, persiste vetor por hash de
    (modelo, texto) em disco — evita reprocessar o mesmo texto em runs futuras."""

    def __init__(self, modelo: str = MODELO_PADRAO, *, cache_dir: Path | None = None) -> None:
        self._modelo_nome = modelo
        self._modelo = SentenceTransformer(modelo)
        self._cache_dir = cache_dir
        if cache_dir is not None:
            cache_dir.mkdir(parents=True, exist_ok=True)

    @property
    def dim(self) -> int:
        dimensao = self._modelo.get_embedding_dimension()
        if dimensao is None:
            raise RuntimeError("o modelo de embeddings não informou sua dimensão")
        return int(dimensao)

    @property
    def nome_modelo(self) -> str:
        return self._modelo_nome

    def embed(self, texto: str) -> np.ndarray:
        cache_path = self._caminho_cache(texto) if self._cache_dir is not None else None
        if cache_path is not None and cache_path.exists():
            resultado: np.ndarray = np.load(cache_path)
            return resultado
        vetor: np.ndarray = self._modelo.encode(
            texto, convert_to_numpy=True, normalize_embeddings=True
        )
        if cache_path is not None:
            np.save(cache_path, vetor)
        return vetor

    def embed_lote(self, textos: list[str]) -> np.ndarray:
        resultado: np.ndarray = self._modelo.encode(
            textos, convert_to_numpy=True, normalize_embeddings=True
        )
        return resultado

    def _caminho_cache(self, texto: str) -> Path:
        assert self._cache_dir is not None
        chave = hashlib.sha256(f"{self._modelo_nome}:{texto}".encode()).hexdigest()
        return self._cache_dir / f"{chave}.npy"
