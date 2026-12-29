#!/bin/bash
# testers: pega o job mais antigo de /testers/jobs (um JSON) quando o clube local está no head pedido,
# sem PAUSA e com o load do Nonve até 12, e roda a rodada (rodada.sh).
set -u
T=${T:-/testers}; O=${O:-/opt/t/atual}; B=${B:-/app-bin}; PUB=${PUB:-/run-pub}
st() { printf '%s %s\n' "$(date '+%F %T')" "$*" > $T/status.txt; }
if [ ! -f "$T/sonda.txt" ]; then
  python3 - > "$T/sonda.txt" <<'PY'
from http.client import HTTPConnection, HTTPException
from time import sleep

for i in range(5):
    conn = HTTPConnection("llm", 8317, timeout=5)
    try:
        conn.request("GET", "/v1/models")
        status = conn.getresponse().status
    except (OSError, HTTPException):
        status = 0
    finally:
        conn.close()
    if status not in (0, 502, 503, 504):
        break
    if i < 4:
        sleep(5)
print(f"sonda tnet: HTTP {status:03d}")
PY
fi
[ -f $O/.ok ] || { st "esperando as ferramentas (prep)"; exit 0; }
JOB=$(ls $T/jobs/*.json 2>/dev/null | sort | head -1)
[ -n "$JOB" ] || { st "ocioso, sem job"; exit 0; }
[ -f $T/PAUSA ] && { st "PAUSA: $(head -c 200 $T/PAUSA)"; exit 0; }
LOAD=$(cut -d' ' -f1 /proc/loadavg)
if awk "BEGIN{exit !($LOAD > 12)}"; then st "esperando: load do Nonve $LOAD acima de 12"; exit 0; fi
SHA=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["sha"])' "$JOB") || { mv "$JOB" "$JOB.invalido"; exit 0; }
SHA_PRONTO=$(cut -d' ' -f1 "$PUB/pronto" 2>/dev/null)
HEAD_ATUAL=$(cat "$PUB/head" 2>/dev/null || printf '%s' "$SHA_PRONTO")
if [ "$SHA_PRONTO" != "$SHA" ] || [ "$HEAD_ATUAL" != "$SHA" ]; then
  st "esperando o clube local em $SHA (está em ${HEAD_ATUAL:-nada})"
  exit 0
fi
st "rodando $(basename "$JOB")"
bash "$B/rodada.sh" "$JOB" > "$T/rodada-atual.log" 2>&1
rc=$?
tentativas=${JOB%.json}.tentativas
motivo=
if [ "$rc" -eq 3 ]; then
  n=$(cat "$tentativas" 2>/dev/null)
  [[ "$n" =~ ^[0-2]$ ]] || n=0
  n=$((n + 1))
  printf '%s\n' "$n" > "$tentativas" || exit 1
  motivo=$(grep -m1 '^clube local fora: ' "$T/rodada-atual.log")
  motivo=${motivo:-clube local fora: sem detalhe}
  if [ "$n" -lt 3 ]; then
    st "tentativa $n/3 de $(basename "$JOB"): $motivo; nova tentativa em 120 s"
    sleep 120
    exit 0
  fi
  printf '%s\n' "$motivo" > "${JOB%.json}.erro" || exit 1
  mkdir -p "$T/jobs/feitos" && mv -f "${JOB%.json}.erro" "$T/jobs/feitos/" || exit 1
fi
mkdir -p "$T/jobs/feitos" && mv -f "$JOB" "$T/jobs/feitos/" || exit 1
rm -f "$tentativas"
st "terminou $(basename "$JOB") rc=$rc${motivo:+: $motivo}"
