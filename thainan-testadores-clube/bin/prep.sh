#!/bin/bash
# prep (node:22-bookworm, UID 1000, rede com internet): ferramentas dos testadores + segredos locais + build do clube.
# Roda em laço (o compose chama de novo a cada 20 s). Nada aqui fala com a produção nem com o GitHub autenticado.
set -u
set -o pipefail
D=${D:-/data}; B=${B:-/app-bin}; TESTERS_RO=${TESTERS_RO:-/testers-ro}
. "$B/baixa.sh" || exit 1
umask 022
export HOME="$D/cache/home" TMPDIR="$D/cache/tmp" npm_config_cache="${npm_config_cache:-$D/cache/npm}"
mkdir -p "$HOME" "$TMPDIR" || exit 1
log() { echo "prep: $(date '+%F %T') $*"; }
arquivo_testers() {
  # A montagem é ro aqui, mas o testers pode criar links ou FIFOs do outro lado.
  node -e '
    const fs = require("node:fs"), [path, idade] = process.argv.slice(1);
    try {
      const fd = fs.openSync(path, fs.constants.O_RDONLY | fs.constants.O_NOFOLLOW | fs.constants.O_NONBLOCK);
      const st = fs.fstatSync(fd);
      if (st.isFile() && (!idade || Date.now() - st.mtimeMs < Number(idade) * 1000)) {
        const b = Buffer.alloc(512);
        const texto = b.toString("utf8", 0, fs.readSync(fd, b));
        process.stdout.write(idade && !texto.trim() ? "?" : texto);
      }
      fs.closeSync(fd);
    } catch (e) {
      if (!["ENOENT", "ELOOP"].includes(e.code)) process.exitCode = 1;
    }' "$TESTERS_RO/$1" "${2:-}"
}
st() {
  printf '%s %s\n' "$(date '+%F %T')" "$*" > "$D/www/prep.txt"
  {
    echo '<meta charset=utf-8><pre>'
    { cat "$D/www/prep.txt"; echo; arquivo_testers status.txt; } | awk '{gsub(/&/, "\\&amp;"); gsub(/</, "\\&lt;"); gsub(/>/, "\\&gt;"); print}'
  } > "$D/www/index.html"
  log "$*"
}
fail() { st "FALHOU: $*"; sleep 300; exit 1; }

abre_publicacao() {
  # Serializa a troca com a criação do RODANDO; quem publica fecha o fd 9.
  local rodando id
  exec 9<"$D/run/pub/rodada.lock" || fail "abrir lock da rodada"
  flock -x 9 || { exec 9<&-; fail "travar publicação"; }
  rodando=$(arquivo_testers RODANDO 10800) || { exec 9<&-; fail "ler RODANDO"; }
  if [ -n "$rodando" ]; then
    read -r id _ <<< "$rodando"
    [[ "$id" =~ ^[A-Za-z0-9._-]+$ ]] || id='(id inválido)'
    exec 9<&-
    st "esperando a rodada $id acabar"
    return 1
  fi
}

instala_npm() {
  local nome=$1 versao=$2 arq_log=$3 n
  shift 3
  for n in 1 2 3; do
    if PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 npm i --no-audit --no-fund --ignore-scripts "$nome@$versao" "$@" >>"$arq_log" 2>&1 &&
       node -e 'const [nome, versao] = process.argv.slice(1);
         process.exit(require(`./node_modules/${nome}/package.json`).version === versao ? 0 : 1)' "$nome" "$versao" >>"$arq_log" 2>&1; then
      return 0
    fi
    echo "npm $nome: instalação ou versão inválida ($n/3)" >>"$arq_log"
    [ "$n" -eq 3 ] || sleep "$n"
  done
  return 1
}

NODE_V=v24.24.0; PI_V=1.11.0; PW_V=1.63.0; WAT_SHA=af8259752a2d8677729275ee9f6a389a05f626a5
FERR="f1-node${NODE_V}-pi${PI_V}-pw${PW_V}-wat${WAT_SHA:0:7}-patch$(sha256sum "$B/wat-patch.mjs" "$B/personas.json" | sha256sum | cut -c1-8)"

# 1) ferramentas em /data/opt/<versão> e o link /data/opt/atual (os testadores montam /data/opt; trocar o link vale na hora)
T=$D/opt/$FERR
if [ ! -f "$T/.ok" ]; then
  st "instalando ferramentas $FERR"
  rm -rf "$T"; mkdir -p "$T" || fail "mkdir $T"
  cd "$T" || fail "entrar em $T"
  curl --fail -sSL --connect-timeout 15 --max-time 60 --retry 2 -o SHASUMS256.txt "https://nodejs.org/dist/$NODE_V/SHASUMS256.txt" || fail "baixar SHASUMS"
  want=$(awk -v nome="node-$NODE_V-linux-x64.tar.xz" '$2 == nome {print $1}' SHASUMS256.txt)
  [[ "$want" =~ ^[a-f0-9]{64}$ ]] || fail "sha256 do node ausente ou inválido"
  baixa "https://nodejs.org/dist/$NODE_V/node-$NODE_V-linux-x64.tar.xz" "$T/node.tar.xz" "$want" || fail "baixar node"
  tar xJf node.tar.xz -C "$T" && mv "$T/node-$NODE_V-linux-x64" "$T/node" || fail "extrair node"
  rm -f node.tar.xz SHASUMS256.txt
  export PATH="$T/node/bin:$PATH"
  mkdir -p "$T/pi" && cd "$T/pi" && echo '{"private":true}' > package.json \
    && instala_npm @earendil-works/pi-coding-agent "$PI_V" "$D/cache/npm-pi.log" || fail "npm pi (cache/npm-pi.log)"
  mkdir -p "$T/wat-pw" && cd "$T/wat-pw" && echo '{"private":true}' > package.json \
    && instala_npm playwright "$PW_V" "$D/cache/npm-pw.log" "@playwright/test@$PW_V" || fail "npm playwright (cache/npm-pw.log)"
  baixa "https://codeload.github.com/pierridotite/web-agent-testers/tar.gz/$WAT_SHA" "$T/wat.tgz" \
    1006381b207beefc67ae1595cc3c207691d3db90e704b78054cff55ef2d72f7e 11728641 || fail "baixar wat"
  tar xzf "$T/wat.tgz" -C "$T" && mv "$T/web-agent-testers-$WAT_SHA" "$T/wat" || fail "extrair wat"
  rm -f "$T/wat.tgz"
  node "$B/wat-patch.mjs" "$T/wat" "$B/personas.json" || fail "patch do wat"
  # o brief do testador (web-tester.md) sem o cabeçalho do Claude Code
  awk 'BEGIN{n=0} /^---$/ && n<2 {n++; next} n>=2' "$T/wat/plugins/web-agent-testers/agents/web-tester.md" > "$T/web-tester.md"
  "$T/pi/node_modules/.bin/pi" --version >/dev/null 2>&1 || fail "pi não roda"
  touch "$T/.ok" || fail "marcar ferramentas prontas"
fi
if [ "$(readlink "$D/opt/atual" 2>/dev/null)" != "$FERR" ] && abre_publicacao; then
  ln -sfn "$FERR" "$D/opt/atual.new" && mv -T "$D/opt/atual.new" "$D/opt/atual" || { exec 9<&-; fail "publicar ferramentas"; }
  exec 9<&-
  for v in "$D"/opt/f1-*; do [ "$(basename "$v")" = "$FERR" ] || rm -rf "$v"; done
  st "ferramentas ok: $FERR"
fi
export PATH="$T/node/bin:$PATH"

# 2) segredos do clube LOCAL (uma vez; senhas e JWT só deste banco descartável)
if [ ! -s "$D/run/env/clube.env" ]; then
  node "$B/segredos.mjs" "$D/run/env" "$D/run/pub" || fail "segredos"
  st "segredos locais gerados"
fi

# 3) build do head pedido: o src-<sha>.tgz mais novo em incoming (git archive de clube-app/)
SRC=$(ls -t "$D"/incoming/src-*.tgz 2>/dev/null | head -1)
[ -n "$SRC" ] || { [ -f "$D/run/atual" ] || st "esperando data/incoming/src-<sha>.tgz"; exit 0; }
SHA=$(basename "$SRC" .tgz); SHA=${SHA#src-}
echo "$SHA" | grep -Eq '^[0-9a-f]{7,40}$' || { mv "$SRC" "$SRC.invalido"; fail "nome inválido: $SRC"; }
OUT=$D/run/build/$SHA
if [ ! -f "$OUT/ok" ]; then
  st "build $SHA"; T0=$(date +%s)
  W=$D/cache/src/$SHA; rm -rf "$W" "$OUT"; mkdir -p "$W" "$OUT" || fail "mkdir"
  tar xzf "$SRC" -C "$W" || fail "tar"
  A=$W/clube-app; [ -f "$A/package.json" ] || fail "sem clube-app/package.json no tgz"
  set -a; . "$D/run/env/clube.env"; set +a
  cd "$A" && npm ci --no-audit --no-fund >"$D/www/build-front.log" 2>&1 || fail "npm ci front (www/build-front.log)"
  VITE_DB_PROVIDER=supabase-selfhosted VITE_SUPABASE_URL=$ORIGEM VITE_SUPABASE_PUBLISHABLE_KEY=$ANON_KEY \
  VITE_APP_URL=$ORIGEM VITE_API_URL=$ORIGEM VITE_STRIPE_ENABLED=true VITE_STRIPE_PUBLISHABLE_KEY=pk_test_testadores_ficticio \
  VITE_ENABLE_SIGNUP=true VITE_ENABLE_LEADERBOARD=false VITE_DEMO_MODE=false VITE_LOGIN_GOOGLE= VITE_LOGIN_TIKTOK= \
    npx vite build --outDir "$OUT/front" >>"$D/www/build-front.log" 2>&1 || fail "vite build (www/build-front.log)"
  cd "$A/server" && npm ci --no-audit --no-fund >"$D/www/build-back.log" 2>&1 && npm run build >>"$D/www/build-back.log" 2>&1 || fail "build do servidor (www/build-back.log)"
  mkdir -p "$OUT/backend" && cp -a dist node_modules package.json "$OUT/backend/" && [ -d scripts ] && cp -a scripts "$OUT/backend/"
  mkdir -p "$OUT/sql" && cp "$A/schema.sql" "$OUT/sql/" && cp -a "$A/supabase/migrations" "$OUT/sql/" \
    && cp "$A/dokploy-template/volumes/db/00-supabase-roles.sql" "$OUT/sql/" || fail "copiar sql"
  rm -rf "$W"; chmod -R a+rX "$OUT" || fail "permissões do build"
  echo "$(date '+%F %T') $(( $(date +%s) - T0 )) s" > "$OUT/ok"
  st "build $SHA ok em $(( $(date +%s) - T0 )) s"
fi
if [ "$(cat "$D/run/atual" 2>/dev/null)" != "$SHA" ]; then
  abre_publicacao || exit 0
  geracao=$(( $(cat "$D/run/geracao" 2>/dev/null || echo 0) + 1 ))
  rm -f "$D/run/pub/pronto" && printf '%s\n' "$SHA" > "$D/run/pub/head" &&
    printf '%s\n' "$SHA" > "$D/run/atual" && printf '%s\n' "$geracao" > "$D/run/geracao" ||
    { exec 9<&-; fail "publicar geração"; }
  exec 9<&-
  st "clube local agora em $SHA (geração $geracao)"
fi
mkdir -p "$D/incoming/feitos" && mv -f "$SRC" "$D/incoming/feitos/" || fail "arquivar $SRC"
