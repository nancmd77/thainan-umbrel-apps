#!/bin/sh
# Testes do iniciar.sh do thainan-open-code-review (POSIX sh; roda no CI e local).
# Usa um binário falso no lugar do ocr e um remoto git local (file://).
set -eu
umask 077
AQUI=$(cd "$(dirname "$0")/.." && pwd)
SCRIPT=$AQUI/iniciar.sh
TMP=$(mktemp -d "$AQUI/testes/tmp.XXXXXX")
trap 'rm -rf "$TMP"' EXIT
FALHAS=0
ok() { printf 'PASS %s\n' "$1"; }
falha() { printf 'FAIL %s\n' "$1"; FALHAS=$((FALHAS + 1)); }
confere() { if eval "$2"; then ok "$1"; else falha "$1"; fi; }

CHAVE_FALSA=chave-falsa-NAO-VAZAR-123
TOKEN_FALSO=ghp_tokenfalsoNAOVAZAR456

# Binário falso do ocr.
STUB=$TMP/stub-ocr
cat > "$STUB" <<'EOF'
#!/bin/sh
if [ "${1-}" = --version ]; then echo 'open-code-review vTEST'; exit 0; fi
if [ "${1-}" = review ]; then
  out=
  prev=
  for a in "$@"; do
    if [ "$prev" = --output ]; then out=$a; fi
    if [ "$prev" = --background ] && [ "$a" != 'texto com espaços' ]; then exit 2; fi
    if [ "$prev" = --background-file ]; then cp "$a" "$STUB_BG_OUT"; fi
    prev=$a
  done
  [ -f "${out%.json}.rodando" ] && [ "$OTEL_SDK_DISABLED" = true ] || exit 3
  env | grep -E '^(OCR_ENABLE|OTEL_EXPORTER|CLIPROXY_KEY|OCR_CONTENT_LOGGING)' >> "$STUB_ENV_OUT" || :
  printf '{"ok":true,"args":"%s"}\n' "$*" > "$out"
  echo "stub args: $*"
  exit 0
fi
exit 0
EOF
chmod 755 "$STUB"
SOMA=$(sha256sum < "$STUB"); SOMA=${SOMA%% *}

# Remoto git local: dono/repo com 2 commits.
REM=$TMP/remotos/dono/repo.git
export HOME="$TMP" GIT_CONFIG_NOSYSTEM=1 XDG_CONFIG_HOME="$TMP/config"
unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_CONFIG_GLOBAL
git init -q -b main "$REM"
git -C "$REM" -c user.name=t -c user.email=t@t commit -q --allow-empty -m um
echo a > "$REM/a.txt"; git -C "$REM" add a.txt
git -C "$REM" -c user.name=t -c user.email=t@t commit -q -m dois
git -C "$REM" update-ref refs/pull/7/head HEAD
C1=$(git -C "$REM" rev-parse HEAD~1)
C2=$(git -C "$REM" rev-parse HEAD)
# Ramo bg: arquivo de requisitos regular e dois links (relativo para fora do clone e absoluto).
git -C "$REM" checkout -q -b bg
mkdir -p "$REM/docs"; printf 'requisito sintetico\n' > "$REM/docs/req.md"
ln -s ../../../secrets/cliproxy.key "$REM/docs/link.md"
ln -s /etc/hostname "$REM/docs/abs.md"
git -C "$REM" add docs
git -C "$REM" -c user.name=t -c user.email=t@t commit -q -m bg
C3=$(git -C "$REM" rev-parse HEAD)
git -C "$REM" checkout -q main

D=$TMP/data
roda() {
  # roda o script uma vez com o ambiente de teste; saída em $TMP/saida.txt
  env -i PATH="$PATH" HOME="$TMP" DATA_DIR="$D" OCR_HOME="$D/ocr-home" OCR_VERSION=9.9.9 \
    OCR_SHA256_AMD64="${SHA_AMD:-$SOMA}" OCR_SHA256_ARM64="${SHA_ARM:-$SOMA}" \
    OCR_SKIP_DOWNLOAD=1 OCR_BIN_SRC="$STUB" OCR_RUN_ONCE=1 \
    CLIPROXY_URL=http://thainan-cliproxyapi_web_1:8317/v1 \
    CLIPROXY_KEY="$CHAVE_FALSA" OCR_REPOS=dono/repo OCR_GIT_BASE="file://$TMP/remotos" \
    OCR_ENABLE_TELEMETRY=1 OTEL_EXPORTER_OTLP_ENDPOINT=http://x:4317 \
    STUB_ENV_OUT="$TMP/stub-env.txt" STUB_BG_OUT="$TMP/stub-bg.txt" \
    sh "$SCRIPT" >> "$TMP/saida.txt" 2>&1
}
pedido() { printf '%s' "$2" > "$D/pedidos/$1.pedido"; }

# 3. sha256 errado: sai != 0 e não cria o symlink.
RC=0
SHA_AMD=0000 SHA_ARM=0000 roda || RC=$?
confere "sha errado sai com erro" '[ "$RC" -ne 0 ]'
confere "sha errado sem symlink" '[ ! -L "$D/bin/ocr" ]'

# Partida normal.
RC=0
roda || RC=$?
confere "partida rc=0" '[ "$RC" -eq 0 ]'

# 1. config.json
CFG=$D/ocr-home/config.json
if command -v python3 >/dev/null 2>&1; then
  confere "config.json é JSON válido" 'python3 -m json.tool "$CFG" > /dev/null'
  confere "config: telemetria false" 'python3 -c "import json,sys;c=json.load(open(sys.argv[1]));assert c[\"telemetry\"]=={\"enabled\":False};p=c[\"custom_providers\"][\"cliproxy\"];assert c[\"provider\"]==\"cliproxy\" and p[\"model\"]==\"gpt-6.2-sol\" and p[\"protocol\"]==\"openai-responses\" and p[\"api_key_cmd\"]==\"cat \"+sys.argv[2];n=c[\"custom_providers\"][\"cliproxy-neon\"];assert n[\"model\"]==\"agy/gemini-4-neon-medium\" and n[\"protocol\"]==\"openai\" and n[\"api_key_cmd\"]==p[\"api_key_cmd\"];m=c[\"custom_providers\"][\"cliproxy-team\"];assert m[\"model\"]==\"pi-team\" and m[\"protocol\"]==\"openai-responses\" and c[\"effort\"]==\"medium\"" "$CFG" "$D/secrets/cliproxy.key"'
else
  echo "AVISO python3 ausente: validação do JSON pulada"
  confere "config: telemetria false (grep)" 'grep -q "\"enabled\": false" "$CFG"'
fi
confere "config.json modo 600" '[ "$(stat -c %a "$CFG")" = 600 ]'

# 2. chave
confere "chave com conteúdo exato" 'printf %s "$CHAVE_FALSA" | cmp -s - "$D/secrets/cliproxy.key"'
confere "chave modo 600" '[ "$(stat -c %a "$D/secrets/cliproxy.key")" = 600 ]'
confere "segredos modo 700" '[ "$(stat -c %a "$D/secrets")" = 700 ]'
confere "symlink do binário" '[ -L "$D/bin/ocr" ] && [ "$(readlink "$D/bin/ocr")" = ocr-9.9.9 ]'

# 4. pedido com commit
pedido p1 "repo=dono/repo
commit=$C2
"
roda
confere "commit: json" '[ -s "$D/resultados/p1.json" ]'
confere "commit: log" '[ -f "$D/resultados/p1.log" ]'
confere "commit: rc=0" '[ "$(cat "$D/resultados/p1.rc" 2>/dev/null)" = 0 ]'
confere "commit: pedido em feitos" '[ -f "$D/pedidos/feitos/p1.pedido" ] && [ ! -e "$D/pedidos/p1.pedido" ]'
confere "commit: sem .rodando" '[ ! -e "$D/resultados/p1.rodando" ]'
confere "commit: args --commit" 'grep -q -- "--commit $C2" "$D/resultados/p1.json"'

# 5. from/to
pedido p2 "repo=dono/repo
from=$C1
to=origin/main
effort=low
background=texto com espaços
"
roda
confere "from/to: args" 'grep -q -- "--from $C1 --to origin/main" "$D/resultados/p2.json"'
confere "from/to: effort" 'grep -q -- "--effort low" "$D/resultados/p2.json"'
confere "from/to: background num argumento" 'grep -q -- "--background texto com espaços" "$D/resultados/p2.json"'

# 10. telemetria e chave fora do ambiente do ocr
confere "env do ocr sem telemetria nem chave" '[ -f "$TMP/stub-env.txt" ] && [ ! -s "$TMP/stub-env.txt" ]'

# 6. repo fora da lista
pedido p3 "repo=outro/repo
commit=$C2
"
roda
confere "repo fora: .erro" '[ -s "$D/resultados/p3.erro" ]'
confere "repo fora: recusados" '[ -f "$D/pedidos/recusados/p3.pedido" ]'

# 7. refs perigosas
pedido p4 "repo=dono/repo
from=--no-filter
"
pedido p5 "repo=dono/repo
from=$C1..$C2
"
roda
confere "ref com - recusada" '[ -f "$D/pedidos/recusados/p4.pedido" ] && [ ! -e "$D/resultados/p4.json" ]'
confere "ref com .. recusada" '[ -f "$D/pedidos/recusados/p5.pedido" ] && [ ! -e "$D/resultados/p5.json" ]'

# 8. chave desconhecida e nome inválido
pedido p6 "repo=dono/repo
commit=$C2
rm=-rf
"
printf 'repo=dono/repo\ncommit=%s\n' "$C2" > "$D/pedidos/a b.pedido"
roda
confere "chave desconhecida recusada" '[ -f "$D/pedidos/recusados/p6.pedido" ]'
confere "nome inválido recusado" '[ -f "$D/pedidos/recusados/a b.pedido" ]'
confere "commit + from recusado" 'printf "repo=dono/repo\ncommit=%s\nfrom=%s\n" "$C2" "$C1" > "$D/pedidos/p7.pedido"; roda; [ -f "$D/pedidos/recusados/p7.pedido" ]'

pedido falha 'repo=dono/repo
from=main
pr=999'
pedido sem-base 'repo=dono/repo
pr=7'
pedido pr 'repo=dono/repo
from=origin/main
pr=7'
roda
confere 'falha de fetch isolada' '[ "$(cat "$D/resultados/falha.rc")" -ne 0 ] && [ ! -e "$D/resultados/falha.rodando" ]'
confere 'PR exige base' '[ -s "$D/resultados/sem-base.erro" ]'
confere 'PR usa a ref buscada' 'grep -Fq -- "--from origin/main --to origin/pr/7" "$D/resultados/pr.json"'

# 9. token do GitHub não vaza
printf '%s\n' "$TOKEN_FALSO" > "$D/secrets/github.token"; chmod 600 "$D/secrets/github.token"
pedido p8 "repo=dono/repo
commit=$C1
"
roda
confere "token: pedido rodou" '[ "$(cat "$D/resultados/p8.rc" 2>/dev/null)" = 0 ]'
confere "token: helper nega outro host" '[ -z "$(printf "protocol=https\nhost=evil.example\n\n" | DATA_DIR="$D" "$D/bin/git-cred" get)" ]'
confere "token: helper nega http" '[ -z "$(printf "protocol=http\nhost=github.com\n\n" | DATA_DIR="$D" "$D/bin/git-cred" get)" ]'
confere "token: helper devolve o token" '[ "$(printf "protocol=https\nhost=github.com\n" | DATA_DIR="$D" "$D/bin/git-cred" get | sed -n "s/^password=//p")" = "$TOKEN_FALSO" ]'
confere "token fora do .git/config e logs" '! grep -rqs -- "$TOKEN_FALSO" "$D/repos/dono__repo/.git/config" "$D/resultados" "$TMP/saida.txt" "$D/home/.gitconfig"'

# 2b. chave não vaza em lugar nenhum fora do arquivo da chave
confere "chave fora de logs e saída" '! grep -rqs -- "$CHAVE_FALSA" "$D/resultados" "$D/ocr-home" "$D/home" "$TMP/saida.txt"'


# 11. flags novas: background_file, analysis, provider; clone fica no alvo revisado (rule.json da versão revisada)
pedido p9 "repo=dono/repo
from=$C1
to=$C3
effort=high
background_file=docs/req.md
analysis=1
provider=cliproxy-neon
"
roda
confere "flags: --background-file (blob extraído, fora do clone)" 'grep -q -- "--background-file $D/tmp/p9.background.md" "$D/resultados/p9.json"'
confere "background: conteúdo do blob" '[ "$(cat "$TMP/stub-bg.txt")" = "requisito sintetico" ]'
confere "background: temporário apagado" '[ ! -e "$D/tmp/p9.background.md" ]'
confere "links do repo viram arquivo comum" '[ -f "$D/repos/dono__repo/docs/link.md" ] && [ ! -L "$D/repos/dono__repo/docs/link.md" ] && [ ! -L "$D/repos/dono__repo/docs/abs.md" ]'
for caso in link:docs/link.md abs:docs/abs.md fora:docs/nao-existe.md pasta:docs; do
  n=${caso%%:*}; f=${caso#*:}
  rm -f "$TMP/stub-bg.txt"
  printf 'repo=dono/repo\nfrom=%s\nto=%s\nbackground_file=%s\n' "$C1" "$C3" "$f" > "$D/pedidos/bg-$n.pedido"
  roda
  confere "background_file $n recusado antes do modelo" '[ "$(cat "$D/resultados/bg-$n.rc" 2>/dev/null)" = 65 ] && [ ! -e "$D/resultados/bg-$n.json" ] && [ ! -e "$TMP/stub-bg.txt" ] && grep -q "background_file recusado" "$D/resultados/bg-$n.log"'
done
confere "flags: --analysis" 'grep -q -- "--analysis" "$D/resultados/p9.json"'
confere "flags: --provider neon" 'grep -q -- "--provider cliproxy-neon" "$D/resultados/p9.json"'
confere "flags: --effort high" 'grep -q -- "--effort high" "$D/resultados/p9.json"'
confere "clone no alvo" '[ "$(git -C "$D/repos/dono__repo" rev-parse HEAD)" = "$C3" ]'
pedido p10 "repo=dono/repo
from=$C1
background_file=../segredo
"
pedido p12 "repo=dono/repo
commit=$C2
provider=cliproxy-team
"
pedido p11 "repo=dono/repo
from=$C1
provider=openai
"
roda
confere "background_file com .. recusado" '[ -f "$D/pedidos/recusados/p10.pedido" ]'
confere "provider team aceito" 'grep -q -- "--provider cliproxy-team" "$D/resultados/p12.json"'
confere "provider desconhecido recusado" '[ -f "$D/pedidos/recusados/p11.pedido" ]'

if [ "$FALHAS" -ne 0 ]; then printf '%s falha(s)\n' "$FALHAS"; exit 1; fi
echo "todos os testes passaram"
