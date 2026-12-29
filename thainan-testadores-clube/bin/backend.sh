#!/bin/sh
# backend (Express do clube em node:22-alpine, como na produção; uid 1000): sobe quando o migra.sh publicou
# data/run/pub/pronto da geração atual. Sem Stripe secreto, Mux, Redis e MinIO (as rotas que dependem disso respondem erro).
R=/run-data
G=$(cat $R/geracao 2>/dev/null); SHA=$(cat $R/atual 2>/dev/null)
[ -n "$G" ] && grep -q "^$SHA $G\$" $R/pub/pronto 2>/dev/null && [ -f $R/build/$SHA/backend/dist/index.js ] || { sleep 3; exit 0; }
set -a; . $R/env/backend.env; set +a
cd $R/build/$SHA/backend || exit 1
echo "backend: $SHA geração $G"
node dist/index.js & P=$!
while kill -0 $P 2>/dev/null && [ "$(cat $R/geracao)" = "$G" ]; do sleep 3; done
kill $P 2>/dev/null; wait $P; echo "backend: parou"
