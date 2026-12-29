#!/usr/bin/env bash
set -eo pipefail

echo "[entrypoint] Iniciando Thainan Supermemory Local..."

APP_DIR="${APP_DIR:-/data/app}"
if [ ! -f "$APP_DIR/llmproxy.py" ] && [ -f "/app/llmproxy.py" ]; then
    APP_DIR="/app"
fi

DATA_DIR="${SUPERMEMORY_DATA_DIR:-/data}"
mkdir -p "$DATA_DIR/bin" "$DATA_DIR/models" "$DATA_DIR/cache"

# Limpa logs antigos para manter tamanho sob controle se necessário
[ -f "$DATA_DIR/llmproxy.log" ] && tail -n 500 "$DATA_DIR/llmproxy.log" > "$DATA_DIR/llmproxy.log.tmp" && mv "$DATA_DIR/llmproxy.log.tmp" "$DATA_DIR/llmproxy.log" 2>/dev/null || true

# 1. Carrega chave do 9Router (OPENAI_API_KEY) de forma segura
if [ -z "${OPENAI_API_KEY:-}" ]; then
    for kf in "$DATA_DIR/niner_key" "$DATA_DIR/openai_api_key" "$DATA_DIR/llm.env"; do
        if [ -s "$kf" ]; then
            # Lê chave sem ecoar em logs
            if grep -q '^NINER_KEY=' "$kf" 2>/dev/null; then
                OPENAI_API_KEY=$(grep '^NINER_KEY=' "$kf" | cut -d= -f2- | tr -d '\r\n ')
            elif grep -q '^OPENAI_API_KEY=' "$kf" 2>/dev/null; then
                OPENAI_API_KEY=$(grep '^OPENAI_API_KEY=' "$kf" | cut -d= -f2- | tr -d '\r\n ')
            else
                OPENAI_API_KEY=$(head -n 1 "$kf" | tr -d '\r\n ')
            fi
            export OPENAI_API_KEY
            echo "[entrypoint] Chave do 9Router carregada de $kf com sucesso."
            break
        fi
    done
    if [ -z "${OPENAI_API_KEY:-}" ] && [ -s "/vkb/config.json" ]; then
        OPENAI_API_KEY=$(python3 -c "import json; print(json.load(open('/vkb/config.json')).get('llm_key', ''))" 2>/dev/null || true)
        if [ -n "$OPENAI_API_KEY" ]; then
            export OPENAI_API_KEY
            echo "[entrypoint] Chave do 9Router importada de /vkb/config.json com sucesso."
        fi
    fi
fi
if [ -z "${OPENAI_API_KEY:-}" ]; then
    echo "[entrypoint] AVISO: Chave do 9Router não configurada."
    echo "[entrypoint] Crie ${DATA_DIR}/niner_key contendo a chave do 9Router para habilitar reescrita e resumos por IA."
fi

# 2. Configura variáveis de ambiente do supermemory-server e llmproxy
export SUPERMEMORY_DISABLE_TELEMETRY=1
export SUPERMEMORY_NO_UPDATE_CHECK=1
export NO_UPDATE_CHECK=1
export SUPERMEMORY_NO_OPEN=1
export NO_OPEN=1
export SUPERMEMORY_HOST=0.0.0.0
export HOST=0.0.0.0
export PORT=6767
export SUPERMEMORY_DATA_DIR="$DATA_DIR"
export OPENAI_BASE_URL="${OPENAI_BASE_URL:-http://127.0.0.1:20129/v1}"
export OPENAI_MODEL="${OPENAI_MODEL:-ag/gemini-3.8-flash-high}"
export TARGET_BASE_URL="${TARGET_BASE_URL:-http://192.168.18.171:20128}"
export SUPERMEMORY_KEY_FILE="$DATA_DIR/local_key"
export RIVET__PEGBOARD__ENVOY_LOST_THRESHOLD="${RIVET__PEGBOARD__ENVOY_LOST_THRESHOLD:-300000}"

# 4. Inicia llmproxy em background, com vigia que o religa se ele morrer.
#    O vigia so cuida do llmproxy: nao toca no supermemory-server.
#    Pausa de 3 s entre tentativas; se ele cair em menos de 30 s, a pausa dobra (ate 60 s).
#    Para testar/forcar um religamento: criar a pasta $DATA_DIR/llmproxy-reiniciar
#    (o vigia apaga a pasta e mata o llmproxy; o laco o sobe de novo).
LLMPROXY_LOG="$DATA_DIR/llmproxy.log"
LLMPROXY_PIDFILE="${LLMPROXY_PIDFILE:-/tmp/llmproxy.pid}"
LLMPROXY_TRIGGER="${LLMPROXY_TRIGGER:-$DATA_DIR/llmproxy-reiniciar}"
LLMPROXY_MIN_PAUSE="${LLMPROXY_MIN_PAUSE:-3}"
LLMPROXY_MAX_PAUSE="${LLMPROXY_MAX_PAUSE:-60}"
LLMPROXY_POLL="${LLMPROXY_POLL:-5}"
SERVER_PIDFILE="${SERVER_PIDFILE:-/tmp/supermemory-server.pid}"
SERVER_TEST_TRIGGER="${SERVER_TEST_TRIGGER:-$DATA_DIR/servidor-teste-queda}"

llmproxy_watch() {
    local child="" rc started pause="$LLMPROXY_MIN_PAUSE" ran wait_for
    trap 'kill -TERM "$child" 2>/dev/null; wait "$child" 2>/dev/null; rm -f "$LLMPROXY_PIDFILE"; exit 0' TERM INT
    while true; do
        started=$(date +%s)
        python3 -u "$APP_DIR/llmproxy.py" >> "$LLMPROXY_LOG" 2>&1 &
        child=$!
        echo "$child" > "$LLMPROXY_PIDFILE"
        rc=0
        wait "$child" || rc=$?
        ran=$(( $(date +%s) - started ))
        # Rodou bem (>= 30 s): volta a pausa minima. Quedas seguidas e rapidas: pausa dobra.
        [ "$ran" -ge 30 ] && pause="$LLMPROXY_MIN_PAUSE"
        wait_for="$pause"
        if [ "$ran" -lt 30 ]; then
            pause=$(( pause * 2 )); [ "$pause" -gt "$LLMPROXY_MAX_PAUSE" ] && pause="$LLMPROXY_MAX_PAUSE"
        fi
        msg="[llmproxy-vigia] $(date -u +%Y-%m-%dT%H:%M:%SZ) llmproxy saiu (codigo $rc, rodou ${ran}s); religando em ${wait_for}s"
        echo "$msg" >> "$LLMPROXY_LOG"
        echo "$msg"
        sleep "$wait_for" & wait $! || true
    done
}

llmproxy_trigger_poll() {
    trap 'exit 0' TERM INT
    while true; do
        if [ -d "$LLMPROXY_TRIGGER" ]; then
            rmdir "$LLMPROXY_TRIGGER" 2>/dev/null || rm -rf "$LLMPROXY_TRIGGER" 2>/dev/null || true
            if [ -s "$LLMPROXY_PIDFILE" ]; then
                pid=$(cat "$LLMPROXY_PIDFILE" 2>/dev/null || true)
                msg="[llmproxy-vigia] $(date -u +%Y-%m-%dT%H:%M:%SZ) pedido de religamento ($LLMPROXY_TRIGGER): matando llmproxy pid $pid"
                echo "$msg" >> "$LLMPROXY_LOG"; echo "$msg"
                kill -KILL "$pid" 2>/dev/null || true
            fi
        fi
        # Teste do religamento do servidor (1.0.7): criar a pasta $DATA_DIR/servidor-teste-queda
        # manda SIGSEGV só ao supermemory-server; o laço do entrypoint o religa e anota em quedas.log.
        if [ -d "$SERVER_TEST_TRIGGER" ]; then
            rmdir "$SERVER_TEST_TRIGGER" 2>/dev/null || rm -rf "$SERVER_TEST_TRIGGER" 2>/dev/null || true
            if [ -s "$SERVER_PIDFILE" ]; then
                spid=$(cat "$SERVER_PIDFILE" 2>/dev/null || true)
                echo "[server-vigia] $(date -u +%Y-%m-%dT%H:%M:%SZ) teste de queda ($SERVER_TEST_TRIGGER): SIGSEGV no supermemory-server pid $spid"
                [ -n "$spid" ] && kill -SEGV "$spid" 2>/dev/null || true
            fi
        fi
        sleep "$LLMPROXY_POLL" & wait $! || true
    done
}

echo "[entrypoint] Iniciando llmproxy (porta 20129) com vigia: religa sozinho se ele cair (log em $LLMPROXY_LOG)."
llmproxy_watch &
PROXY_PID=$!
llmproxy_trigger_poll &
POLL_PID=$!

# Aguarda llmproxy responder
for i in $(seq 1 15); do
    if python3 -c "import socket; s = socket.socket(); s.connect(('127.0.0.1', 20129)); s.close()" 2>/dev/null; then
        echo "[entrypoint] llmproxy pronto e ouvindo em 127.0.0.1:20129."
        break
    fi
    sleep 0.5
done

# 5. Baixa / verifica binário oficial do supermemory-server
echo "[entrypoint] Verificando binário do supermemory-server..."
SUPERMEMORY_BIN_PATH="$DATA_DIR/bin/supermemory-server" python3 "$APP_DIR/download_supermemory.py"

# 6. Prepara finalização graciosa (trap SIGTERM / SIGINT)
STOPPING=0
cleanup() {
    STOPPING=1
    echo "[entrypoint] Recebido sinal de parada. Encerrando serviços..."
    # Um SIGTERM só pro processo do servidor (1.0.13). O servidor grava o banco ao sair; um 2º SIGTERM
    # (antes ia também pro grupo, que tem o próprio servidor) mata o Bun no meio quando só o handler
    # "once" dele está registrado, e o despejo final se perde. O grupo só leva TERM depois que ele saiu.
    if [ -n "${SERVER_PID:-}" ]; then
        kill -TERM "$SERVER_PID" 2>/dev/null || true
        wait "$SERVER_PID" 2>/dev/null || true
        kill -TERM -- "-$SERVER_PID" 2>/dev/null || true
    fi
    if [ -n "${PROXY_PID:-}" ]; then
        kill -TERM "$PROXY_PID" 2>/dev/null || true
    fi
    if [ -n "${POLL_PID:-}" ]; then
        kill -TERM "$POLL_PID" 2>/dev/null || true
    fi
    wait "${PROXY_PID:-}" 2>/dev/null || true
    # Fecha a ponta de escrita mantida aberta no FIFO: o filtro recebe EOF e sai.
    exec 3>&- 2>/dev/null || true
    if [ -n "${FILTER_PID:-}" ]; then
        kill -TERM "$FILTER_PID" 2>/dev/null || true
    fi
    echo "[entrypoint] Serviços finalizados."
    exit 0
}
trap cleanup SIGTERM SIGINT SIGQUIT

# 7. Inicia supermemory-server com saída filtrada para redação da chave,
#    com vigia que o religa sem derrubar o container (1.0.7).
#    Motivo: o Bun 1.3.4 embutido no server v0.0.9 cai com segfault/pas panic no GC
#    (supermemoryai/supermemory#1941, #1983). Antes o entrypoint saía e o Docker
#    religava o container inteiro (~90 s fora); agora o servidor volta em ~5 s.
#    Cada queda vai para $DATA_DIR/quedas.log (horário UTC-03, código, sinal).
#    Mais de SERVER_BURST_MAX quedas em SERVER_BURST_WINDOW s: espera SERVER_BURST_PAUSE s.
SERVER_BIN="${SERVER_BIN:-$DATA_DIR/bin/supermemory-server}"
QUEDAS_LOG="${QUEDAS_LOG:-$DATA_DIR/quedas.log}"
SERVER_RESTART_PAUSE="${SERVER_RESTART_PAUSE:-5}"
SERVER_BURST_MAX="${SERVER_BURST_MAX:-5}"
SERVER_BURST_WINDOW="${SERVER_BURST_WINDOW:-300}"
SERVER_BURST_PAUSE="${SERVER_BURST_PAUSE:-60}"
FIFO="${SM_FIFO:-/tmp/sm_stdout.fifo}"
SERVER_PIDFILE="${SERVER_PIDFILE:-/tmp/supermemory-server.pid}"

# Mantém só as últimas 1000 linhas do log de quedas.
[ -f "$QUEDAS_LOG" ] && tail -n 1000 "$QUEDAS_LOG" > "$QUEDAS_LOG.tmp" 2>/dev/null && mv "$QUEDAS_LOG.tmp" "$QUEDAS_LOG" 2>/dev/null || true

hora_brt() { TZ='<-03>3' date '+%Y-%m-%d %H:%M:%S -03'; }

rm -f "$FIFO"
mkfifo "$FIFO"
# A shell segura uma ponta de escrita (fd 3) no FIFO: quando o servidor morre,
# o filtro não recebe EOF e continua vivo para o próximo servidor.
exec 3<>"$FIFO"

python3 -u "$APP_DIR/filter_stream.py" < "$FIFO" &
FILTER_PID=$!

# Sem core dump (1.0.8): o Bun gravava ~3 GB em / do container a cada queda e o processo
# levava ~65 s pra morrer, atrasando o religamento. Vale pra este shell e tudo que ele inicia.
ulimit -c 0 2>/dev/null || ulimit -S -c 0 2>/dev/null || true
echo "[entrypoint] limite de core dump: soft $(ulimit -S -c) / hard $(ulimit -H -c) (0 = desligado)"

QUEDAS_RECENTES=""
while [ "$STOPPING" = "0" ]; do
    echo "[entrypoint] Iniciando supermemory-server na porta 6767..."
    started=$(date +%s)
    # Grupo de processos próprio (setsid), para limpar filhos que sobrarem depois de uma queda.
    if command -v setsid >/dev/null 2>&1; then
        setsid stdbuf -oL -eL "$SERVER_BIN" > "$FIFO" 2>&1 3>&- &
    else
        stdbuf -oL -eL "$SERVER_BIN" > "$FIFO" 2>&1 3>&- &
    fi
    SERVER_PID=$!
    echo "$SERVER_PID" > "$SERVER_PIDFILE"
    # Confere no log que as variáveis BUN_JSC_* chegaram ao processo (só elas; nada de chaves).
    ( sleep 3; v=$(tr '\0' '\n' < "/proc/$SERVER_PID/environ" 2>/dev/null | grep '^BUN_JSC_' | tr '\n' ' ' || true); c=$(awk '/^Max core file size/ {print $5 "/" $6}' "/proc/$SERVER_PID/limits" 2>/dev/null || true); echo "[server-vigia] servidor pid $SERVER_PID no ar; core: ${c:-?}; env: ${v:-nenhuma BUN_JSC_}" ) &

    # Aguarda supermemory-server finalizar
    rc=0
    wait "$SERVER_PID" || rc=$?
    [ "$STOPPING" = "1" ] && break
    now=$(date +%s)
    ran=$(( now - started ))
    # Mata o que sobrou do grupo do servidor morto (ex.: processos filhos presos em porta).
    kill -KILL -- "-$SERVER_PID" 2>/dev/null || true
    rm -f "$SERVER_PIDFILE"

    if [ "$rc" -gt 128 ]; then
        sig=$(kill -l $(( rc - 128 )) 2>/dev/null || echo "?")
        motivo="codigo $rc (sinal SIG$sig)"
    else
        motivo="codigo $rc (sem sinal)"
    fi

    # Quedas na janela recente (inclui esta).
    novo=""; n=0
    for t in $QUEDAS_RECENTES $now; do
        if [ $(( now - t )) -lt "$SERVER_BURST_WINDOW" ]; then novo="$novo $t"; n=$(( n + 1 )); fi
    done
    QUEDAS_RECENTES="$novo"
    pausa="$SERVER_RESTART_PAUSE"
    [ "$n" -gt "$SERVER_BURST_MAX" ] && pausa="$SERVER_BURST_PAUSE"

    linha="$(hora_brt) | queda do supermemory-server | $motivo | rodou ${ran}s | quedas em $(( SERVER_BURST_WINDOW / 60 )) min: $n | religando em ${pausa}s"
    echo "$linha" >> "$QUEDAS_LOG"
    echo "[server-vigia] $linha"

    sleep "$pausa" & wait $! || true
done
