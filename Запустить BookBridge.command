#!/bin/zsh
cd -- "$(dirname -- "$0")" || exit 1
if [[ ! -x .venv/bin/python ]]; then
  echo "Откройте README.md: требуется Python и установка зависимостей."
  read '?Нажмите Enter, чтобы закрыть окно.'
  exit 1
fi
.venv/bin/python - <<'PY'
import urllib.request,webbrowser,sys
from bookbridge.settings import config
c=config();url='http://127.0.0.1:'+str(c['app']['port'])+'/'
try:
    with urllib.request.urlopen(url,timeout=2) as r:
        if 'BookBridge' not in r.headers.get('Server',''):sys.exit(1)
    webbrowser.open(url);sys.exit(0)
except Exception:sys.exit(1)
PY
if [[ $? -eq 0 ]]; then exit 0; fi
exec .venv/bin/python -m bookbridge.server
