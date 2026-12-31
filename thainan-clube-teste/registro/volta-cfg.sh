#!/bin/sh
# Volta do portão e do proxy para 0.1.3: troca o nginx-portao e o nginx-proxy INTEIROS pelo backup do preflight
# (não extrai por cima: arquivos novos como 00-registro.conf e registro/ não sobram). Rodar no host, como root, junto
# com o compose 0.1.3 no mesmo update. Nunca mexe em data/registros (registros, ordens, inventário).
# OBRIGATÓRIO: esta volta e o compose 0.1.3 andam JUNTOS (volta-cfg.sh e, em seguida, update_app para a 0.1.3, sem
# restart no meio). Só a volta com o compose 0.1.4 = portão sem registro/inicio.sh = falha fechada (503 a tudo);
# só o compose 0.1.3 com o cfg 0.1.4 = upstream pela clube-borda que a 0.1.3 não tem.
# Uso: sh volta-cfg.sh <data/done/cfg-nginx-portao-antes-*.tgz> [APP_DATA_DIR]
set -eu
backup=${1:?backup}; app=${2:-/home/umbrel/umbrel/app-data/thainan-clube-teste}
[ -f "$backup.sha256" ] && [ "$(sha256sum "$backup" | awk '{print $1}')" = "$(cat "$backup.sha256")" ] ||
  { echo "volta: backup sem .sha256 ou com hash diferente; nada tocado"; exit 1; }
tar tzf "$backup" | grep -Ev '^(\./)?nginx-(portao|proxy)(/|$)' | grep -q . && { echo "volta: backup fora do formato; nada tocado"; exit 1; }
cfg=$app/data/cfg
tmp=$(mktemp -d "$cfg/.volta.XXXXXX"); trap 'rm -rf "$tmp"' EXIT
tar xzf "$backup" -C "$tmp"
[ -f "$tmp/nginx-portao/default.conf" ] || { echo "volta: backup sem default.conf; nada tocado"; exit 1; }
momento=$(date -u +%Y%m%dT%H%M%SZ)
if [ -d "$tmp/nginx-proxy" ]; then
  [ -f "$tmp/nginx-proxy/default.conf" ] || { echo "volta: backup com nginx-proxy sem default.conf; nada tocado"; exit 1; }
fi
mv "$cfg/nginx-portao" "$app/data/done/nginx-portao-0.1.4-$momento"
mv "$tmp/nginx-portao" "$cfg/nginx-portao"
chmod -R a+rX "$cfg/nginx-portao"
echo "volta: nginx-portao restaurado de $(basename "$backup"); o 0.1.4 ficou em data/done/nginx-portao-0.1.4-$momento"
if [ -d "$tmp/nginx-proxy" ]; then
  mv "$cfg/nginx-proxy" "$app/data/done/nginx-proxy-0.1.4-$momento"
  mv "$tmp/nginx-proxy" "$cfg/nginx-proxy"
  chmod -R a+rX "$cfg/nginx-proxy"
  echo "volta: nginx-proxy restaurado; o 0.1.4 ficou em data/done/nginx-proxy-0.1.4-$momento"
else
  echo "volta: backup sem nginx-proxy (preflight antigo); proxy não tocado"
fi
echo "volta: AGORA, no mesmo passo, update_app thainan-clube-teste para a 0.1.3 (compose 0.1.3); sem isso o portão 0.1.4 fica em 503"
