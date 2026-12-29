#!/bin/sh
# gw (nginx): a origem única do clube local (alias "clube" na tnet), como o kong+proxy da produção.
#   /auth/v1/ -> auth:9999   /rest/v1/ -> rest:3000   /api/ -> backend:3001   /__mail/ -> mailpit (MP_WEBROOT=__mail)
#   /realtime/ e /storage/ -> 503 (sem realtime nem storage no ambiente local)   /__clube -> JSON com o head no ar
#   resto -> front do head atual (SPA). Toda resposta leva X-Clube-Sha e X-Clube-Geracao.
# Mesma origem pra front, auth e rest (armadilha #202: VITE_SUPABASE_URL na própria porta, sem CORS).
# Resolver do Docker com valid=10s: serviço que reinicia (troca de geração) não fica com IP velho.
R=/run-data
SHA=$(cat $R/atual 2>/dev/null); G=$(cat $R/geracao 2>/dev/null)
[ -n "$SHA" ] && [ -f $R/build/$SHA/front/index.html ] || { sleep 5; exit 0; }
cat > /etc/nginx/conf.d/default.conf <<CONF
server {
  listen 8080;
  server_name _;
  resolver 127.0.0.11 valid=10s ipv6=off;
  client_max_body_size 20m;
  root $R/build/$SHA/front;
  add_header X-Clube-Sha $SHA always;
  add_header X-Clube-Geracao $G always;
  proxy_http_version 1.1;
  proxy_set_header Host \$http_host;
  proxy_set_header X-Forwarded-For \$remote_addr;
  proxy_set_header X-Forwarded-Proto http;
  proxy_set_header Upgrade \$http_upgrade;
  proxy_set_header Connection \$http_connection;
  proxy_read_timeout 120s;
  location = /__clube { default_type application/json; alias $R/pub/ambiente.json; add_header Cache-Control "no-store"; }
  location /auth/v1/ { set \$u auth:9999; rewrite ^/auth/v1/(.*)\$ /\$1 break; proxy_pass http://\$u; }
  location /rest/v1/ { set \$u rest:3000; rewrite ^/rest/v1/(.*)\$ /\$1 break; proxy_pass http://\$u; }
  location /api/ { set \$u backend:3001; proxy_pass http://\$u; }
  location /__mail/ { set \$u mail:8025; proxy_pass http://\$u; }
  location /realtime/ { return 503; }
  location /storage/ { return 503; }
  location /assets/ { try_files \$uri =404; add_header Cache-Control "public, max-age=3600"; add_header X-Clube-Sha $SHA always; }
  location / { try_files \$uri /index.html; add_header Cache-Control "no-store"; add_header X-Clube-Sha $SHA always; add_header X-Clube-Geracao $G always; }
}
CONF
nginx -t 2>&1 || { sleep 30; exit 1; }
echo "gw: front $SHA (geração $G)"
nginx -g 'daemon off;' & P=$!
while kill -0 $P 2>/dev/null && [ "$(cat $R/atual)" = "$SHA" ] && [ "$(cat $R/geracao)" = "$G" ]; do sleep 5; done
kill $P 2>/dev/null; wait $P
