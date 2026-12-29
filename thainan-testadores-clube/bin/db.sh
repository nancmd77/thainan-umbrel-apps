#!/bin/bash
# db (supabase/postgres 15.8, a mesma imagem da produção): banco DESCARTÁVEL. Cada geração (data/run/geracao)
# apaga o PGDATA e sobe do zero com 00-supabase-roles.sql + schema.sql do head montado (igual ao dokploy-template).
set -u
R=/run-data
while [ ! -s $R/env/db.env ] || [ ! -s $R/atual ] || [ ! -s $R/geracao ]; do echo "db: esperando o prep"; sleep 10; done
G=$(cat $R/geracao); SHA=$(cat $R/atual); S=$R/build/$SHA/sql
[ -f $S/schema.sql ] || { echo "db: sem $S/schema.sql"; sleep 10; exit 1; }
set -a; . $R/env/db.env; set +a
PGD=/var/lib/postgresql/data
rm -f $R/db-pronto
find $PGD -mindepth 1 -delete 2>/dev/null
I=/docker-entrypoint-initdb.d/init-scripts
cp $S/00-supabase-roles.sql $I/99-roost-roles.sql && cp $S/schema.sql $I/zz-roost-schema.sql && chmod 644 $I/99-roost-roles.sql $I/zz-roost-schema.sql
echo "db: geração $G, head $SHA, subindo do zero"
docker-entrypoint.sh postgres -D /etc/postgresql &
P=$!
ok=0
for i in $(seq 1 180); do
  kill -0 $P 2>/dev/null || { echo "db: postgres saiu na inicialização (schema.sql falhou?)"; wait $P; sleep 60; exit 1; }
  if PGPASSWORD=$POSTGRES_PASSWORD psql -h 127.0.0.1 -U supabase_admin -d postgres -XtAc "select to_regclass('public.profiles') is not null" 2>/dev/null | grep -q t; then ok=1; break; fi
  sleep 2
done
[ $ok = 1 ] || { echo "db: não ficou pronto em 6 min"; kill -INT $P; wait $P; exit 1; }
echo "$G" > $R/db-pronto; chown 1000:1000 $R/db-pronto
echo "db: pronto (geração $G)"
while kill -0 $P 2>/dev/null && [ "$(cat $R/geracao)" = "$G" ]; do sleep 5; done
if kill -0 $P 2>/dev/null; then echo "db: geração nova, reiniciando do zero"; rm -f $R/db-pronto; kill -INT $P; wait $P; exit 0; fi
echo "db: postgres caiu"; rm -f $R/db-pronto; exit 1
