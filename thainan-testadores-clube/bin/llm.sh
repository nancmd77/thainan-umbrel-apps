#!/bin/sh
# llm (nginx): único caminho dos testadores pra fora. Só POST /v1/responses e GET /v1/models do CLIProxy.
# A chave fica só aqui (data/segredos/cliproxy-key) e vai no Authorization; o testador manda um valor fictício.
STATUS=${LLM_STATUS_DIR:-/llm}
publica() (
  umask 022
  tmp=$STATUS/.$1.$$
  trap 'rm -f "$tmp"' EXIT
  printf '%s\n' "$2" > "$tmp" && mv -f "$tmp" "$STATUS/$1"
)

# O nginx -t sozinho não prova que o processo abriu a porta. Confirme via HTTP
# na própria tnet, sem chamar o upstream; renove a prova para sondas que iniciem depois.
if [ "${1:-}" = verifica ]; then
  IFS=' ' read -r lip cidr inicio 2>/dev/null < "$STATUS/inicio" || exit 1
  resposta=$(wget -Y off -T 2 -S -O /dev/null "http://$lip:8317/" 2>&1) || :
  if ! printf '%s\n' "$resposta" | grep -q '^[[:space:]]*HTTP/1\.[01] 404 '; then
    rm -f "$STATUS/pronto"
    exit 1
  fi
  [ "$(cat "$STATUS/inicio" 2>/dev/null)" = "$lip $cidr $inicio" ] || exit 1
  publica pronto "$lip $cidr $inicio $(date +%s)"
  exit $?
fi

espera() {
  echo "llm: $*" >&2
  publica motivo "$*" || echo 'llm: não gravou o motivo' >&2
  sleep 30
  exit 1
}
rm -f "$STATUS/inicio" "$STATUS/pronto" "$STATUS/motivo" || espera 'não limpou a prontidão anterior'

# Compose registra o nome do serviço também na default. Use um alias exclusivo da tnet.
DNS=$(nslookup llm-tnet 127.0.0.11 2>/dev/null) || espera 'sem IP na tnet'
ADDR=$(ip -o -4 addr show) || espera 'não leu interfaces'
REDE=$(printf '%s\n' "$ADDR" | awk -v dns="$DNS" '
  BEGIN {
    n = split(dns, linhas, "\n")
    for (i=1; i<=n; i++) {
      if (linhas[i] ~ /^Name:/) resposta=1
      if (resposta && linhas[i] ~ /^Address([[:space:]]+[0-9]+)?:/) {
        sub(/^[^:]+:[[:space:]]*/, "", linhas[i]); split(linhas[i], a, /[[:space:]]+/)
        ips[a[1]]=1
      }
    }
  }
  $3 == "inet" {
    split($4, cidr, "/")
    if (!(cidr[1] in ips) || cidr[2] !~ /^[0-9]+$/ || cidr[2] < 1 || cidr[2] > 32) next
    split(cidr[1], octet, "."); bits=cidr[2]
    for (i=1; i<=4; i++) {
      usados=bits < 0 ? 0 : (bits > 8 ? 8 : bits)
      bloco=2^(8-usados); net[i]=octet[i]-octet[i]%bloco; bits-=8
    }
    printf "%s %d.%d.%d.%d/%d\n", cidr[1], net[1], net[2], net[3], net[4], cidr[2]
  }')
# Exige exatamente uma interface local correspondente ao alias.
set -- $REDE
[ "$#" -eq 2 ] || espera 'sem IP/sub-rede própria na tnet'
LIP=$1 CIDR=$2

K=${LLM_KEY_FILE:-/segredos/cliproxy-key}
[ -s "$K" ] || espera 'sem data/segredos/cliproxy-key'
KEY=$(tr -d ' \r\n' < "$K")
case "$KEY" in ''|*[!A-Za-z0-9._~+/=-]*) espera 'chave inválida' ;; esac

UP=https://cliproxy.thainancaldeira.com.br; HOSTH=cliproxy.thainancaldeira.com.br; DINAMICO=
if nslookup thainan-cliproxyapi_web_1 127.0.0.11 >/dev/null 2>&1; then
  HOSTH=thainan-cliproxyapi_web_1
  DINAMICO='set $cliproxy http://thainan-cliproxyapi_web_1:8317;'
  UP='$cliproxy'
fi
umask 077
cat > "${LLM_CONF:-/etc/nginx/conf.d/default.conf}" <<CONF || espera 'não gravou o nginx.conf'
server {
  listen $LIP:8317;
  allow $CIDR;
  deny all;
  resolver 127.0.0.11 valid=10s ipv6=off;
  $DINAMICO
  client_max_body_size 64m;
  proxy_http_version 1.1;
  proxy_set_header Host $HOSTH;
  proxy_set_header Authorization "Bearer $KEY";
  proxy_set_header User-Agent "thainan-testadores-clube/0.1 (+https://github.com/nancmd77/thainan-umbrel-apps)";
  proxy_ssl_server_name on;
  proxy_buffering off;
  proxy_request_buffering off;
  proxy_read_timeout 900s;
  proxy_send_timeout 900s;
  location = /v1/responses { limit_except POST { deny all; } proxy_pass $UP/v1/responses; }
  location = /v1/models { limit_except GET { deny all; } proxy_pass $UP/v1/models; }
  location / { return 404; }
}
CONF
nginx -t >/dev/null 2>&1 || espera 'configuração do nginx inválida'
publica inicio "$LIP $CIDR $(date +%s)" || espera 'não gravou o início do nginx'
echo "llm: tnet $LIP ($CIDR), upstream $HOSTH"
exec nginx -g 'daemon off;'
