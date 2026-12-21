#!/usr/bin/env bash
# Teste do vigia do llmproxy (entrypoint.sh): mata o llmproxy e confere que ele volta sozinho.
# Uso: bash test_llmproxy_vigia.sh   (sobe o llmproxy real na porta 29129, sem rede externa)
set -eo pipefail
APP="$(cd "$(dirname "$0")" && pwd)"
T=$(mktemp -d); export APP_DIR=$APP DATA_DIR=$T LISTEN_PORT=29129 LLMPROXY_PIDFILE=$T/pid LLMPROXY_MIN_PAUSE=1 LLMPROXY_POLL=1 TARGET_BASE_URL=http://127.0.0.1:9
# extrai o bloco do vigia do entrypoint real
BLOCK=$(sed -n '/^LLMPROXY_LOG=/,/^POLL_PID=\$!/p' $APP/entrypoint.sh)
eval "$BLOCK"
up(){ for i in $(seq 1 40); do python3 -c "import socket;socket.create_connection(('127.0.0.1',29129),1).close()" 2>/dev/null && return 0; sleep 0.25; done; return 1; }
up || { echo "FALHA: llmproxy nao subiu"; exit 1; }
echo "1) llmproxy no ar, pid $(cat $T/pid)"
P1=$(cat $T/pid); kill -KILL $P1; sleep 0.5
up && P2=$(cat $T/pid) && [ "$P2" != "$P1" ] || { echo "FALHA: nao religou apos SIGKILL"; exit 1; }
echo "2) morto com SIGKILL ($P1) e religado sozinho ($P2)"
sleep 1; mkdir $T/llmproxy-reiniciar; sleep 3
up && P3=$(cat $T/pid) && [ "$P3" != "$P2" ] && [ ! -d $T/llmproxy-reiniciar ] || { echo "FALHA: gatilho nao religou"; exit 1; }
echo "3) gatilho llmproxy-reiniciar: religado ($P3), pasta apagada"
kill -TERM $PROXY_PID $POLL_PID; wait $PROXY_PID 2>/dev/null || true; wait $POLL_PID 2>/dev/null || true; sleep 0.5
if kill -0 $P3 2>/dev/null; then echo "FALHA: llmproxy sobrou"; exit 1; else echo "4) SIGTERM no vigia encerrou o llmproxy e o vigia"; fi
n=$(grep -c 'llmproxy-vigia' $T/llmproxy.log); [ "$n" -ge 3 ] || { echo "FALHA: log do vigia com $n linhas"; exit 1; }; echo "linhas de vigia no log: $n"
grep 'llmproxy-vigia' $T/llmproxy.log
rm -rf $T
echo "OK: vigia do llmproxy"
