#!/bin/bash
cd "$(dirname "$0")"
export LANG="${LANG:-ru_RU.UTF-8}"
export LC_ALL="${LC_ALL:-ru_RU.UTF-8}"

PY=""
for cand in python3 /usr/bin/python3 /opt/homebrew/bin/python3 /usr/local/bin/python3; do
  if command -v "$cand" >/dev/null 2>&1 || [ -x "$cand" ]; then
    if "$cand" -c "import tkinter" >/dev/null 2>&1; then
      PY="$cand"
      break
    fi
  fi
done

if [ -z "$PY" ]; then
  echo "Не найден python3 с tkinter."
  echo "Установите Python с python.org или: brew install python-tk"
  read -r -p "Enter — закрыть… " _
  exit 1
fi

exec "$PY" -m sr_exp_app
