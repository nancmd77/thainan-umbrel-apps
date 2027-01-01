#!/usr/bin/env bash
# Último passo do robô do thainan-nod (job publish de .github/workflows/thainan-nod.yml), separado para ter teste
# sem push real (scripts/test-thainan-nod.py usa um repositório bare local como REMOTE).
# Pré-condição: árvore no STORE_SHA com as mudanças do `thainan_nod.py apply` ainda sem commit.
# Commit -> gitleaks -> main do REMOTE ainda em STORE_SHA? -> tag da versão ainda livre? -> tag anotada ->
# push atômico de main + tag com --force-with-lease=refs/heads/main:STORE_SHA (sem rebase).
# Se qualquer passo recusar, a loja não muda (nem main nem tag). As imagens já enviadas ao GHCR pelo job build
# NÃO são desfeitas: as tags <nome>-<commit>/<nome>-<versão> podem sobrar lá (sem rollback).
# Saída: 0 publicado; 2 entrada inválida/nada a publicar; 3 main andou; 4 tag já existe; 5 segredo; outro = git recusou.
set -euo pipefail

: "${STORE_SHA:?}" "${VERSION:?}" "${TAG:?}" "${GITLEAKS_BIN:?}"
REMOTE=${REMOTE:-https://github.com/${GITHUB_REPOSITORY:?}.git}
TAGREF="refs/tags/thainan-nod-v$VERSION"

[[ "$STORE_SHA" =~ ^[0-9a-f]{40}$ ]] || { echo "store_sha inválido: $STORE_SHA"; exit 2; }
[[ "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+(-r[0-9]+)?$ ]] || { echo "versão inválida: $VERSION"; exit 2; }
[ "$(git rev-parse HEAD)" = "$STORE_SHA" ] || { echo "árvore em $(git rev-parse HEAD), esperado $STORE_SHA"; exit 2; }

main_remota() { git ls-remote --exit-code "$REMOTE" refs/heads/main | cut -f1; }

git config user.name "appstore-bot"
git config user.email "appstore-bot@users.noreply.github.com"
git add -A thainan-nod
git diff --cached --quiet && { echo "apply não mudou nada em thainan-nod; nada publicado."; exit 2; }
git commit -q -m "auto-update: thainan-nod -> $VERSION (Nod $TAG)"
[ "$(git rev-parse HEAD~1)" = "$STORE_SHA" ] || { echo "commit não é filho de $STORE_SHA"; exit 2; }

"$GITLEAKS_BIN" git --no-banner --redact --log-opts="-1" . || { echo "Segredo detectado no commit; nada publicado."; exit 5; }

atual=$(main_remota)
[ "$atual" = "$STORE_SHA" ] || { echo "main andou durante o run ($STORE_SHA -> $atual); loja não mudou."; exit 3; }
if [ -n "$(git ls-remote "$REMOTE" "$TAGREF")" ]; then
  echo "tag thainan-nod-v$VERSION já existe no remoto; loja não mudou."; exit 4
fi

git tag -a "thainan-nod-v$VERSION" -m "thainan-nod $VERSION (Nod $TAG)"
if [ -n "${GH_TOKEN:-}" ]; then
  auth=$(printf 'x-access-token:%s' "$GH_TOKEN" | base64 -w0)
  [ -n "${GITHUB_ACTIONS:-}" ] && echo "::add-mask::$auth"
  # credencial por variável de ambiente do git (fora do argv e do .git/config), só neste comando
  export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0="http.https://github.com/.extraheader" GIT_CONFIG_VALUE_0="AUTHORIZATION: basic $auth"
fi
git push --atomic --force-with-lease="refs/heads/main:$STORE_SHA" "$REMOTE" HEAD:refs/heads/main "$TAGREF"
echo "publicado thainan-nod $VERSION"
