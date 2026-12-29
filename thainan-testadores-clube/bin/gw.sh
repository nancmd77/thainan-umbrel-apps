#!/bin/sh
# gw (nginx): a origem do clube local. /auth/v1 -> GoTrue, /rest/v1 -> PostgREST, /api -> Express, resto -> front (SPA).
# Resolução dinâmica (resolver do Docker) pra não ficar com IP velho quando um serviço reinicia.
R=/run-data
SHA=$(cat $R/atual 2>/dev/null)
[ -n "$SHA" ] && [ -f $R/build/$SHA/front/index.html ] || { sleep 5; exit 0; }
cat > /etc/nginx/conf.d/default.conf <<CONF
server {
  listen 8080;
  server_name _;
  resolver 127.0.0.11 valid=10s ipv6=off;
  client_max_body_size 20m;
  root $R/build/$SHA/front;
  proxy_http_version 1.1;
  proxy_set_header Host \$http_host;
  proxy_set_header X-Forwarded-For \$remote_addr;
  proxy_set_header X-Forwarded-Proto http;
  proxy_read_timeout 120s;
  location /auth/v1/ { set \$u auth:9999; rewrite ^/auth/v1/(.*)\$ /\$1 break; proxy_pass http://\$u; }
  location /rest/v1/ { set \$u rest:3000; rewrite ^/rest/v1/(.*)\$ /\$1 break; proxy_pass http://\$u; }
  location /api/ { set \$u backend:3001; proxy_pass http://\$u; }
  location /realtime/ { return 503; }
  location /storage/ { return 503; }
  location /assets/ { try_files \$uri =404; add_header Cache-Control "public, max-age=3600"; }
  location / { try_files \$uri /index.html; add_header Cache-Control "no-store"; }
}
CONF
nginx -t || { sleep 30; exit 1; }
echo "gw: front $SHA"
nginx -g 'daemon off;' & P=$!
while kill -0 $P 2>/dev/null && [ "$(cat $R/atual)" = "$SHA" ]; do sleep 5; done
kill $P 2>/dev/null; wait $P
