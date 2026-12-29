#!/bin/sh
# migra (postgres:15-alpine: psql 15 + wget; roda como root no serviço "migra" do compose): uma passada por geração.
# Ordem (igual à da produção, só que com o GoTrue de verdade antes do schema):
#   db.sh (roles) -> GoTrue (migrações do auth) -> schema.sql -> migrações >= MIG_DESDE -> portões -> seed.sql -> NOTIFY
#   -> PostgREST /ready -> data/run/pub/pronto = "<sha> <geração>" (sinal pro backend e pros testadores).
# MIG_DESDE: as migrações anteriores já estão no schema.sql do repo (reaplicar CREATE OR REPLACE antigo voltaria funções
# pra versões velhas). Ensaio PGlite em 5a43f87: 20261226140000 e 20261226230000 dão "already exists" (estão no schema),
# o resto entra. "already exists" = JA-NO-SCHEMA; qualquer outro erro = FALHA, e a geração sai marcada "parcial".
# seed.sql: o de work/seed (copiado pra bin/seed.sql), uma transação, \getenv SEED_SENHA_* (run/env/senhas.env).
# Saída: data/run/migra-<g>.log, data/run/pub/ambiente.json (sha, geração, estado, migrações, contas) e pub/pronto.
R=/run-data
MIG_DESDE=${MIG_DESDE:-20261224150000}
SEED=${SEED_SQL:-/app-bin/seed.sql}
G=$(cat $R/geracao 2>/dev/null); SHA=$(cat $R/atual 2>/dev/null)
[ -n "$G" ] && [ "$(cat $R/db-pronto 2>/dev/null)" = "$G" ] || exit 0
grep -q "^$SHA $G\$" $R/pub/pronto 2>/dev/null && exit 0
grep -q "^$SHA $G " $R/schema-pronto 2>/dev/null && [ ! -f $R/migra-$G.tentar ] && exit 0  # já fez (falhou no seed): espera reset
wget -q -O /dev/null -T 5 http://auth:9999/health 2>/dev/null || { echo "migra: esperando o GoTrue"; exit 0; }
set -a; . $R/env/clube.env; [ -s $R/env/senhas.env ] && . $R/env/senhas.env; set +a
export PGPASSWORD=$POSTGRES_PASSWORD
PSQL="psql -h db -U supabase_admin -d postgres -X -q -v ON_ERROR_STOP=1"
S=$R/build/$SHA/sql
L=$R/migra-$G.log; : > $L
rm -f $R/migra-$G.tentar
log() { echo "$*" | tee -a $L; }
fim() { # estado motivo
  printf '{"sha":"%s","geracao":%s,"estado":"%s","motivo":"%s","em":"%s","migracoes":[%s]}\n' \
    "$SHA" "$G" "$1" "$2" "$(date -Iseconds)" "$(echo "$MIGS" | sed 's/,$//')" > $R/pub/ambiente.json
  echo "$SHA $G $1" > $R/schema-pronto
  log "migra: $1 ($2)"
}
MIGS=""
log "migra: geração $G head $SHA (MIG_DESDE=$MIG_DESDE)"

# 0) o GoTrue terminou as migrações dele? (sem isso o schema e a 20261225170000 quebram)
$PSQL -tAc "select to_regclass('auth.sessions') is not null and to_regclass('auth.mfa_factors') is not null and to_regclass('auth.identities') is not null" | grep -q t \
  || { log "migra: tabelas do GoTrue ainda não existem, tento de novo"; exit 0; }

# 1) schema.sql inteiro numa transação
if $PSQL -1 -f $S/schema.sql >>$L 2>&1; then log "schema.sql ok"; else fim falhou "schema.sql (ver migra-$G.log)"; exit 0; fi

# 2) migrações do head
PARCIAL=""
for f in $(ls $S/migrations/*.sql 2>/dev/null | sort); do
  n=$(basename $f); p=${n%%_*}
  case "$p" in *[!0-9]*|'') log "migração $n ignorada (nome)"; continue ;; esac
  [ "$p" -lt "$MIG_DESDE" ] && continue
  if $PSQL -1 -f $f > /tmp/m.out 2>&1; then r=ok
  elif grep -q "already exists" /tmp/m.out; then r=ja-no-schema
  else r=FALHA; PARCIAL=1; fi
  cat /tmp/m.out >> $L; log "migração $n $r"; MIGS="$MIGS{\"arquivo\":\"$n\",\"resultado\":\"$r\"},"
done

# 3) portões (armadilhas #238 e cortesia): auth.uid() tem que ler request.jwt.claims (PostgREST sem GUC legado)
U=$($PSQL -tAc "select set_config('request.jwt.claims','{\"sub\":\"00000000-0000-4000-8000-0000000000aa\",\"role\":\"authenticated\"}',false); select auth.uid()" | tail -1)
[ "$U" = "00000000-0000-4000-8000-0000000000aa" ] || { fim falhou "auth.uid() não lê request.jwt.claims (veio '$U')"; exit 0; }
$PSQL -tAc "select to_regclass('public.profiles') is not null" | grep -q t || { fim falhou "sem public.profiles"; exit 0; }

# 4) seed fictício (aborta sozinho se já rodou ou se houver conta fora de .invalid)
if [ -f "$SEED" ]; then
  [ -n "${SEED_SENHA_ADMIN:-}" ] || { fim falhou "sem SEED_SENHA_* em run/env/senhas.env"; exit 0; }
  if $PSQL -f "$SEED" >>$L 2>&1; then log "seed.sql ok"; else fim falhou "seed.sql (ver migra-$G.log)"; exit 0; fi
  if [ -s $R/pub/contas.env ]; then
    for e in $(grep '_EMAIL=' $R/pub/contas.env | cut -d= -f2); do
      $PSQL -tAc "select count(*) from auth.users where email='$e' and email_confirmed_at is not null" | grep -qx 1 \
        || { fim falhou "conta $e do contas.env não existe no seed"; exit 0; }
    done
  fi
else
  log "migra: sem $SEED, banco sem dados (só o schema)"; PARCIAL=1
fi
$PSQL -c "NOTIFY pgrst, 'reload schema'" >>$L 2>&1

# 5) PostgREST com o cache novo (admin-server-port 3002 /ready = pool + schema cache ok)
ok=0
for i in $(seq 1 30); do
  sleep 2
  wget -q -O /dev/null -T 5 http://rest:3002/ready 2>/dev/null && wget -q -O /dev/null -T 5 http://rest:3000/ 2>/dev/null && { ok=1; break; }
done
[ $ok = 1 ] || { fim falhou "PostgREST não ficou ready"; exit 0; }
$PSQL -tAc "select 'contas='||count(*) from auth.users; select 'perfis='||count(*) from profiles; select 'grupos='||count(*) from groups; select 'posts='||count(*) from posts" >>$L 2>&1

if [ -n "$PARCIAL" ]; then fim parcial "migração com FALHA ou sem seed"; else fim ok "pronto"; fi
echo "$SHA $G" > $R/pub/pronto
log "migra: pronto (geração $G)"
