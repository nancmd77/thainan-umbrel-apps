#!/bin/bash
# prep (node:22-bookworm, root, rede com internet): ferramentas dos testadores + segredos locais + build do clube.
# Roda em laço (o compose chama de novo a cada 20 s). Nada aqui fala com a produção nem com o GitHub autenticado.
set -u
D=/data; B=/app-bin
log() { echo "prep: $(date '+%F %T') $*"; }
st() { printf "%s %s\n" "$(date "+%F %T")" "$*" > $D/www/prep.txt; { echo "<meta charset=utf-8><pre>"; cat $D/www/prep.txt; echo; cat $D/testers/status.txt 2>/dev/null; } > $D/www/index.html; log "$*"; }
fail() { st "FALHOU: $*"; sleep 300; exit 1; }

NODE_V=v24.24.0; PI_V=1.11.0; PW_V=1.63.0; WAT_SHA=af8259752a2d8677729275ee9f6a389a05f626a5
FERR="f1-node${NODE_V}-pi${PI_V}-pw${PW_V}-wat${WAT_SHA:0:7}-patch$(sha256sum $B/wat-patch.mjs $B/personas.json | sha256sum | cut -c1-8)"

# 1) ferramentas em /data/opt/<versão> e o link /data/opt/atual (os testadores montam /data/opt; trocar o link vale na hora)
if [ "$(readlink $D/opt/atual 2>/dev/null)" != "$FERR" ] || [ ! -f "$D/opt/$FERR/.ok" ]; then
  st "instalando ferramentas $FERR"
  T=$D/opt/$FERR; rm -rf "$T"; mkdir -p "$T" || fail "mkdir $T"
  cd /tmp || exit 1
  curl -fsSL -o node.tar.xz "https://nodejs.org/dist/$NODE_V/node-$NODE_V-linux-x64.tar.xz" || fail "baixar node"
  curl -fsSL -o SHASUMS256.txt "https://nodejs.org/dist/$NODE_V/SHASUMS256.txt" || fail "baixar SHASUMS"
  want=$(grep " node-$NODE_V-linux-x64.tar.xz\$" SHASUMS256.txt | cut -d' ' -f1)
  [ -n "$want" ] && echo "$want  node.tar.xz" | sha256sum -c --quiet || fail "sha256 do node não confere"
  tar xJf node.tar.xz -C "$T" && mv "$T/node-$NODE_V-linux-x64" "$T/node" || fail "extrair node"
  rm -f node.tar.xz SHASUMS256.txt
  export PATH="$T/node/bin:$PATH"
  mkdir -p "$T/pi" && cd "$T/pi" && echo '{"private":true}' > package.json \
    && npm i --no-audit --no-fund --ignore-scripts "@earendil-works/pi-coding-agent@$PI_V" >/tmp/npm-pi.log 2>&1 || fail "npm pi (ver /tmp/npm-pi.log)"
  mkdir -p "$T/wat-pw" && cd "$T/wat-pw" && echo '{"private":true}' > package.json \
    && PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 npm i --no-audit --no-fund "playwright@$PW_V" "@playwright/test@$PW_V" >/tmp/npm-pw.log 2>&1 || fail "npm playwright"
  curl -fsSL "https://codeload.github.com/pierridotite/web-agent-testers/tar.gz/$WAT_SHA" | tar xz -C "$T" \
    && mv "$T/web-agent-testers-$WAT_SHA" "$T/wat" || fail "baixar wat"
  node "$B/wat-patch.mjs" "$T/wat" "$B/personas.json" || fail "patch do wat"
  # o brief do testador (web-tester.md) sem o cabeçalho do Claude Code
  awk 'BEGIN{n=0} /^---$/ && n<2 {n++; next} n>=2' "$T/wat/plugins/web-agent-testers/agents/web-tester.md" > "$T/web-tester.md"
  "$T/pi/node_modules/.bin/pi" --version >/dev/null 2>&1 || fail "pi não roda"
  chown -R 1000:1000 "$T"; touch "$T/.ok"
  ln -sfn "$FERR" "$D/opt/atual.new" && mv -T "$D/opt/atual.new" "$D/opt/atual"
  for v in "$D"/opt/f1-*; do [ "$(basename "$v")" = "$FERR" ] || rm -rf "$v"; done
  st "ferramentas ok: $FERR"
fi
export PATH="$D/opt/atual/node/bin:$PATH"

# 2) segredos do clube LOCAL (uma vez; senhas e JWT só deste banco descartável)
if [ ! -s $D/run/env/clube.env ]; then
  node "$B/segredos.mjs" $D/run/env $D/run/pub || fail "segredos"
  chown -R 1000:1000 $D/run/env $D/run/pub; chmod 644 $D/run/env/* ; chmod 644 $D/run/pub/contas.env
  st "segredos locais gerados"
fi

# 3) build do head pedido: o src-<sha>.tgz mais novo em incoming (git archive de clube-app/)
SRC=$(ls -t $D/incoming/src-*.tgz 2>/dev/null | head -1)
[ -n "$SRC" ] || { [ -f $D/run/atual ] || st "esperando data/incoming/src-<sha>.tgz"; exit 0; }
SHA=$(basename "$SRC" .tgz); SHA=${SHA#src-}
echo "$SHA" | grep -Eq '^[0-9a-f]{7,40}$' || { mv "$SRC" "$SRC.invalido"; fail "nome inválido: $SRC"; }
OUT=$D/run/build/$SHA
if [ ! -f "$OUT/ok" ]; then
  st "build $SHA"; T0=$(date +%s)
  W=$D/cache/src/$SHA; rm -rf "$W" "$OUT"; mkdir -p "$W" "$OUT" || fail "mkdir"
  tar xzf "$SRC" -C "$W" || fail "tar"
  A=$W/clube-app; [ -f "$A/package.json" ] || fail "sem clube-app/package.json no tgz"
  set -a; . $D/run/env/clube.env; set +a
  cd "$A" && npm ci --no-audit --no-fund >/data/www/build-front.log 2>&1 || fail "npm ci front (www/build-front.log)"
  VITE_DB_PROVIDER=supabase-selfhosted VITE_SUPABASE_URL=$ORIGEM VITE_SUPABASE_PUBLISHABLE_KEY=$ANON_KEY \
  VITE_APP_URL=$ORIGEM VITE_API_URL=$ORIGEM VITE_STRIPE_ENABLED=true VITE_STRIPE_PUBLISHABLE_KEY=pk_test_testadores_ficticio \
  VITE_ENABLE_SIGNUP=true VITE_ENABLE_LEADERBOARD=false VITE_DEMO_MODE=false VITE_LOGIN_GOOGLE= VITE_LOGIN_TIKTOK= \
    npx vite build --outDir "$OUT/front" >>/data/www/build-front.log 2>&1 || fail "vite build (www/build-front.log)"
  cd "$A/server" && npm ci --no-audit --no-fund >/data/www/build-back.log 2>&1 && npm run build >>/data/www/build-back.log 2>&1 || fail "build do servidor (www/build-back.log)"
  mkdir -p "$OUT/backend" && cp -a dist node_modules package.json "$OUT/backend/" && [ -d scripts ] && cp -a scripts "$OUT/backend/"
  mkdir -p "$OUT/sql" && cp "$A/schema.sql" "$OUT/sql/" && cp -a "$A/supabase/migrations" "$OUT/sql/" \
    && cp "$A/dokploy-template/volumes/db/00-supabase-roles.sql" "$OUT/sql/" || fail "copiar sql"
  rm -rf "$W"; chown -R 1000:1000 "$OUT"; chmod -R a+rX "$OUT"
  echo "$(date '+%F %T') $(( $(date +%s) - T0 )) s" > "$OUT/ok"
  st "build $SHA ok em $(( $(date +%s) - T0 )) s"
fi
mkdir -p $D/incoming/feitos && mv -f "$SRC" $D/incoming/feitos/
if [ "$(cat $D/run/atual 2>/dev/null)" != "$SHA" ]; then
  echo "$SHA" > $D/run/atual
  echo $(( $(cat $D/run/geracao 2>/dev/null || echo 0) + 1 )) > $D/run/geracao
  chown 1000:1000 $D/run/atual $D/run/geracao
  st "clube local agora em $SHA (geração $(cat $D/run/geracao))"
fi
