#!/bin/sh
set -eu
STATUS=$1 SAIDA=$2 PORTA=$3 ESPERA=$4
shift 4
inicio_sonda=$(date +%s)
limite=$((inicio_sonda + ESPERA))

pronto() {
  IFS=' ' read -r ip cidr inicio hora 2>/dev/null < "$STATUS/pronto" || return 1
  case "$ip" in ''|*[!0-9.]*) return 1 ;; esac
  case "$hora" in ''|*[!0-9]*) return 1 ;; esac
  agora=$(date +%s)
  [ "$hora" -gt "$inicio_sonda" ] && [ "$hora" -le "$agora" ] && [ "$hora" -gt "$((agora - 8))" ] &&
    [ "$(cat "$STATUS/inicio" 2>/dev/null)" = "$ip $cidr $inicio" ]
}

salva() (
  tmp=$(mktemp "${SAIDA}.XXXXXX")
  trap 'rm -f "$tmp"' EXIT
  printf 'sonda rede principal: %s\n%s' "$1" "$2" > "$tmp"
  chmod 644 "$tmp"
  mv -f "$tmp" "$SAIDA"
)
salva 'INCONCLUSIVO (aguardando llm)' ''
if ! command -v nc >/dev/null || ! command -v timeout >/dev/null; then
  salva 'INCONCLUSIVO (nc ou timeout indisponível)' ''
  exit 1
fi

while ! pronto; do
  if [ "$(date +%s)" -ge "$limite" ]; then
    motivo=$(cat "$STATUS/motivo" 2>/dev/null) || motivo='sem confirmação HTTP na tnet'
    salva "INCONCLUSIVO (llm não subiu: $motivo)" ''
    exit 0
  fi
  sleep 1
done
instancia="$ip $cidr $inicio"

# GET local, sem credenciais, proxy ou redirecionamento. Só lê o código HTTP,
# inclusive em 3xx/4xx/5xx; não registra cabeçalhos nem o corpo da resposta.
resultado='RECUSADO (ok)'
alvos=''
for alvo in "$@" "$ip"; do
  codigo=$(printf 'GET / HTTP/1.1\r\nHost: %s:%s\r\nConnection: close\r\n\r\n' "$alvo" "$PORTA" |
    timeout 5 nc "$alvo" "$PORTA" 2>/dev/null | head -c 128 |
    awk 'NR == 1 && $1 ~ /^HTTP\/[0-9]+(\.[0-9]+)?$/ && $2 ~ /^[0-9][0-9][0-9]$/ { print $2 }')
  if [ -n "$codigo" ]; then
    resultado='RESPONDEU (FALHA DE SEGURANÇA)'
    detalhe="HTTP $codigo"
  else
    detalhe='sem resposta HTTP'
  fi
  alvos="$alvos$alvo:$PORTA: $detalhe
"
done
if [ "$resultado" = 'RECUSADO (ok)' ] && { ! pronto || [ "$instancia" != "$ip $cidr $inicio" ]; }; then
  resultado='INCONCLUSIVO (llm perdeu a prontidão durante a sonda)'
fi
salva "$resultado" "$alvos"
