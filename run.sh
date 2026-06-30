#!/bin/bash
# Arranca el auditor de llamadas. Uso:  ./run.sh
set -e
cd "$(dirname "$0")"

if [ ! -d ".venv" ]; then
  echo "Creando entorno virtual (.venv)…"
  python3 -m venv .venv
fi
source .venv/bin/activate

if ! python -c "import fastapi" 2>/dev/null; then
  echo "Instalando dependencias…"
  pip install -q --upgrade pip
  pip install -q -r requirements.txt
fi

if [ -z "$OPENAI_API_KEY" ]; then
  echo "⚠️  No está seteada la variable OPENAI_API_KEY."
  echo "    Corré:  export OPENAI_API_KEY='tu-api-key'   y volvé a ejecutar ./run.sh"
  exit 1
fi

echo "▶  Servidor en  http://localhost:8000   (Ctrl+C para frenar)"
exec uvicorn app:app --host 127.0.0.1 --port 8000
