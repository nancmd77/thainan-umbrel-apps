#!/bin/sh
# Volta do portão para 0.1.3: troca o nginx-portao INTEIRO pelo backup do preflight (não extrai por
# cima: arquivos novos como 00-registro.conf e registro/ não sobram). Rodar no host, como root, junto
# com o compose 0.1.3 no mesmo update. Nunca mexe em data/registros (registros, ordens, inventário).
# Uso: sh volta-cfg.sh <data/done/cfg-nginx-portao-antes-*.tgz> [APP_DATA_DIR]
set -eu
backup=${1:?backup}; app=${2:-/home/umbrel/umbrel/app-data/thainan-clube-teste}
[ -f "$backup.sha256" ] && [ "$(sha256sum "$backup" | awk '{print $1}')" = "$(cat "$backup.sha256")" ] ||
  { echo "volta: backup sem .sha256 ou com hash diferente; nada tocado"; exit 1; }
tar tzf "$backup" | grep -Ev '^(\./)?nginx-portao(/|$)' | grep -q . && { echo "volta: backup fora do formato; nada tocado"; exit 1; }
cfg=$app/data/cfg
tmp=$(mktemp -d "$cfg/.volta.XXXXXX"); trap 'rm -rf "$tmp"' EXIT
tar xzf "$backup" -C "$tmp"
[ -f "$tmp/nginx-portao/default.conf" ] || { echo "volta: backup sem default.conf; nada tocado"; exit 1; }
momento=$(date -u +%Y%m%dT%H%M%SZ)
mv "$cfg/nginx-portao" "$app/data/done/nginx-portao-0.1.4-$momento"
mv "$tmp/nginx-portao" "$cfg/nginx-portao"
chmod -R a+rX "$cfg/nginx-portao"
echo "volta: nginx-portao restaurado de $(basename "$backup"); o 0.1.4 ficou em data/done/nginx-portao-0.1.4-$momento"
