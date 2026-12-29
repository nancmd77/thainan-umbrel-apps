#!/bin/bash
# clube_ok ID SHA ARQUIVO_JSON [ORIGEM]
clube_ok() {
  python3 - "$1" "$2" "$3" "${4:-http://localhost:8080}" "${SAUDE_S:-120}" <<'PY'
import http.client
import json
import signal
import sys
import time
from urllib.parse import urlsplit

id_, sha, arquivo, origem, segundos = sys.argv[1:]
url = urlsplit(origem)
prazo = float(segundos)
fim = time.monotonic() + prazo
rota = "/"
falha = "prazo esgotado"

class PrazoEsgotado(Exception):
    pass

def acabou(*_):
    raise PrazoEsgotado

signal.signal(signal.SIGALRM, acabou)
if prazo > 0:
    signal.setitimer(signal.ITIMER_REAL, prazo)
try:
    while time.monotonic() < fim:
        for rota in ("/", "/auth/v1/health", "/rest/v1/", "/api/health"):
            conn = http.client.HTTPConnection(url.hostname, url.port, timeout=2)
            try:
                conn.request("GET", rota)
                res = conn.getresponse()
                if res.status != 200:
                    falha = f"HTTP {res.status} (esperado 200)"
                    break
                if rota == "/" and b'<div id="root"' not in res.read(1024 * 1024):
                    falha = 'HTML sem <div id="root"'
                    break
            except (OSError, http.client.HTTPException) as exc:
                falha = f"sem resposta ({exc})"
                break
            finally:
                conn.close()
        else:
            sys.exit(0)
        time.sleep(min(1, max(0, fim - time.monotonic())))
except PrazoEsgotado:
    pass
finally:
    signal.setitimer(signal.ITIMER_REAL, 0)

msg = f"clube local fora: {rota}: {falha}"
with open(arquivo, "w") as f:
    json.dump({"id": id_, "sha": sha, "erro": msg}, f, ensure_ascii=False)
print(msg, file=sys.stderr)
sys.exit(3)
PY
}
