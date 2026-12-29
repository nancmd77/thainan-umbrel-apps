#!/bin/sh
# llm (nginx): único caminho dos testadores pra fora. Só POST /v1/responses e GET /v1/models do CLIProxy.
# A chave fica só aqui (data/segredos/cliproxy-key) e vai no Authorization; o testador manda um valor fictício.
K=/segredos/cliproxy-key
[ -s $K ] || { echo "llm: sem data/segredos/cliproxy-key"; sleep 30; exit 0; }
KEY=$(tr -d ' \r\n' < $K)
UP=https://cliproxy.thainancaldeira.com.br; HOSTH=cliproxy.thainancaldeira.com.br
if nslookup thainan-cliproxyapi_web_1 127.0.0.11 >/dev/null 2>&1; then UP=http://thainan-cliproxyapi_web_1:8317; HOSTH=thainan-cliproxyapi_web_1; fi
umask 077
cat > /etc/nginx/conf.d/default.conf <<CONF
server {
  listen 8317;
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
nginx -t 2>&1 | grep -v Bearer
echo "llm: upstream $UP"
exec nginx -g 'daemon off;'
