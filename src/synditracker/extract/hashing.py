"""Hash de conteúdo bruto — dedup exata grátis (IMPLEMENTATION_PLAN.md §5)."""

from __future__ import annotations

import hashlib


def content_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
