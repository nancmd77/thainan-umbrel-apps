#!/usr/bin/env bash
# Teste da parada (1.0.13): no SIGTERM do container, o servidor recebe UM SIGTERM só e tem tempo de
# gravar o banco. Servidor falso imita o supermemory-server: handler "once" (o 2º SIGTERM mata na hora)
# e um despejo de 2 s ao sair. Uso: bash test_parada_um_sigterm.sh [entrypoint.sh]   (sem rede)
set -eo pipefail
APP="$(cd "$(dirname "$0")" && pwd)"
EP="${1:-$APP/entrypoint.sh}"
T=$(mktemp -d)
export APP_DIR=$APP DATA_DIR=$T SUPERMEMORY_KEY_FILE=$T/local_key SM_FIFO=$T/fifo SERVER_PIDFILE=$T/server.pid \
       QUEDAS_LOG=$T/quedas.log SERVER_RESTART_PAUSE=1
cat > $T/fake.py <<'F'
import os, signal, sys, time
d = os.environ["DATA_DIR"]
def sair(sig, frame):
    signal.signal(signal.SIGTERM, signal.SIG_DFL)   # "once": o próximo SIGTERM mata
    time.sleep(2)                                   # despejo do banco
    open(os.path.join(d, "despejo.ok"), "w").write("ok")
    sys.exit(0)
signal.signal(signal.SIGTERM, sair)
print("fake server pronto", flush=True)
while True:
    time.sleep(1)
F
printf '#!/bin/sh\nexec python3 %s/fake.py\n' "$T" > $T/fake.sh; chmod +x $T/fake.sh; export SERVER_BIN=$T/fake.sh
BLOCK=$(sed -n '/^# 6. Prepara finaliza/,$p' "$EP")
( eval "$BLOCK" ) > $T/out.log 2>&1 &
MAIN=$!
for i in $(seq 1 40); do grep -q "fake server pronto" $T/out.log 2>/dev/null && break; sleep 0.25; done
grep -q "fake server pronto" $T/out.log || { echo "FALHA: servidor falso nao subiu"; cat $T/out.log; exit 1; }
sleep 1
t0=$(date +%s); kill -TERM $MAIN
for i in $(seq 1 60); do kill -0 $MAIN 2>/dev/null || break; sleep 0.25; done
t1=$(date +%s)
if [ -f $T/despejo.ok ]; then
    echo "OK: um SIGTERM so, despejo final gravado (parada em $((t1-t0)) s)"; rm -rf $T; exit 0
fi
echo "FALHA: o servidor morreu antes de gravar o banco (2o SIGTERM)"; cat $T/out.log; rm -rf $T; exit 1
