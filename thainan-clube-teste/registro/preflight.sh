#!/bin/sh
# Portão do clube (0.1.4, registro de acesso, pagina-bio #301): preflight do pacote cfg ANTES do
# update_app. Roda no host (Nonve), como root, com o app ainda na versão em uso.
# Uso: sh preflight.sh <pacote cfg-registro-AAAAMMDD.tgz> <sha256 esperado> [APP_DATA_DIR]
# Etapas 1-3 só leem e testam em container descartável (--network none, cópia temporária): falha
# aqui não toca a instalação. Só com tudo certo: 4) guarda o nginx-portao atual em data/done e
# 5) coloca o pacote (+ .sha256) em data/incoming. Depois disso, update_app thainan-clube-teste.
set -eu
pacote=${1:?pacote}; esperado=${2:?sha256 esperado}
app=${3:-/home/umbrel/umbrel/app-data/thainan-clube-teste}
img=${PREFLIGHT_IMAGEM:-nginx:alpine}
nome=$(basename "$pacote")
case $nome in cfg*.tgz) ;; *) echo "preflight: o nome precisa ser cfg*.tgz"; exit 1;; esac
atual=$app/data/cfg/nginx-portao
[ -d "$atual" ] || { echo "preflight: $atual não existe"; exit 1; }
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT

# 1) hash do pacote
obtido=$(sha256sum "$pacote" | awk '{print $1}')
[ "$obtido" = "$esperado" ] || { echo "preflight: sha256 $obtido diferente do esperado; nada tocado"; exit 1; }
# 2) conteúdo: só nginx-portao/, sem caminho absoluto nem "..", com todos os arquivos do registro
tar tzf "$pacote" > "$tmp/lista" || { echo "preflight: tar ilegível; nada tocado"; exit 1; }
if grep -Ev '^(\./)?nginx-portao(/|$)' "$tmp/lista" | grep -q . || grep -Eq '(^/|(^|/)\.\.(/|$))' "$tmp/lista"; then
  echo "preflight: o pacote tem caminho fora de nginx-portao/; nada tocado"; exit 1
fi
for f in default.conf 00-registro.conf registro/acesso.inc registro/funcoes.sh registro/inicio.sh \
  registro/vigia.sh registro/ler.sh registro/operador.sh registro/preserva.sh; do
  grep -Fxq -e "nginx-portao/$f" -e "./nginx-portao/$f" "$tmp/lista" || { echo "preflight: falta nginx-portao/$f; nada tocado"; exit 1; }
done
# 3) o mesmo que o init fará (extração por cima do nginx-portao atual), numa cópia: nginx -t e a
#    preparação do registro (inicio.sh só prepara) no nginx:alpine, sem rede e com /registros temporário.
mkdir "$tmp/cfg"
cp -a "$atual" "$tmp/cfg/nginx-portao"
tar xzf "$pacote" -C "$tmp/cfg"
grep -q 'proxy_pass http://10.250.21.11:80;' "$tmp/cfg/nginx-portao/default.conf" ||
  { echo "preflight: default.conf não aponta para o proxy na clube-borda; nada tocado"; exit 1; }
docker run --rm --network none --label hark.preflight=1 -m 64m \
  -v "$tmp/cfg/nginx-portao:/etc/nginx/conf.d:ro" --tmpfs /registros:mode=700 \
  -e REGISTRO_SO_PREPARAR=1 --entrypoint /bin/sh "$img" -c \
  'sh /etc/nginx/conf.d/registro/inicio.sh && nginx -t' ||
  { echo "preflight: nginx -t ou preparação do registro falhou no container descartável; nada tocado"; exit 1; }
# 4) backup do nginx-portao atual (volta: volta-cfg.sh com este arquivo)
momento=$(date -u +%Y%m%dT%H%M%SZ)
backup=$app/data/done/cfg-nginx-portao-antes-$momento.tgz
tar czf "$backup.tmp" -C "$app/data/cfg" nginx-portao && mv "$backup.tmp" "$backup"
sha256sum "$backup" | awk '{print $1}' > "$backup.sha256"
echo "preflight: backup $backup"
# 5) só agora o pacote entra no incoming
cp "$pacote" "$app/data/incoming/$nome.tmp" && mv "$app/data/incoming/$nome.tmp" "$app/data/incoming/$nome"
printf '%s  %s\n' "$esperado" "$nome" > "$app/data/incoming/$nome.sha256"
echo "preflight: ok; $nome no incoming. Próximo passo: update_app thainan-clube-teste"
