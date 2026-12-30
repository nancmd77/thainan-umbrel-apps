#!/usr/bin/env bash
# e2e do thainan-journal-volatil numa VM DESCARTÁVEL (runner ubuntu do GitHub Actions), como root, com systemd e
# docker reais: sobe o compose do app como está, confere o journald de verdade e desfaz tudo. Nunca rodar no Nonve.
set -euo pipefail
cd "$(dirname "$0")/.."
C=thainan-journal-volatil/docker-compose.yml
HOOK=thainan-journal-volatil/hooks/post-uninstall
D=/run/systemd/journald.conf.d
F=$D/90-hark-journal-volatil.conf
R=/run/hark-journal-volatil.responsavel
P=/run/hark-journal-volatil.pendente
B=/run/hark-journal-volatil.bloqueado
ED=/etc/systemd/journald.conf.d
VJ=/var/log/journal/$(cat /etc/machine-id)
dc() { docker compose -p hjv -f "$C" "$@"; }
logs() { dc logs --no-color journal 2>/dev/null; }
confirmado='limite 64 MiB confirmado pelo journald em execução'
cid() { dc ps -aq journal; }
jpid() { systemctl show -p MainPID --value systemd-journald; }
jinv() { systemctl show -p InvocationID --value systemd-journald; }
# RestartCount conta reinícios, não a partida inicial: on-failure:1 permite duas execuções.
espera_saida() {
  local esperado="exited $1 $2" st=''
  for _ in $(seq 90); do
    st=$(docker inspect -f '{{.State.Status}} {{.State.ExitCode}} {{.RestartCount}}' "$(cid)")
    [ "$st" != "$esperado" ] || return 0
    sleep 1
  done
  falha "esperado '$esperado' (estado, código, reinícios), veio '$st'"
}
estado() {
  local l; l=$(for f in /proc/"$(jpid)"/fd/*; do readlink "$f"; done 2>/dev/null)
  if grep -q '^/run/log/journal/.*/system\.journal$' <<<"$l"; then echo volatil
  elif grep -q '^/var/log/journal/.*/system\.journal$' <<<"$l"; then echo persistente
  else echo desconhecido; fi
}
falha() { echo "FALHOU ($cen): $*"; logs | tail -40; exit 1; }
# espera N ocorrências de um texto no log do container (N = ocorrências de antes + 1), com limite
espera() { local alvo=$(( $(grep -c "$1" <<<"$(logs)" || true) + 1 )); for _ in $(seq 90); do [ "$(grep -c "$1" <<<"$(logs)" || true)" -ge "$alvo" ] && return 0; sleep 1; done; return 1; }
espera_desde() { local alvo=$2; for _ in $(seq 90); do [ "$(grep -c "$1" <<<"$(logs)" || true)" -ge "$alvo" ] && return 0; sleep 1; done; return 1; }
conta() { grep -c "$1" <<<"$(logs)" || true; }
# o e2e reinicia o journald várias vezes em segundos; espaça para não bater no StartLimitBurst do systemd
# (no Nonve o app reinicia uma vez por partida/parada). reset-failed só zera o contador da VM descartável.
respira() { sleep 11; systemctl reset-failed systemd-journald 2>/dev/null || true; }
arquivos_journal() { find /var/log/journal -name '*.journal*' | wc -l; }

cen="pré-condição"
[ -d "$VJ" ] || falha "runner sem $VJ"
[ "$(estado)" = persistente ] || falha "journald não começou persistente: $(estado)"
[ "$(findmnt -n -o FSTYPE /run)" = tmpfs ] || falha "/run não é tmpfs (o drop-in não sumiria no boot)"
[ ! -e "$F" ] && [ ! -e "$R" ] && [ ! -e "$B" ] || falha "rastro de execução anterior"
n0=$(arquivos_journal)
dc pull -q

cen="arquivo alheio antes da 1ª partida: erro sem nenhuma alteração; desinstalação não toca no journald"
mkdir -p "$D"; printf '[Journal]\nStorage=persistent\n' > "$F"; chmod 600 "$F"; h=$(sha256sum "$F"); j0=$(jpid)
dc up -d
espera_saida 1 1
[ "$(sha256sum "$F")" = "$h" ] && [ "$(stat -c %a "$F")" = 600 ] || falha "mexeu no arquivo alheio"
[ "$(jpid)" = "$j0" ] && [ ! -e "$R" ] || falha "reiniciou o journald ou registrou responsabilidade"
[ -z "$(find "$D" -name '.hark-journal-volatil.*')" ] || falha "sobrou temporário"
grep -q "não é do app" <<<"$(logs)" || falha "sem log do erro"
dc down -t 5
bash "$HOOK" || falha "hook saiu com erro"
[ "$(jpid)" = "$j0" ] && [ -e "$F" ] || falha "hook tocou no journald ou no arquivo alheio"
rm -f "$F"; rmdir "$D"

cen="bloqueio de partida no mesmo boot"
# O mock cobre a falha pós-restart. Na VM, simula só o marcador deixado por essa falha.
printf 'falha pós-restart simulada pelo e2e\n' > "$B"
j0=$(jpid); inv0=$(jinv)
[ -n "$inv0" ] || falha "InvocationID vazio antes da partida"
dc up -d
espera_saida 0 0
[ "$(jpid)" = "$j0" ] && [ "$(jinv)" = "$inv0" ] && [ ! -e "$F" ] && [ ! -e "$R" ] && [ ! -e "$P" ] || falha "partida bloqueada mexeu no journald"
grep -Fq 'tentativa anterior falhou neste boot (falha pós-restart simulada pelo e2e); não reinicio o journald de novo' <<<"$(logs)" || falha "sem log do bloqueio"
rm -f "$B"; dc down -t 5

respira
cen="partida: responsabilidade, drop-in em /run, journald volátil, isolamento"
j0=$(jpid); dc up -d
espera_desde "$confirmado" 1 || falha "não confirmou o limite"
[ "$(estado)" = volatil ] && [ "$(jpid)" != "$j0" ] || falha "journald $(estado)"
[ "$(stat -c '%a %u' "$F")" = "644 0" ] && [ "$(cat "$R")" = "anterior=persistente" ] || falha "drop-in ou responsabilidade"
grep -q "isolamento: nsenter só enxerga lo" <<<"$(logs)" || falha "isolamento"
# limite efetivo: o próprio journald anuncia o teto do journal em RAM na partida
grep -q "Runtime Journal .* max 64.0M" <<<"$(journalctl -u systemd-journald --since "-2min" --no-pager 2>/dev/null)" || falha "journald não anunciou max 64.0M"
# prova positiva: o nsenter -m do container lê a própria rede (só lo); o host tem outras interfaces (controle)
rede=$(docker exec "$(cid)" nsenter -t 1 -m -- cat /proc/self/net/dev) || falha "leitura da rede pelo nsenter falhou"
grep -q 'Inter-' <<<"$rede" && [ "$(tail -n +3 <<<"$rede" | grep -vc '^ *lo:' || true)" = 0 ] || falha "nsenter -m vê interfaces do host"
[ "$(tail -n +3 /proc/net/dev | grep -vc '^ *lo:' || true)" -gt 0 ] || falha "controle: host sem interface além de lo?"
marca="hjv-e2e-$(date +%s%N)"; logger -t hjv-e2e "$marca"
sleep 1; grep -q "$marca" <<<"$(journalctl -D /run/log/journal -t hjv-e2e --no-pager 2>/dev/null)" || falha "mensagem não está no journal em /run"
! grep -q "$marca" <<<"$(journalctl -D /var/log/journal -t hjv-e2e --no-pager 2>/dev/null)" || falha "mensagem foi ao disco no modo volátil"

respira
cen="parada (SIGTERM): remove, reinicia, flush, volta ao modo de antes"
dc stop -t 120
[ "$(docker inspect -f '{{.State.ExitCode}}' "$(cid)")" = 0 ] || falha "exit code da parada"
grep -q "parada ok" <<<"$(logs)" || falha "sem 'parada ok'"
[ ! -e "$F" ] && [ ! -d "$D" ] && [ ! -e "$P" ] && [ ! -e "$R" ] || falha "sobrou drop-in, pasta, pendente ou responsabilidade"
[ "$(estado)" = persistente ] || falha "journald $(estado)"
for _ in $(seq 10); do grep -q "$marca" <<<"$(journalctl -D /var/log/journal -t hjv-e2e --no-pager 2>/dev/null)" && break; sleep 1; done
if ! grep -q "$marca" <<<"$(journalctl -D /var/log/journal -t hjv-e2e --no-pager 2>/dev/null)"; then
  echo "diagnóstico: machine-id $(cat /etc/machine-id)"; find /var/log/journal /run/log/journal /run/systemd/journal -maxdepth 2 -printf "%p %s %TT\n" 2>&1 | head -40
  journalctl -t hjv-e2e --no-pager -o short-unix 2>&1 | tail -3; journalctl -D /run/log/journal -t hjv-e2e --no-pager 2>&1 | tail -3
  journalctl -u systemd-journald --no-pager -n 15 2>&1
  falha "flush não levou a mensagem para /var/log/journal"
fi

respira
cen="idempotência: parada forçada e nova partida sem restart"
n0a=$(conta "$confirmado"); dc start; espera_desde "$confirmado" $((n0a + 1)) || falha "não confirmou o limite"
docker kill -s KILL "$(cid)" >/dev/null; sleep 1; j1=$(jpid)
[ -e "$F" ] && [ "$(estado)" = volatil ] || falha "pré-condição da parada forçada"
n=$(conta "drop-in já igual"); n2=$(conta "$confirmado"); dc start
espera_desde "drop-in já igual" $((n + 1)) || falha "não reconheceu o drop-in"
espera_desde "$confirmado" $((n2 + 1)) || falha "não reconfirmou o limite"
[ "$(jpid)" = "$j1" ] || falha "reiniciou sem precisar"

respira
cen="hook post-uninstall depois de parada forçada"
docker kill -s KILL "$(cid)" >/dev/null; sleep 1
bash "$HOOK" || falha "hook saiu com erro"
[ ! -e "$F" ] && [ ! -e "$R" ] && [ "$(estado)" = persistente ] || falha "hook não recuperou"
dc down -t 5

respira
cen="outro drop-in legitimamente volátil continua valendo"
mkdir -p "$ED"; printf '[Journal]\nStorage=volatile\n' > "$ED/50-hjv-e2e-admin.conf"; systemctl restart systemd-journald
[ "$(estado)" = volatil ] || falha "pré: admin volátil"
respira
dc up -d; espera_desde "$confirmado" 1 || falha "não confirmou o limite"
[ "$(cat "$R")" = "anterior=volatil" ] || falha "anterior"
dc stop -t 120
grep -q "parada ok" <<<"$(logs)" && [ "$(estado)" = volatil ] && [ ! -e "$P" ] || falha "não preservou o volátil do admin"
dc down -t 5
bash "$HOOK" || falha "hook"
[ "$(estado)" = volatil ] || falha "hook mexeu no volátil do admin"
respira; rm -f "$ED/50-hjv-e2e-admin.conf"; rm -f /run/systemd/journal/flushed; systemctl restart systemd-journald; journalctl --flush
[ "$(estado)" = persistente ] || falha "runner não voltou ao persistente"

respira
cen="interrompido entre gravar e reiniciar num host já volátil (1G): a partida seguinte reinicia e aplica 64M"
anuncios() { grep -c "Runtime Journal .* max $1" <<<"$(journalctl -u systemd-journald --no-pager 2>/dev/null)" || true; }
mkdir -p "$ED"; printf '[Journal]\nStorage=volatile\nRuntimeMaxUse=1G\n' > "$ED/50-hjv-e2e-admin1g.conf"
a1g=$(anuncios 1.0G); systemctl restart systemd-journald; sleep 1
[ "$(estado)" = volatil ] && [ "$(anuncios 1.0G)" -gt "$a1g" ] || falha "pré: journald volátil com 1G"
respira
# o que o app deixa se morrer depois de gravar e antes do restart: drop-in próprio + responsabilidade, sem 'aplicado'
mkdir -p "$D"
printf '%s\n' "# hark-journal-volatil: gerado pelo app thainan-journal-volatil do Umbrel; removido quando o app para." "[Journal]" "Storage=volatile" "RuntimeMaxUse=64M" > "$F"; chmod 644 "$F"
printf 'anterior=volatil\n' > "$R"; rm -f /run/hark-journal-volatil.aplicado
j0=$(jpid); a64=$(anuncios 64.0M)
dc up -d; espera_desde "$confirmado" 1 || falha "não confirmou o limite"
grep -q "drop-in já igual" <<<"$(logs)" || falha "devia achar o drop-in igual"
! grep -q "sem restart" <<<"$(logs)" || falha "pulou o restart sem a geração aplicada"
[ "$(jpid)" != "$j0" ] && [ "$(anuncios 64.0M)" -gt "$a64" ] || falha "journald não recarregou com max 64.0M"
[ "$(cat /run/hark-journal-volatil.aplicado)" = "$(systemctl show -p InvocationID --value systemd-journald)" ] || falha "geração aplicada não registrada"
respira
a1g=$(anuncios 1.0G); dc stop -t 120
grep -q "parada ok" <<<"$(logs)" && [ "$(estado)" = volatil ] && [ ! -e "$F" ] && [ ! -e "$R" ] || falha "parada"
sleep 1; [ "$(anuncios 1.0G)" -gt "$a1g" ] || falha "não voltou ao 1G do admin"
dc down -t 5
respira; rm -f "$ED/50-hjv-e2e-admin1g.conf"; rm -f /run/systemd/journal/flushed; systemctl restart systemd-journald; journalctl --flush
[ "$(estado)" = persistente ] || falha "runner não voltou ao persistente"

respira
for conflito in limite outra-secao marcador; do
  cen="drop-in do admin com RuntimeMaxUse=1G em [Journal] ($conflito): desiste sem reiniciar"
  admin=$ED/99-hjv-e2e-admin.conf
  mkdir -p "$ED"; printf '[Journal]\n' > "$admin"
  if [ "$conflito" = marcador ]; then printf '# /etc/systemd/journald.conf\n' >> "$admin"; fi
  printf 'RuntimeMaxUse=1G\n' >> "$admin"
  if [ "$conflito" = outra-secao ]; then printf '[Outra]\nRuntimeMaxUse=64M\n' >> "$admin"; fi
  j0=$(jpid)
  dc up -d
  espera_saida 1 1
  if [ "$conflito" = marcador ]; then
    grep -q 'ERRO: configuração do journald ambígua' <<<"$(logs)" || falha "não detectou o marcador ambíguo"
  else
    grep -q "ERRO: configuração efetiva do journald é 'volatile 1G'" <<<"$(logs)" || falha "não detectou o RuntimeMaxUse do admin"
  fi
  [ "$(jpid)" = "$j0" ] && [ ! -e "$F" ] && [ ! -e "$R" ] && [ ! -e "$P" ] && [ ! -e /run/hark-journal-volatil.aplicado ] && [ -e "$admin" ] && [ "$(estado)" = persistente ] || falha "mexeu no journald ou sobrou rastro"
  dc down -t 5; rm -f "$admin"
done

respira
cen="modo atual não reconhecido (Storage=none): recusa sem alterar nada"
mkdir -p "$ED"; printf '[Journal]\nStorage=none\n' > "$ED/50-hjv-e2e-none.conf"; systemctl restart systemd-journald
[ "$(estado)" = desconhecido ] || falha "pré: Storage=none deveria deixar o journald sem system.journal aberto ($(estado))"
respira; j0=$(jpid)
dc up -d
espera_saida 1 1
grep -q "não reconhecido" <<<"$(logs)" || falha "sem log da recusa"
[ "$(jpid)" = "$j0" ] && [ ! -e "$F" ] && [ ! -e "$R" ] || falha "mexeu no journald ou sobrou rastro"
dc down -t 5
bash "$HOOK" || falha "hook"
[ "$(jpid)" = "$j0" ] || falha "hook reiniciou o journald sem rastro do app"
respira; rm -f "$ED/50-hjv-e2e-none.conf"; rm -f /run/systemd/journal/flushed; systemctl restart systemd-journald; journalctl --flush
[ "$(estado)" = persistente ] || falha "runner não voltou ao persistente"

cen="journal persistente antigo intacto"
[ "$(arquivos_journal)" -ge "$n0" ] || falha "arquivos de /var/log/journal sumiram ($n0 -> $(arquivos_journal))"
echo "OK: e2e na VM descartável"
