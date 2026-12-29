#!/bin/bash
# db (supabase/postgres:15.8.1.060, a imagem da produção): banco DESCARTÁVEL, refeito do zero a cada geração
# (data/run/geracao muda = head novo ou reset.sh). No initdb entram só os scripts da imagem + 00-supabase-roles.sql
# do head (papéis, schemas, auth.uid/jwt no formato do GoTrue, auth.users mínimo). O schema.sql NÃO entra no initdb:
# o migra.sh aplica depois que o GoTrue rodou as migrações dele (auth.sessions, auth.mfa_factors, auth.identities reais),
# com ON_ERROR_STOP e transação única; no initdb um erro passaria calado ou derrubaria o banco sem log útil.
# Sinal: data/run/db-pronto = geração (banco aceitando TCP com os papéis prontos). O laço do compose chama de novo.
set -u
R=/run-data
PGD=/var/lib/postgresql/data
while [ ! -s $R/env/senhas.env ] || [ ! -s $R/env/db.env ] || [ ! -s $R/atual ] || [ ! -s $R/geracao ]; do echo "db: esperando o prep"; sleep 10; done
G=$(cat $R/geracao); SHA=$(cat $R/atual); S=$R/build/$SHA/sql
[ -f $S/00-supabase-roles.sql ] || { echo "db: sem $S/00-supabase-roles.sql"; sleep 10; exit 1; }
set -a; . $R/env/db.env; set +a
rm -f $R/db-pronto $R/schema-pronto $R/pub/pronto $R/pub/ambiente.json || exit 1
# Apaga o banco anterior (pasta própria do app, nunca outra).
case "$PGD" in /var/lib/postgresql/data) find "$PGD" -mindepth 1 -delete || exit 1 ;; *) echo "db: PGDATA inesperado"; exit 1 ;; esac
# O init cria a pasta no host; aqui vale o usuário postgres da imagem, antes de baixar privilégio.
chown postgres:postgres "$PGD" && chmod 700 "$PGD" || { echo "db: ajustar permissões do PGDATA" >&2; exit 1; }
I=/docker-entrypoint-initdb.d/init-scripts
rm -f $I/zz-roost-schema.sql
cp $S/00-supabase-roles.sql $I/99-roost-roles.sql && chmod 644 $I/99-roost-roles.sql || { echo "db: copiar roles"; exit 1; }
echo "db: geração $G, head $SHA, subindo do zero"
docker-entrypoint.sh postgres -D /etc/postgresql &
P=$!
ok=0
for i in $(seq 1 180); do
  kill -0 $P 2>/dev/null || { echo "db: postgres saiu na inicialização"; wait $P; sleep 30; exit 1; }
  # TCP só responde no servidor definitivo (o temporário do initdb escuta só no socket)
  if PGPASSWORD=$POSTGRES_PASSWORD psql -h 127.0.0.1 -U supabase_admin -d postgres -XtAc \
      "select to_regprocedure('auth.jwt()') is not null and to_regclass('auth.users') is not null and exists(select from pg_roles where rolname='authenticator')" 2>/dev/null | grep -q t; then ok=1; break; fi
  sleep 2
done
[ $ok = 1 ] || { echo "db: não ficou pronto em 6 min"; kill -INT $P; wait $P; exit 1; }
echo "$G" > $R/db-pronto
echo "db: pronto (geração $G); esperando o GoTrue e o migra.sh"
while kill -0 $P 2>/dev/null && [ "$(cat $R/geracao)" = "$G" ]; do sleep 5; done
if kill -0 $P 2>/dev/null; then echo "db: geração nova, refazendo do zero"; rm -f $R/db-pronto $R/schema-pronto; kill -INT $P; wait $P; exit 0; fi
echo "db: postgres caiu"; rm -f $R/db-pronto $R/schema-pronto; exit 1
