#!/usr/bin/env bash
# Teste do religamento do supermemory-server (entrypoint.sh, 1.0.7/1.0.8), com servidor falso.
# Uso: bash test_server_vigia.sh   (não usa rede nem o binário real)
set -eo pipefail
APP="$(cd "$(dirname "$0")" && pwd)"
T=$(mktemp -d)
export APP_DIR=$APP DATA_DIR=$T SUPERMEMORY_KEY_FILE=$T/local_key SM_FIFO=$T/fifo SERVER_PIDFILE=$T/server.pid \
       QUEDAS_LOG=$T/quedas.log SERVER_RESTART_PAUSE=1 SERVER_BURST_MAX=2 SERVER_BURST_WINDOW=300 SERVER_BURST_PAUSE=6 \
       BUN_JSC_useConcurrentGC=0 BUN_JSC_numberOfGCMarkers=1
# Servidor falso: modo "fica" (imprime e dorme) ou "cai" (sai com código 3 na hora), lido de $T/modo.
cat > $T/fake.sh <<'F'
#!/usr/bin/env bash
echo "fake server $$ modo=$(cat "$DATA_DIR/modo") chave sm_ABCDEFGHIJKLMNOPQRSTUVWXYZ123"
sleep 30 & echo $! > "$DATA_DIR/filho.pid"
[ "$(cat "$DATA_DIR/modo")" = cai ] && exit 3
wait
F
chmod +x $T/fake.sh; export SERVER_BIN=$T/fake.sh
echo fica > $T/modo
BLOCK=$(sed -n '/^# 6. Prepara finaliza/,$p' "$APP/entrypoint.sh")
( eval "$BLOCK" ) > $T/out.log 2>&1 &
MAIN=$!
pidup(){ for i in $(seq 1 40); do [ -s $T/server.pid ] && [ "$(cat $T/server.pid)" != "${1:-}" ] && kill -0 "$(cat $T/server.pid)" 2>/dev/null && return 0; sleep 0.25; done; return 1; }
pidup || { echo "FALHA: servidor nao subiu"; cat $T/out.log; exit 1; }
P1=$(cat $T/server.pid); F1=$(cat $T/filho.pid); echo "1) servidor falso no ar pid $P1"
sleep 3.5; grep -q "limite de core dump: soft 0 / hard 0" $T/out.log && grep -q "core: 0/0;" $T/out.log && echo "2a) core dump desligado: $(grep -o 'core: [^;]*' $T/out.log | head -1)" || { echo "FALHA: core dump nao desligado"; cat $T/out.log; exit 1; }
grep -q "env: BUN_JSC_" $T/out.log && echo "2) env conferida no log: $(grep -o 'env: .*' $T/out.log | head -1)" || { echo "FALHA: env nao logada"; cat $T/out.log; exit 1; }
t0=$(date +%s); kill -SEGV $P1
pidup $P1 || { echo "FALHA: nao religou"; cat $T/out.log; exit 1; }
t1=$(date +%s); echo "3) SIGSEGV em $P1 -> religado $(cat $T/server.pid) em $((t1-t0)) s"
kill -0 $F1 2>/dev/null && { echo "FALHA: filho do servidor morto sobrou"; exit 1; } || echo "4) filho do servidor morto foi limpo"
grep -q "SIGSEGV" $T/quedas.log && echo "5) quedas.log: $(tail -1 $T/quedas.log)" || { echo "FALHA: quedas.log"; exit 1; }
grep -q "REDACTED" $T/out.log && ! grep -q "sm_ABCDEF" $T/out.log && [ $(grep -c "fake server" $T/out.log) -ge 2 ] && echo "6) filtro seguiu vivo entre servidores e escondeu a chave" || { echo "FALHA: filtro"; cat $T/out.log; exit 1; }
# Rajada: servidor que cai na hora. Com BURST_MAX=2, a 3a queda em 5 min espera 6 s.
echo cai > $T/modo; P=$(cat $T/server.pid); kill -KILL $P
sleep 5
n=$(grep -c "religando em 1s" $T/quedas.log); b=$(grep -c "religando em 6s" $T/quedas.log)
[ "$b" -ge 1 ] && echo "7) rajada: $n quedas com pausa 1 s, depois pausa de 6 s ($b)" || { echo "FALHA: rajada sem pausa longa"; cat $T/quedas.log; exit 1; }
echo fica > $T/modo
kill -TERM $MAIN; sleep 2
kill -0 $MAIN 2>/dev/null && { echo "FALHA: entrypoint nao saiu no SIGTERM"; exit 1; } || echo "8) SIGTERM encerrou o laço"
cat $T/quedas.log
rm -rf $T; echo "OK: vigia do supermemory-server"
