#!/bin/bash
# reset.sh: zera o banco do clube local e reaplica tudo (roles -> GoTrue -> schema -> migrações -> seed), no MESMO head.
# Como: incrementa data/run/geracao; db.sh apaga o PGDATA e sobe do zero, auth/migra/backend/gw seguem a geração.
# O seed.sql não roda 2x no mesmo banco (ele aborta), então reset = banco novo, nunca "limpar tabelas".
# Leva ~1-2 min (initdb + migrações do GoTrue + schema 300 KB + seed).
#
# Modos:
#   reset.sh [--esperar S] [--forcar]   direto (host como usuário umbrel via SSH/SFTP: RUN=/home/umbrel/umbrel/app-data/
#                                       thainan-testadores-clube/data/run; ou dentro do prep: RUN=/data/run, o padrão)
#   reset.sh --pedido                   pro laço do prep.sh: se data/testers/reset-pedido (escrito pela esteira, que só
#                                       tem a pasta testers gravável) é diferente de run/reset-feito, faz o reset uma vez.
# Recusa com rc 4 se há rodada em curso (data/testers/RODANDO com menos de 3 h), salvo --forcar.
# Saída: rc 0 = pedido feito (e, com --esperar, pub/pronto da geração nova chegou); 3 = tempo esgotado; 4 = rodada em curso.
set -uo pipefail
RUN=${RUN:-/data/run}
TESTERS=${TESTERS:-}
[ -n "$TESTERS" ] || for t in /testers-ro /data/testers "$RUN/../testers"; do [ -d "$t" ] && { TESTERS=$t; break; }; done
ESPERAR=0; FORCAR=0; PEDIDO=0
while [ $# -gt 0 ]; do
  case "$1" in
    --esperar) ESPERAR=${2:?}; shift ;;
    --forcar) FORCAR=1 ;;
    --pedido) PEDIDO=1 ;;
    *) echo "reset: opção desconhecida $1"; exit 2 ;;
  esac; shift
done
[ -s "$RUN/geracao" ] && [ -s "$RUN/atual" ] || { echo "reset: clube local ainda não publicado (sem run/geracao)"; exit 2; }

if [ $PEDIDO = 1 ]; then
  P="$TESTERS/reset-pedido"
  [ -f "$P" ] && [ ! -L "$P" ] || exit 0
  # O testers pode trocar o arquivo por link ou FIFO; não siga nem bloqueie a leitura.
  ID=$(dd if="$P" iflag=nofollow,nonblock,count_bytes count=256 status=none 2>/dev/null) || exit 0
  [[ "$ID" =~ ^[A-Za-z0-9._-]+$ && ${#ID} -lt 256 ]] || exit 0
  [ "$ID" = "$(cat "$RUN/reset-feito" 2>/dev/null)" ] && exit 0
fi
# mesmo lock que o prep (abre_publicacao) e a rodada usam: RODANDO é conferido com o lock na mão (sem corrida)
if [ -f "$RUN/pub/rodada.lock" ]; then
  exec 9<"$RUN/pub/rodada.lock" || { echo "reset: não abri o lock"; exit 4; }
  flock -x -w 60 9 || { echo "reset: lock ocupado"; exit 4; }
fi
if [ $FORCAR = 0 ] && [ -n "$TESTERS" ] && [ -f "$TESTERS/RODANDO" ]; then
  marca=$(stat -c %Y "$TESTERS/RODANDO" 2>/dev/null) || exit 4
  idade=$(( $(date +%s) - marca ))
  [ $idade -lt 10800 ] && { echo "reset: rodada em curso, não zero o banco"; exit 4; }
fi
G=$(( $(cat "$RUN/geracao") + 1 ))
SHA=$(cat "$RUN/atual")
rm -f "$RUN/pub/pronto" "$RUN/pub/ambiente.json"
printf '%s\n' "$G" > "$RUN/geracao.tmp" && mv -f "$RUN/geracao.tmp" "$RUN/geracao" || { echo "reset: não gravei a geração"; exit 1; }
if [ "$PEDIDO" = 1 ]; then printf '%s\n' "$ID" > "$RUN/reset-feito" || exit 1; fi
exec 9<&- 2>/dev/null || true
echo "reset: $SHA geração $G pedida $(date '+%F %T')" | tee -a "$RUN/reset.log"
[ "$ESPERAR" -gt 0 ] 2>/dev/null || exit 0
for i in $(seq 1 $(( ESPERAR / 5 ))); do
  grep -qx "$SHA $G" "$RUN/pub/pronto" 2>/dev/null && { echo "reset: pronto em $(( i * 5 )) s ($(grep -o '"estado":"[a-z]*"' "$RUN/pub/ambiente.json" 2>/dev/null))"; exit 0; }
  sleep 5
done
echo "reset: geração $G não ficou pronta em ${ESPERAR} s (ver run/migra-$G.log)"; exit 3
