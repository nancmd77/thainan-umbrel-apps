#!/bin/sh
# auth (GoTrue v2.172.1, o mesmo da produção): sobe depois do banco de cada geração (roda as próprias migrações).
R=/run-data
G=$(cat $R/geracao 2>/dev/null)
[ -n "$G" ] && [ "$(cat $R/db-pronto 2>/dev/null)" = "$G" ] && [ -s $R/env/auth.env ] || { sleep 3; exit 0; }
set -a; . $R/env/auth.env; set +a
echo "auth: geração $G"
auth & P=$!
while kill -0 $P 2>/dev/null && [ "$(cat $R/db-pronto 2>/dev/null)" = "$G" ]; do sleep 3; done
kill $P 2>/dev/null; wait $P; echo "auth: parou (geração $G)"
