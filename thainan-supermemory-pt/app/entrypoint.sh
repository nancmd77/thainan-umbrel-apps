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
cleanup() {
    echo "[entrypoint] Recebido sinal de parada. Encerrando serviços..."
    if [ -n "${SERVER_PID:-}" ]; then
        kill -TERM "$SERVER_PID" 2>/dev/null || true
    fi
    if [ -n "${PROXY_PID:-}" ]; then
        kill -TERM "$PROXY_PID" 2>/dev/null || true
    fi
    if [ -n "${POLL_PID:-}" ]; then
        kill -TERM "$POLL_PID" 2>/dev/null || true
    fi
    if [ -n "${FILTER_PID:-}" ]; then
        kill -TERM "$FILTER_PID" 2>/dev/null || true
    fi
    wait "${SERVER_PID:-}" 2>/dev/null || true
    wait "${PROXY_PID:-}" 2>/dev/null || true
    echo "[entrypoint] Serviços finalizados."
    exit 0
}
trap cleanup SIGTERM SIGINT SIGQUIT

# 7. Inicia supermemory-server com saída filtrada para redação da chave
FIFO=/tmp/sm_stdout.fifo
rm -f "$FIFO"
mkfifo "$FIFO"

python3 -u "$APP_DIR/filter_stream.py" < "$FIFO" &
FILTER_PID=$!

echo "[entrypoint] Iniciando supermemory-server na porta 6767..."
stdbuf -oL -eL "$DATA_DIR/bin/supermemory-server" > "$FIFO" 2>&1 &
SERVER_PID=$!

# Aguarda supermemory-server finalizar
wait "$SERVER_PID"
