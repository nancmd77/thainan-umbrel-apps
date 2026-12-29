#!/usr/bin/env bash
# e2e do thainan-journal-volatil numa VM DESCARTÁVEL (runner ubuntu do GitHub Actions), como root, com systemd e
# docker reais: sobe o compose do app como está, confere o journald de verdade e desfaz tudo. Nunca rodar no Nonve.
set -euo pipefail
cd "$(dirname "$0")/.."
C=thainan-journal-volatil/docker-compose.yml
D=/etc/systemd/journald.conf.d
F=$D/90-hark-journal-volatil.conf
P=/run/hark-journal-volatil.pendente
dc() { docker compose -p hjv -f "$C" "$@"; }
logs() { dc logs --no-color journal 2>/dev/null; }
cid() { dc ps -aq journal; }
jpid() { systemctl show -p MainPID --value systemd-journald; }
estado() {
  local l; l=$(for f in /proc/"$(jpid)"/fd/*; do readlink "$f"; done 2>/dev/null)
  if grep -q '^/run/log/journal/.*/system\.journal$' <<<"$l"; then echo volatil
  elif grep -q '^/var/log/journal/.*/system\.journal$' <<<"$l"; then echo persistente
  else echo desconhecido; fi
}
falha() { echo "FALHOU ($cen): $*"; dc logs --no-color journal 2>/dev/null | tail -40; exit 1; }
espera_log() { for _ in $(seq 90); do grep -q "$1" <<<"$(logs)" && return 0; sleep 1; done; return 1; }
arquivos_journal() { find /var/log/journal -name '*.journal*' | wc -l; }

cen="pré-condição"
[ -d /var/log/journal ] || falha "runner sem /var/log/journal"
[ "$(estado)" = persistente ] || falha "journald não começou persistente: $(estado)"
[ ! -e "$F" ] || falha "drop-in já existe"
n0=$(arquivos_journal)
dc pull -q

cen="arquivo alheio antes da 1ª partida: erro sem nenhuma alteração"
mkdir -p "$D"; printf '[Journal]\nStorage=persistent\n' > "$F"; chmod 600 "$F"; h=$(sha256sum "$F"); j0=$(jpid)
dc up -d
for _ in $(seq 90); do
  st=$(docker inspect -f '{{.State.Status}} {{.RestartCount}}' "$(cid)")
  [ "$st" = "exited 3" ] && break; sleep 1
done
[ "$st" = "exited 3" ] || falha "esperado exited após 3 tentativas, veio '$st'"
[ "$(sha256sum "$F")" = "$h" ] && [ "$(stat -c %a "$F")" = 600 ] || falha "mexeu no arquivo alheio"
[ "$(jpid)" = "$j0" ] || falha "reiniciou o journald"
[ -z "$(find "$D" -name '.hark-journal-volatil.*')" ] || falha "sobrou temporário"
grep -q "não é do app" <<<"$(logs)" || falha "sem log do erro"
dc down -t 5; rm -f "$F"; rmdir "$D"

cen="partida: drop-in, journald volátil, isolamento"
j0=$(jpid); dc up -d
espera_log "volátil ativo" || falha "não ativou"
[ "$(estado)" = volatil ] || falha "journald $(estado)"
[ "$(jpid)" != "$j0" ] || falha "journald não reiniciou"
[ "$(stat -c '%a %u' "$F")" = "644 0" ] || falha "modo/dono do drop-in"
grep -q "isolamento: nsenter só enxerga lo" <<<"$(logs)" || falha "isolamento"
# prova extra: a rede do container (e do nsenter -m) não é a do host
[ "$(docker exec "$(cid)" nsenter -t 1 -m -- cat /proc/self/net/dev | tail -n +3 | grep -vc '^ *lo:')" = 0 ] || falha "nsenter -m vê interfaces do host"
[ "$(tail -n +3 /proc/net/dev | grep -vc '^ *lo:')" -gt 0 ] || falha "controle: host sem interface além de lo?"
logger -t hjv-e2e "mensagem no modo volátil"

cen="parada (SIGTERM): remove, reinicia, flush, persistente"
dc stop -t 120
[ "$(docker inspect -f '{{.State.ExitCode}}' "$(cid)")" = 0 ] || falha "exit code da parada"
grep -q "parada ok" <<<"$(logs)" || falha "sem 'parada ok'"
[ ! -e "$F" ] && [ ! -d "$D" ] && [ ! -e "$P" ] || falha "sobrou drop-in, pasta ou pendente"
[ "$(estado)" = persistente ] || falha "journald $(estado)"
grep -q "mensagem no modo volátil" <<<"$(journalctl -t hjv-e2e --no-pager)" || falha "flush não levou a mensagem para o disco"

cen="idempotência: parada forçada e nova partida sem restart"
dc start; espera_log "volátil ativo" || falha "não ativou"
docker kill -s KILL "$(cid)" >/dev/null; sleep 1; j1=$(jpid)
[ -e "$F" ] && [ "$(estado)" = volatil ] || falha "pré-condição da parada forçada"
dc start; for _ in $(seq 60); do [ "$(grep -c 'volátil ativo' <<<"$(logs)")" -ge 3 ] && break; sleep 1; done
grep -q "drop-in já igual" <<<"$(logs)" || falha "não reconheceu o drop-in"
[ "$(jpid)" = "$j1" ] || falha "reiniciou sem precisar"

cen="hook post-uninstall depois de parada forçada"
docker kill -s KILL "$(cid)" >/dev/null; sleep 1
bash thainan-journal-volatil/hooks/post-uninstall || falha "hook saiu com erro"
[ ! -e "$F" ] && [ "$(estado)" = persistente ] || falha "hook não recuperou"
dc down -t 5

cen="journal persistente antigo intacto"
[ "$(arquivos_journal)" -ge "$n0" ] || falha "arquivos de /var/log/journal sumiram ($n0 -> $(arquivos_journal))"
echo "OK: e2e na VM descartável"
