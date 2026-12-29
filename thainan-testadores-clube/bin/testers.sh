#!/bin/bash
# testers: pega o job mais antigo de /testers/jobs (um JSON) quando o clube local está no head pedido,
# sem PAUSA e com o load do Nonve até 12, e roda a rodada (rodada.sh).
set -u
T=/testers; O=/opt/t/atual
st() { printf '%s %s\n' "$(date '+%F %T')" "$*" > $T/status.txt; }
[ -f $O/.ok ] || { st "esperando as ferramentas (prep)"; exit 0; }
JOB=$(ls $T/jobs/*.json 2>/dev/null | sort | head -1)
[ -n "$JOB" ] || { st "ocioso, sem job"; exit 0; }
[ -f $T/PAUSA ] && { st "PAUSA: $(head -c 200 $T/PAUSA)"; exit 0; }
LOAD=$(cut -d' ' -f1 /proc/loadavg)
if awk "BEGIN{exit !($LOAD > 12)}"; then st "esperando: load do Nonve $LOAD acima de 12"; exit 0; fi
SHA=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["sha"])' "$JOB") || { mv "$JOB" "$JOB.invalido"; exit 0; }
PRONTO=$(cut -d' ' -f1 /run-pub/pronto 2>/dev/null)
case "$PRONTO" in "$SHA"*) ;; *) st "esperando o clube local em $SHA (está em ${PRONTO:-nada})"; exit 0 ;; esac
st "rodando $(basename "$JOB")"
bash /app-bin/rodada.sh "$JOB" > "$T/rodada-atual.log" 2>&1
rc=$?
mkdir -p $T/jobs/feitos && mv -f "$JOB" $T/jobs/feitos/
st "terminou $(basename "$JOB") rc=$rc"
