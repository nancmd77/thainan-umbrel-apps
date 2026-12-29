#!/bin/sh
# seed (postgres:15-alpine: psql + wget): uma vez por geração, depois do banco e do GoTrue prontos.
# 1) migrações do head a partir de 20261224150000 (as anteriores já estão no schema.sql; mesma regra do ensaio
#    work/menu-aulas/pgrst da central), cada uma numa transação, erro só registrado;
# 2) contas fictícias pela API admin do GoTrue (e-mail confirmado); 3) dados pt-BR (seed.sql); 4) reload do PostgREST.
R=/run-data
G=$(cat $R/geracao 2>/dev/null); SHA=$(cat $R/atual 2>/dev/null)
[ -n "$G" ] && [ "$(cat $R/db-pronto 2>/dev/null)" = "$G" ] || exit 0
grep -q "^$SHA $G\$" $R/pub/pronto 2>/dev/null && exit 0
wget -q -O /dev/null -T 5 http://auth:9999/health 2>/dev/null || { echo "seed: esperando o GoTrue"; exit 0; }
set -a; . $R/env/clube.env; . $R/pub/contas.env; set +a
export PGPASSWORD=$POSTGRES_PASSWORD
PSQL="psql -h db -U supabase_admin -d postgres -X -q"
L=$R/seed-$G.log; : > $L
echo "seed: geração $G head $SHA" | tee -a $L
for f in $(ls $R/build/$SHA/sql/migrations/*.sql | sort); do
  n=$(basename $f); p=${n%%_*}
  [ "$p" -lt 20261224150000 ] && continue
  if $PSQL -v ON_ERROR_STOP=1 -1 -f $f >>$L 2>&1; then echo "migração $n ok" | tee -a $L; else echo "migração $n ERRO (normal se já está no schema.sql)" | tee -a $L; fi
done
conta() { # email senha username nome
  body="{\"email\":\"$1\",\"password\":\"$2\",\"email_confirm\":true,\"user_metadata\":{\"username\":\"$3\",\"display_name\":\"$4\"}}"
  wget -q -O - -T 20 --header "Authorization: Bearer $SERVICE_ROLE_KEY" --header "apikey: $SERVICE_ROLE_KEY" \
    --header "Content-Type: application/json" --post-data "$body" http://auth:9999/admin/users >/dev/null 2>>$L \
    && echo "conta $3 ok" | tee -a $L || echo "conta $3 FALHOU" | tee -a $L
}
conta "$CONTA_ADMIN_EMAIL" "$CONTA_ADMIN_SENHA" thaenancaldeira "thainan (admin de teste)"
conta "$CONTA_MEMBRO_EMAIL" "$CONTA_MEMBRO_SENHA" lia_moura "lia moura"
conta "$CONTA_ASSINANTE_EMAIL" "$CONTA_ASSINANTE_SENHA" caio_setup "caio setup"
conta "rafa.pc@example.com" "Tt$(head -c 12 /dev/urandom | od -An -tx1 | tr -d ' \n')" rafa_pc "rafa pc"
$PSQL -v admin="$CONTA_ADMIN_EMAIL" -v membro="$CONTA_MEMBRO_EMAIL" -v assinante="$CONTA_ASSINANTE_EMAIL" -f /app-bin/seed.sql >>$L 2>&1
echo "seed.sql: $(grep -c ERROR $L) erros no log" | tee -a $L
$PSQL -c "NOTIFY pgrst, 'reload schema'" >>$L 2>&1
$PSQL -tAc "select 'contas='||count(*) from auth.users; select 'grupos='||count(*) from groups; select 'posts='||count(*) from posts; select 'admin='||count(*) from profiles where role='admin'" | tee -a $L
sleep 3
echo "$SHA $G" > $R/pub/pronto && chown 1000:1000 $R/pub/pronto $L
echo "seed: pronto" | tee -a $L
