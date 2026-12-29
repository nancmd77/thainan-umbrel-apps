#!/bin/bash
# Replay SEM MODELO dos testes compilados (Explore-Compile-Replay) contra o clube local de um head novo.
# Playwright puro, contas fictícias do seed (/run-pub/contas.env), aparelhos 390/1440 que já vêm dentro de cada
# teste (test.use do wat). Roda no contêiner `testers` do app thainan-testadores-clube (Nonve). Nada de produção.
#
# Uso:
#   replay.sh --sha-novo <sha40> [--alvo base|pr-N] [--de catalogo|base|pr-N|<alvo>/<sha>]
#             [--diff arquivos.txt] [--patch diff.patch] [--repeticoes 3] [--id ID] [--saida DIR]
#             [--nomes "visitante-setup membro-x"] [--estabilidade 5]
#   --diff     lista de arquivos de `git diff --name-only <merge-base>..<head>` (o rotas/<pr>-<head7>.diff.txt da esteira).
#              Sem --diff = replay da base: toda quebra consistente é candidata a regressão.
#   --estabilidade N  roda TODOS os testes N vezes no próprio head (caminhos em estágio incluídos) e promove a
#              "ativo" os que passaram N/N (compilados.py estabilizar). Usar logo depois do `guardar` de uma rodada.
# Saída (em $RESULTADOS/<id>/replay/): selecao.json, passadas/passada-<k>.json, classificacao.json, RESUMO.md,
#   triagem/<nome>/{falha-*.png,erro.txt}, replay-meta.json.
# Código: 0 nada quebrou fora do diff; 1 há candidato a regressão (triagem); 2 uso; 4 clube local fora/head errado
#   ou tudo deu ambiente; 5 nada pra rodar.
set -u
AQUI=$(cd "$(dirname "$0")" && pwd)

# ---- interface com o pacote do app (dono: web-nonve); tudo por variável, com o padrão do contêiner testers
CLUBE_URL=${CLUBE_URL:-http://localhost:8080}
if [ -z "${COMPILADOS:-}" ]; then
  if [ -d /compilados ]; then COMPILADOS=/compilados; else COMPILADOS=/testers/compilados; fi
fi
RESULTADOS=${RESULTADOS:-/testers/out}
OPT=${OPT:-/opt/t/atual}
APP_BIN=${APP_BIN:-/app-bin}
ROTAS_JSON=${ROTAS_JSON:-$APP_BIN/rotas.json}
CONTAS_ENV=${CONTAS_ENV:-/run-pub/contas.env}
PRONTO=${PRONTO:-/run-pub/pronto}
PW_CLI=${PW_CLI:-$OPT/wat-pw/node_modules/@playwright/test/cli.js}
LOAD_MAX=${LOAD_MAX:-12}
ESPERA_CARGA_S=${ESPERA_CARGA_S:-1200}
REPLAY_WORKERS=${REPLAY_WORKERS:-1}
REPLAY_TIMEOUT_S=${REPLAY_TIMEOUT_S:-1500}
export COMPILADOS PATH="$OPT/node/bin:$PATH" PLAYWRIGHT_BROWSERS_PATH=${PLAYWRIGHT_BROWSERS_PATH:-/ms-playwright}

SHA=""; ALVO=""; DE=catalogo; DIFF=""; PATCH=""; REP=3; ID=""; SAIDA=""; NOMES=""; ESTAB=0
while [ $# -gt 0 ]; do
  case "$1" in
    --sha-novo) SHA=$2; shift 2 ;;
    --alvo) ALVO=$2; shift 2 ;;
    --de) DE=$2; shift 2 ;;
    --diff) DIFF=$2; shift 2 ;;
    --patch) PATCH=$2; shift 2 ;;
    --repeticoes) REP=$2; shift 2 ;;
    --id) ID=$2; shift 2 ;;
    --saida) SAIDA=$2; shift 2 ;;
    --nomes) NOMES=$2; shift 2 ;;
    --estabilidade) ESTAB=$2; shift 2 ;;
    *) echo "argumento desconhecido: $1" >&2; exit 2 ;;
  esac
done
echo "$SHA" | grep -Eq '^[0-9a-f]{40}$' || { echo "--sha-novo precisa de 40 hex" >&2; exit 2; }
[ -z "$ALVO" ] || echo "$ALVO" | grep -Eq '^(base|pr-[0-9]{1,6})$' || { echo "--alvo base|pr-N" >&2; exit 2; }
echo "$REP$ESTAB" | grep -Eq '^[0-9]+$' || { echo "--repeticoes/--estabilidade numéricos" >&2; exit 2; }
[ "$REP" -ge 1 ] && [ "$REP" -le 10 ] || { echo "--repeticoes entre 1 e 10" >&2; exit 2; }
[ -z "$DIFF" ] || [ -f "$DIFF" ] || { echo "--diff não existe: $DIFF" >&2; exit 2; }
[ -z "$PATCH" ] || [ -f "$PATCH" ] || { echo "--patch não existe: $PATCH" >&2; exit 2; }
[ -f "$ROTAS_JSON" ] || { echo "rotas.json não achado (ROTAS_JSON=$ROTAS_JSON)" >&2; exit 2; }
[ -f "$PW_CLI" ] || { echo "Playwright não achado (PW_CLI=$PW_CLI)" >&2; exit 2; }
ID=${ID:-replay-$(date +%Y%m%d-%H%M%S)-${SHA:0:7}}
[[ "$ID" =~ ^[A-Za-z0-9._-]+$ && "$ID" != . && "$ID" != .. ]] || { echo "id inválido" >&2; exit 2; }
W=${SAIDA:-$RESULTADOS/$ID/replay}
# Não misture passadas, testes ou triagem de outra execução com o mesmo id.
mkdir -p -- "$(dirname -- "$W")" && mkdir -- "$W" "$W/passadas" || exit 2
W=$(cd "$W" && pwd)
log() { echo "[replay $(date +%T)] $*"; }

# ---- contas fictícias (os testes leem CONTA_* do ambiente; o valor nunca está no teste)
if [ -f "$CONTAS_ENV" ]; then set -a; . "$CONTAS_ENV"; set +a; else log "aviso: sem $CONTAS_ENV (caminhos com login vão falhar)"; fi

# ---- o clube local tem de estar no head pedido e de pé
if [ -z "${REPLAY_SEM_CONFERIR_HEAD:-}" ]; then
  SHA_PRONTO=$(cut -d' ' -f1 "$PRONTO" 2>/dev/null) || SHA_PRONTO=
  [ "$SHA_PRONTO" = "$SHA" ] || { log "clube local não está pronto em ${SHA:0:12}"; exit 4; }
fi
FWD=""
saude() { python3 - "$CLUBE_URL" <<'PY'
import sys, urllib.request
op = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # clube local: nunca por proxy
try:
    with op.open(sys.argv[1].rstrip("/") + "/", timeout=8) as r:
        sys.exit(0 if r.status == 200 else 1)
except Exception:
    sys.exit(1)
PY
}
trap 'if [ -n "$FWD" ]; then kill "$FWD" 2>/dev/null || :; fi; rm -rf -- "$W/node_modules"' EXIT
if ! saude; then
  if [ "$CLUBE_URL" = "http://localhost:8080" ] && [ -f "$APP_BIN/fwd.mjs" ]; then
    # A rodada já pode ter aberto a porta mesmo quando o clube ainda não responde com 200.
    if ! ( : > /dev/tcp/127.0.0.1/8080 ) 2>/dev/null; then
      node "$APP_BIN/fwd.mjs" 8080 clube 8080 > "$W/fwd.log" 2>&1 & FWD=$!
    fi
    for _ in $(seq 1 20); do saude && break; sleep 1; done
  fi
  saude || { log "clube local não responde em $CLUBE_URL"; exit 4; }
fi

# ---- monta a seleção (uma versão por caminho) a partir dos compilados guardados
MARGS=(--para "$W" --sha-novo "$SHA" --de "$DE")
[ -n "$ALVO" ] && MARGS+=(--alvo "$ALVO")
[ -n "$NOMES" ] && MARGS+=(--nomes $NOMES)
[ "$ESTAB" -gt 0 ] && MARGS+=(--incluir-estagio)
python3 "$AQUI/compilados.py" montar "${MARGS[@]}"; rc=$?
[ $rc -eq 5 ] && { log "nada pra rodar"; exit 5; }
[ $rc -eq 0 ] || exit 2

# ---- calço do @playwright/test (anota a URL na falha) e config do replay
PW_DIR=$(cd "$(dirname "$PW_CLI")" && pwd)
export REPLAY_PW_REAL="$PW_DIR/index.js"
SHIM="$W/node_modules/@playwright/test"
mkdir -p "$SHIM" || exit 2
for nome in index.js index.mjs package.json; do
  cp "$AQUI/pw-shim.$nome" "$SHIM/$nome" || exit 2
done
cat > "$W/replay.config.cjs" <<'CFG'
// replay.sh: sem modelo, 1 tentativa por chamada (as repetições são do replay.sh, por teste que falhou)
module.exports = {
  testDir: "tests",
  workers: Number(process.env.REPLAY_WORKERS || 1),
  retries: 0,
  timeout: 120000,
  expect: { timeout: 10000 },
  outputDir: process.env.REPLAY_OUT,
  reporter: [["line"], ["json", { outputFile: process.env.REPLAY_JSON }]],
  use: { baseURL: process.env.BASE_URL, trace: "off", screenshot: "only-on-failure", video: "off" },
};
CFG
export BASE_URL="$CLUBE_URL" REPLAY_WORKERS

esperar_carga() {
  local t0=$SECONDS l
  while :; do
    l=$(cut -d' ' -f1 /proc/loadavg)
    [ -f /testers/PAUSA ] && { echo "$l pausa"; return 1; }
    awk -v l="$l" -v m="$LOAD_MAX" 'BEGIN{exit !(l<=m)}' && { echo "$l"; return 0; }
    [ $((SECONDS - t0)) -ge "$ESPERA_CARGA_S" ] && { echo "$l sob-carga"; return 0; }
    sleep 20
  done
}

TOTAL=$REP; [ "$ESTAB" -gt 0 ] && TOTAL=$ESTAB
ARQS=()   # vazio = todos
for k in $(seq 1 "$TOTAL"); do
  carga=$(esperar_carga) || { log "PAUSA pedida (Robôs): parei antes da tentativa $k"; exit 4; }
  echo "$carga" > "$W/passadas/carga-$k.txt"
  log "tentativa $k/$TOTAL (load $carga) ${ARQS[*]:-todos}"
  ( cd "$W" && REPLAY_JSON="$W/passadas/passada-$k.json" REPLAY_OUT="$W/passadas/res-$k" \
      timeout "$REPLAY_TIMEOUT_S" node "$PW_CLI" test -c replay.config.cjs "${ARQS[@]}" > "$W/passadas/saida-$k.txt" 2>&1 )
  log "tentativa $k rc=$?"
  [ -s "$W/passadas/passada-$k.json" ] || { log "sem relatório json na tentativa $k"; [ "$k" -eq 1 ] && exit 4; break; }
  [ "$ESTAB" -gt 0 ] && continue
  mapfile -t ARQS < <(python3 - "$W/passadas/passada-$k.json" "$AQUI" <<'PY'
import sys; sys.path.insert(0, sys.argv[2])
from classifica import ler_passada
for nome, r in sorted(ler_passada(__import__("pathlib").Path(sys.argv[1])).items()):
    if r["status"] not in ("passed", "skipped"):
        print(f"tests/{nome}.spec.ts")
PY
)
  [ ${#ARQS[@]} -eq 0 ] && break
done

# ---- classifica e registra
CARGS=(--pasta "$W" --sha-novo "$SHA" --rotas "$ROTAS_JSON" --indice "$COMPILADOS/indice.json")
[ -n "$ALVO" ] && CARGS+=(--alvo "$ALVO")
[ -n "$DIFF" ] && CARGS+=(--diff "$DIFF")
[ -n "$PATCH" ] && CARGS+=(--patch "$PATCH")
python3 "$AQUI/classifica.py" "${CARGS[@]}"; RC=$?
if [ "$ESTAB" -gt 0 ]; then
  python3 "$AQUI/compilados.py" estabilizar --classificacao "$W/classificacao.json"
else
  python3 "$AQUI/compilados.py" registrar --classificacao "$W/classificacao.json"
fi
python3 - "$W" "$ID" "$SHA" "$ALVO" "$DE" "$RC" <<'PY'
import json, sys, datetime
w, i, sha, alvo, de, rc = sys.argv[1:]
json.dump({"id": i, "sha_novo": sha, "alvo": alvo or None, "de": de, "codigo": int(rc),
           "terminou_em": datetime.datetime.now().astimezone().isoformat(timespec="seconds")},
          open(f"{w}/replay-meta.json", "w"), ensure_ascii=False, indent=1)
PY
log "fim ($W) código $RC"
exit $RC
