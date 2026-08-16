#!/usr/bin/env bash
# SyndiTracker — duplo clique para abrir (macOS: Finder torna .command executável
# automaticamente na maioria das instalações; se "não pode ser aberto por vir de um
# desenvolvedor não identificado", clique com o botão direito → Abrir, uma vez).
# Cria o ambiente na primeira vez (alguns minutos, só acontece uma vez), depois sobe a
# UI web e abre o navegador sozinho.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

PYTHON_BIN=""
for candidato in python3.13 python3.12 python3; do
  if command -v "$candidato" >/dev/null 2>&1; then
    PYTHON_BIN="$candidato"
    break
  fi
done

if [ -z "$PYTHON_BIN" ]; then
  echo
  echo "Python não foi encontrado neste computador."
  echo "Instale em https://www.python.org/downloads/ (ou 'brew install python@3.12')."
  echo "Depois rode este arquivo de novo."
  echo
  read -r -p "Pressione Enter para fechar..."
  exit 1
fi

if [ ! -x ".venv/bin/synditracker" ]; then
  echo "Preparando o SyndiTracker pela primeira vez — leva alguns minutos..."
  "$PYTHON_BIN" -m venv .venv
  ./.venv/bin/python -m pip install --disable-pip-version-check -q --upgrade pip
  ./.venv/bin/python -m pip install --disable-pip-version-check -q -e .
fi

if [ ! -f ".env" ] && [ -f ".env.example" ]; then
  cp ".env.example" ".env"
fi

./.venv/bin/synditracker start
read -r -p "Pressione Enter para fechar..."
