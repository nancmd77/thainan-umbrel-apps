#!/bin/bash
# build-head.sh <sha> [src.tgz]   (roda DENTRO do prep: node:22-bookworm, uid 1000, com internet só pro npm)
# Monta o clube de um head em data/run/build/<sha>/{front,backend,sql} + BUILD.json + ok. Não publica: quem troca
# data/run/atual e data/run/geracao é o prep.sh (lock da rodada). Saída 0 = build pronto (ou já estava).
# Entrada: data/incoming/src-<sha>.tgz (busca-head.sh no sandbox). Logs: data/www/build-{front,back}-<sha7>.log.
# Flags do front iguais às de produção (monta-env-prod-aberto.py), menos: origem local, Google/TikTok desligados,
# Stripe só com chave pública fictícia (o backend não tem chave secreta: nenhuma cobrança é possível).
#   CLUBE_STRIPE=ficticio (padrão; telas de assinatura iguais às de produção) | off (VITE_STRIPE_ENABLED=false)
set -uo pipefail
D=${D:-/data}
SHA=${1:?uso: build-head.sh <sha> [src.tgz]}
SRC=${2:-$D/incoming/src-$SHA.tgz}
CLUBE_STRIPE=${CLUBE_STRIPE:-ficticio}
echo "$SHA" | grep -Eq '^[0-9a-f]{7,40}$' || { echo "build-head: sha inválido: $SHA"; exit 2; }
OUT=$D/run/build/$SHA
[ -f "$OUT/ok" ] && { echo "build-head: $SHA já montado"; exit 0; }
[ -s "$SRC" ] || { echo "build-head: sem $SRC"; exit 2; }
[ -s "$D/run/env/clube.env" ] || { echo "build-head: sem run/env/clube.env (segredos.mjs não rodou)"; exit 2; }
L1=$D/www/build-front-${SHA:0:7}.log; L2=$D/www/build-back-${SHA:0:7}.log
falha() { echo "build-head: FALHOU: $*"; rm -rf "$OUT" "$W"; exit 1; }
T0=$(date +%s)
W=$D/cache/src/$SHA; rm -rf "$W" "$OUT"; mkdir -p "$W" "$OUT" || falha "mkdir"
tar xzf "$SRC" -C "$W" || falha "tar"
A=$W/clube-app
[ -f "$A/package.json" ] && [ -f "$A/server/package.json" ] && [ -f "$A/schema.sql" ] || falha "tgz sem clube-app completo"
# confere o head declarado no tgz (busca-head grava .head-sha)
if [ -f "$A/.head-sha" ] && [ "$(cut -c1-${#SHA} "$A/.head-sha")" != "$SHA" ]; then falha "tgz é de $(cat "$A/.head-sha"), não de $SHA"; fi
set -a; . "$D/run/env/clube.env"; set +a
case "$CLUBE_STRIPE" in
  ficticio) STRIPE_ON=true; STRIPE_PK=pk_test_testadores_ficticio ;;
  off) STRIPE_ON=false; STRIPE_PK= ;;
  *) falha "CLUBE_STRIPE=$CLUBE_STRIPE (use ficticio|off)" ;;
esac

# --- front (vite build direto, como o deploy de produção; npm run build rodaria lint+testes)
cd "$A" || falha "cd front"
npm ci --no-audit --no-fund > "$L1" 2>&1 || falha "npm ci do front ($L1)"
env VITE_APP_NAME="nosso clube" VITE_DB_PROVIDER=supabase-selfhosted \
  VITE_APP_URL="$ORIGEM" VITE_API_URL="$ORIGEM" VITE_SUPABASE_URL="$ORIGEM" VITE_SUPABASE_PUBLISHABLE_KEY="$ANON_KEY" \
  VITE_STRIPE_ENABLED=$STRIPE_ON VITE_STRIPE_PUBLISHABLE_KEY=$STRIPE_PK \
  VITE_ENABLE_SIGNUP=true VITE_DEMO_MODE=false VITE_ENABLE_SHOWCASE=false VITE_ENABLE_LIVE_ROOM=false \
  VITE_ENABLE_ACTIVATIONS=false VITE_ENABLE_CALENDAR=false VITE_ENABLE_LEADERBOARD=false VITE_ENABLE_ROADMAP=false \
  VITE_ENABLE_GUIDE=false VITE_MUX_DATA_ENV_KEY= VITE_LOGIN_GOOGLE=0 VITE_LOGIN_TIKTOK=0 VITE_TIPOS_ESPACOS_LEGADO=false \
  npx vite build --outDir "$OUT/front" >> "$L1" 2>&1 || falha "vite build ($L1)"
[ -f "$OUT/front/index.html" ] || falha "front sem index.html"
# nada secreto no bundle (a anon é pública; a service_role e o JWT_SECRET não podem aparecer)
if grep -rlF -e "$SERVICE_ROLE_KEY" -e "$JWT_SECRET" -e "$POSTGRES_PASSWORD" "$OUT/front" >/dev/null 2>&1; then falha "segredo no bundle do front"; fi
grep -rlE 'sk_(live|test)_[A-Za-z0-9]{8}|whsec_' "$OUT/front/assets" >/dev/null 2>&1 && falha "chave Stripe secreta no bundle"
RANKING=$( (grep -ohE 'leaderboard:[A-Za-z_$]+\("(true|false)"' "$OUT"/front/assets/index-*.js 2>/dev/null || true) | head -1 | grep -oE 'true|false')
[ "$RANKING" = true ] && falha "ranking ligado no bundle (produção é false)"

# --- backend (tsc + só dependências de produção)
cd "$A/server" || falha "cd server"
{ npm ci --no-audit --no-fund && npm run build && npm prune --omit=dev --no-audit --no-fund; } > "$L2" 2>&1 || falha "build do servidor ($L2)"
[ -f dist/index.js ] || falha "servidor sem dist/index.js"
mkdir -p "$OUT/backend" && cp -a dist node_modules package.json "$OUT/backend/" || falha "copiar backend"
[ -d scripts ] && { cp -a scripts "$OUT/backend/" || falha "copiar scripts"; }

# --- sql do head (o migra.sh aplica: roles no initdb, schema + migrações depois do GoTrue)
mkdir -p "$OUT/sql" && cp "$A/schema.sql" "$OUT/sql/" && cp -a "$A/supabase/migrations" "$OUT/sql/" \
  && cp "$A/dokploy-template/volumes/db/00-supabase-roles.sql" "$OUT/sql/" || falha "copiar sql"
[ -d "$A/supabase/rollback" ] && cp -a "$A/supabase/rollback" "$OUT/sql/"

rm -rf "$W"; chmod -R a+rX "$OUT"
DUR=$(( $(date +%s) - T0 ))
cat > "$OUT/BUILD.json" <<JSON
{"sha":"$SHA","montado_em":"$(date -Iseconds)","segundos":$DUR,"stripe":"$CLUBE_STRIPE","ranking":"${RANKING:-?}",
 "origem":"$ORIGEM","login_google":false,"login_tiktok":false,"migracoes":$(ls "$OUT/sql/migrations" | grep -c '\.sql$')}
JSON
echo "$(date '+%F %T') ${DUR} s" > "$OUT/ok"
# guarda só os 3 builds mais novos (o atual nunca sai)
ATUAL=$(cat "$D/run/atual" 2>/dev/null || true)
ls -1t "$D/run/build" | tail -n +4 | while read -r v; do [ "$v" = "$ATUAL" ] || [ "$v" = "$SHA" ] || rm -rf "$D/run/build/$v"; done
echo "build-head: $SHA ok em ${DUR} s (ranking ${RANKING:-?}, stripe $CLUBE_STRIPE)"
