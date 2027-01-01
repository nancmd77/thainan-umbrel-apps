#!/usr/bin/env bash
# Testes do thainan-journal-volatil SEM host real: o script do compose roda sem o nsenter, num namespace próprio
# (mount + rede, só lo) com tmpfs em /etc/systemd, /run e /var/log, e um systemd-journald falso (processo que segura
# o system.journal em /run/log/journal ou /var/log/journal conforme os drop-ins de /etc e /run, último nome vence).
# Se qualquer montagem ou a checagem de tmpfs falhar, aborta ANTES de qualquer cenário. Nunca rodar no Nonve.
# O teste com systemd real é o job e2e-vm (VM descartável do GitHub). Uso: bash scripts/test-journal-volatil.sh
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
mkdir -p "$T/bin"
python3 - "$ROOT/thainan-journal-volatil/docker-compose.yml" "$T/run.sh" <<'PY'
import sys, yaml
c = yaml.safe_load(open(sys.argv[1]))['services']['journal']['command'][0].replace('$$', '$')
assert 'nsenter -t 1 -m -- "$@"' in c, 'nsenter deve entrar só no mount namespace'
c = c.replace('timeout "$t" nsenter -t 1 -m -- "$@"', 'timeout "$t" "$@"').replace('sleep 3600', 'sleep 1')
c = c.replace('TC=3', 'TC=2').replace('TL=20', 'TL=3').replace('sleep 3\n', 'sleep 0.2\n')
c = c.replace('trap parar TERM INT\n', 'trap parar TERM INT\n[ -n "${PAUSA_INICIO:-}" ] && sleep 1\n', 1)
alvo = 'r_inicio=${sonda_inicio%% *}; f_inicio=${sonda_inicio#* }\n'
assert c.count(alvo) == 1
c = c.replace(alvo, 'if [ -n "${PAUSA_APOS_SONDA:-}" ]; then touch "$T/apos-sonda"; sleep 2; fi\n' + alvo)
alvo = 'g=$(geracao)\nif [ "$mudou" = 0 ]'
assert c.count(alvo) == 1
c = c.replace(alvo, '[ -n "${MATAR_ANTES_RESTART:-}" ] && kill -9 $$\n' + alvo)
alvo = '    rem=0; remover || rem=$?'
assert c.count(alvo) == 1
c = c.replace(alvo, '    if [ -n "${TROCAR_NA_RECUSA:-}" ]; then printf "arquivo do admin\\n" > "$F"; fi\n' + alvo)
alvo = 'sondar() {\n'
assert c.count(alvo) == 1
c = c.replace(alvo, alvo + '  [ ! -e "$T/falha-sondagem" ] || return 124\n')
alvo = '  escrita=0\n'
assert c.count(alvo) == 1
c = c.replace(alvo, '  if [ -n "${TROCAR_NA_REGRAVACAO:-}" ]; then printf "arquivo do admin\\n" > "$F"; fi\n' + alvo)
alvo = '      log "desfeito sem reiniciar o journald (ele não tinha mudado)"\n'
assert c.count(alvo) == 1
c = c.replace(alvo, alvo + '      [ -z "${PAUSA_NA_RECUSA:-}" ] || sleep 3\n')
alvo = 'sonda_inicio=$(sondar) || { log'
assert c.count(alvo) == 1
c = c.replace(alvo, 'sonda_inicio=$(if [ -n "${FALHA_SONDA_PARTIDA:-}" ]; then exit 124; fi; sondar) || { log')
open(sys.argv[2], 'w').write(c)
PY
# Exercita a função do compose sem nsenter, antes dos cenários que exigem mount namespace.
awk '/^efetiva\(\) \{/ { copia = 1 } copia { print } copia && /^}/ { exit }' "$T/run.sh" > "$T/efetiva.sh"
cat >> "$T/efetiva.sh" <<'EOF'
H() {
  case "$2" in
    systemd-analyze) printf '%s\n' "$entrada" ;;
    sh) while IFS= read -r linha; do case "$linha" in /*) ;; *) printf '%s\n' "$linha" ;; esac; done ;;
    *) return 1 ;;
  esac
}
caso() {
  entrada=$3
  saida=$(efetiva) || exit 1
  printf 'parser — %s: %s\n' "$1" "$saida"
  [ "$saida" = "$2" ] || { printf 'esperado: %s\n' "$2" >&2; exit 1; }
}
caso 'conflito entre seções' 'volatile 1G' '# /run/systemd/journald.conf.d/90-hark-journal-volatil.conf
[Journal]
Storage=volatile
RuntimeMaxUse=64M
# /etc/systemd/journald.conf.d/99-admin.conf
[Journal]
RuntimeMaxUse=1G
[Outra]
RuntimeMaxUse=64M'
caso 'atribuição antes do cabeçalho' 'auto 64M' '# /etc/systemd/journald.conf
Storage=persistent
  [Journal]
  RuntimeMaxUse = 64M  '
caso 'seção não vaza entre arquivos' 'volatile 64M' '# /run/systemd/journald.conf.d/90-hark-journal-volatil.conf
[Journal]
Storage=volatile
RuntimeMaxUse=64M
# /etc/systemd/journald.conf.d/99-admin.conf
Storage=persistent
RuntimeMaxUse=1G'
caso 'comentário com caminho dentro de [Journal] não é fronteira' 'volatile 1G' '# /run/systemd/journald.conf.d/90-hark-journal-volatil.conf
[Journal]
Storage=volatile
RuntimeMaxUse=64M
# /etc/systemd/journald.conf.d/99-admin.conf
[Journal]
# /etc nota do admin
RuntimeMaxUse=1G'
caso 'comentário com ponto e vírgula' 'volatile 64M' '# /run/systemd/journald.conf.d/90-hark-journal-volatil.conf
[Journal]
Storage=volatile
  ; [Outra]
  ; Storage=persistent
RuntimeMaxUse=64M'
caso 'valores vazios retornam ao padrão' 'auto padrao' '# /run/systemd/journald.conf.d/90-hark-journal-volatil.conf
[Journal]
Storage=volatile
RuntimeMaxUse=64M
# /etc/systemd/journald.conf.d/99-admin.conf
[Journal]
Storage=
RuntimeMaxUse=   '
entrada='# /etc/systemd/journald.conf
[Journal]
# /etc/systemd/journald.conf.d/99-admin.conf
[Journal]
# /etc/systemd/journald.conf
RuntimeMaxUse=1G'
rc=0; efetiva >/dev/null || rc=$?
[ "$rc" = 2 ] || exit 1
printf 'parser — marcador repetido dentro de [Journal]: ambígua (status %s)\n' "$rc"
EOF
sh "$T/efetiva.sh"
awk '/^bytes_de\(\) \{/ { copia = 1 } copia { print } copia && /^}/ { exit }' "$T/run.sh" > "$T/bytes.sh"
cat >> "$T/bytes.sh" <<'EOF'
set -eu
caso() {
  if saida=$(bytes_de "$1"); then
    [ "$saida" = "$2" ] && [ -n "$2" ]
  else
    [ -z "$2" ] && [ -z "$saida" ]
  fi || { printf 'bytes_de <%s>: esperado <%s>, obtido <%s>\n' "$1" "$2" "$saida" >&2; exit 1; }
}
caso 64M 67108864
caso 64.0M 67108864
caso 64.0MiB 67108864
caso 64MB 67108864
caso 1G 1073741824
caso 1.0G 1073741824
caso 65536K 67108864
caso 64.5M 67633152
caso '' ''
caso abc ''
caso 64.00M ''
caso 1.1K ''
printf 'bytes_de — 12 casos ok\n'
EOF
sh "$T/bytes.sh"
cp "$ROOT/thainan-journal-volatil/hooks/post-uninstall" "$T/hook"
sed -i 's/timeout 25 /timeout 3 /g; s/^  sleep 3$/  sleep 0.2/' "$T/hook"
cat > "$T/bin/systemctl" <<'EOF'
#!/bin/bash
echo "systemctl $*" >> "$T/calls"
case "$1" in
  show) case "$3" in InvocationID) cat /run/fakej.inv 2>/dev/null ;; *) cat /run/fakej.pid 2>/dev/null || echo 0 ;; esac ;;
  restart)
    [ -e "$T/falha-restart" ] && exit 1
    [ -e "$T/falha-restart-1" ] && { rm -f "$T/falha-restart-1"; exit 1; }
    [ -e "$T/lento" ] && sleep "$(cat "$T/lento")"
    [ -e "$T/lento-1" ] && { rm -f "$T/lento-1"; sleep 2; }
    [ -s /run/fakej.pid ] && kill "$(cat /run/fakej.pid)" 2>/dev/null
    st=auto; mx=padrao
    for f in $(for g in /etc/systemd/journald.conf.d/*.conf /run/systemd/journald.conf.d/*.conf; do [ -e "$g" ] && echo "$(basename "$g") $g"; done | sort | cut -d" " -f2); do
      while IFS='=' read -r k v; do
        case "$k" in Storage) st=${v:-auto} ;; RuntimeMaxUse) mx=${v:-padrao} ;; esac
      done < <(awk '
        { sub(/^[[:space:]]+/, ""); sub(/[[:space:]]+$/, "") }
        /^\[/ { journal = ($0 == "[Journal]"); next }
        journal && /^(Storage|RuntimeMaxUse)[[:space:]]*=/ {
          sub(/[[:space:]]*=[[:space:]]*/, "="); print
        }
      ' "$f")
    done
    if [ "$st" = none ]; then
      setsid sleep 100000 </dev/null >/dev/null 2>&1 &
      p=$!
    else
      if [ "$st" = volatile ]; then j=/run/log/journal/m; else j=/var/log/journal/m; fi
      mkdir -p "$j"
      setsid bash -c 'exec 3>>"$1"; exec sleep 100000' _ "$j/system.journal" </dev/null >/dev/null 2>&1 &
      p=$!
      # O restart só termina quando o processo falso já abriu o journal.
      for _ in {1..50}; do [ -e "/proc/$p/fd/3" ] && break; sleep 0.02; done
      [ -e "/proc/$p/fd/3" ] || { kill "$p" 2>/dev/null; exit 1; }
    fi
    [ "$st" != volatile ] || [ ! -e "$T/forca-max" ] || mx=1G
    echo "$st" > /run/fakej.storage
    echo "$p" > /run/fakej.pid; echo "$mx" > /run/fakej.max; od -An -N8 -tx8 /dev/urandom | tr -d " " > /run/fakej.inv ;;
esac
EOF
cat > "$T/bin/rm" <<'EOF'
#!/bin/bash
if [ -e "$T/falha-rm" ]; then for a in "$@"; do [ "$a" = /run/systemd/journald.conf.d/90-hark-journal-volatil.conf ] && exit 1; done; fi
if [ "$#" = 3 ] && [ "$2" = -- ] && [ "$3" = /run/hark-journal-volatil.responsavel ]; then
  [ ! -e "$T/falha-rm-marcador" ] || exit 1
  [ ! -e "$T/falha-rm-silenciosa" ] || exit 0
fi
exec /bin/rm "$@"
EOF
cat > "$T/bin/ln" <<'EOF'
#!/bin/sh
if [ -n "${R_SURGIU:-}" ] && [ "$4" = /run/hark-journal-volatil.responsavel ]; then
  (umask 077; printf 'anterior=persistente\n' > "$4") || exit 1
fi
exec /bin/ln "$@"
EOF
cat > "$T/bin/stat" <<'EOF'
#!/bin/sh
if [ -e "$T/falha-stat-bloqueio" ]; then
  for arg do
    [ "$arg" != /run/hark-journal-volatil.bloqueado ] || { printf '%s\n' 'stat: Permission denied' >&2; exit 1; }
  done
fi
if [ -e "$T/falha-stat" ]; then
  for arg do
    case "$arg" in /run/hark-journal-volatil.responsavel|*/90-hark-journal-volatil.conf)
      printf '%s\n' 'stat: Permission denied' >&2; exit 1 ;;
    esac
  done
fi
exec /usr/bin/stat "$@"
EOF
cat > "$T/bin/systemd-analyze" <<'EOF'
#!/bin/bash
# cat-config falso: emite o marcador de cada arquivo e seu conteúdo integral, inclusive outras seções.
# Drop-ins de /etc e /run são ordenados pelo nome.
[ "$1 $2" = "cat-config systemd/journald.conf" ] || exit 1
[ -e "$T/falha-analyze" ] && exit 1
for f in $(for g in /etc/systemd/journald.conf.d/*.conf /run/systemd/journald.conf.d/*.conf; do [ -e "$g" ] && echo "$(basename "$g") $g"; done | sort | cut -d" " -f2); do
  echo "# $f"; cat "$f"
done
exit 0
EOF
cat > "$T/bin/journalctl" <<'EOF'
#!/bin/sh
echo "journalctl $*" >> "$T/calls"
if [ "$1" = --flush ]; then
  [ ! -e "$T/falha-flush" ]; exit $?
fi
[ "$1" = -b ] && [ "$2" = "_PID=$(cat /run/fakej.pid)" ] && [ "$3 $4" = '-o cat' ] || exit 1
[ "$(cat /run/fakej.storage)" = volatile ] || exit 0
[ ! -e "$T/sem-anuncio" ] || { rm -f "$T/sem-anuncio"; exit 0; }
mx=$(cat /run/fakej.max)
if [ "${FAKE_FORMATO:-255}" != 257 ]; then
  case "$mx" in *[MG]) mx="${mx%?}.0${mx#${mx%?}}" ;; esac
fi
mx=${FAKE_MAX:-$mx}
printf 'Runtime Journal (/run/log/journal/m) is 1.0M, max %s, 0B free.\n' "$mx"
EOF
chmod +x "$T/bin/"*
cat > "$T/isola.sh" <<'EOF'
set -euo pipefail
[ -n "${FALHA_MOUNT:-}" ] && mount -t tmpfs t /nao-existe-hjv
mount -t tmpfs t /run
mount -t tmpfs t /etc/systemd
mount -t tmpfs t /var/log
for d in /run /etc/systemd /var/log; do [ "$(stat -f -c %T "$d")" = tmpfs ] || { echo "ISOLAMENTO FALHOU: $d não é tmpfs"; exit 97; }; done
[ "$(tail -n +3 /proc/net/dev | grep -vc '^ *lo:')" = 0 ] || { echo "ISOLAMENTO FALHOU: rede"; exit 97; }
mkdir -p /run/log /var/log/journal
exec bash "$T/corpo.sh"
EOF
cat > "$T/corpo.sh" <<'EOF'
set -uo pipefail
echo "corpo: cenários começando"
ED=/etc/systemd/journald.conf.d; D=/run/systemd/journald.conf.d; F=$D/90-hark-journal-volatil.conf
R=/run/hark-journal-volatil.responsavel; P=/run/hark-journal-volatil.pendente; B=/run/hark-journal-volatil.bloqueado
n=0
falha() { kill "$(cat /run/fakej.pid)" 2>/dev/null; echo "FALHOU ($cen): $*"; echo "--- saída"; cat "$T/o" 2>/dev/null; echo "--- chamadas"; cat "$T/calls" 2>/dev/null; exit 1; }
estado() { p=$(cat /run/fakej.pid); l=$(for f in /proc/$p/fd/*; do readlink "$f"; done 2>/dev/null); case "$l" in *"/run/log/journal/"*) echo volatil ;; *) echo persistente ;; esac; }
reset() { cen=$1; n=$((n+1)); rm -rf "$T"/falha-* "$T"/lento* "$T/apos-sonda" "$P" "$R" "$B" "$D" "$ED" /run/systemd/journal/flushed /run/hark-journal-volatil.aplicado; systemctl restart systemd-journald; : > "$T/calls"; }
partir() { sh "$T/run.sh" > "$T/o" 2>&1 & pid=$!; for _ in $(seq 50); do grep -q "volátil ativo\|ERRO" "$T/o" 2>/dev/null && break; sleep 0.1; done; }
parar() { kill -TERM "$pid"; wait "$pid"; rc=$?; }
forcar() { kill -9 "$pid"; wait "$pid" 2>/dev/null; }
sem_restart() { ! grep -q "systemctl restart" "$T/calls"; }
sem_rastro() { [ ! -e "$F" ] && [ ! -e "$R" ] && [ ! -e "$P" ] && [ ! -e /run/hark-journal-volatil.aplicado ]; }

reset "arquivo alheio antes da 1ª partida: erro sem nenhuma alteração"
mkdir -p "$D"; printf "[Journal]\nStorage=persistent\n" > "$F"; chmod 600 "$F"; h=$(sha256sum "$F"); j0=$(cat /run/fakej.pid)
sh "$T/run.sh" > "$T/o" 2>&1; rc=$?
[ $rc != 0 ] && [ "$(sha256sum "$F")" = "$h" ] && [ "$(stat -c %a "$F")" = 600 ] || falha "mexeu (rc=$rc)"
sem_restart && [ "$(cat /run/fakej.pid)" = "$j0" ] && [ ! -e "$R" ] || falha "reiniciou ou registrou responsabilidade"
[ -z "$(ls -A "$D" | grep -v 90-hark)" ] || falha "sobrou temporário"

reset "symlink alheio"
mkdir -p "$D"; ln -s /dev/null "$F"; sh "$T/run.sh" > "$T/o" 2>&1; rc=$?
[ $rc != 0 ] && [ -L "$F" ] && [ "$(readlink "$F")" = /dev/null ] && sem_restart && [ ! -e "$R" ] || falha "symlink"

reset "instalação recusada seguida de desinstalação (hook não toca no journald)"
mkdir -p "$D"; printf "x\n" > "$F"; sh "$T/run.sh" > "$T/o" 2>&1; bash "$T/hook" > "$T/o" 2>&1; rc=$?
[ $rc = 0 ] && [ -e "$F" ] && sem_restart || falha "hook rc=$rc"

reset "partida e parada normais (apaga bloqueio na limpeza)"
partir; printf 'bloqueio de teste\n' > "$B"; [ "$(estado)" = volatil ] || falha "não ficou volátil"
[ "$(head -n1 "$F")" = "# hark-journal-volatil: gerado pelo app thainan-journal-volatil do Umbrel; removido quando o app para." ] || falha "marca"
[ "$(stat -c %a "$F")" = 644 ] && [ "$(cat "$R")" = "anterior=persistente" ] || falha "modo ou responsabilidade"
[ "$(grep -c "systemctl restart" "$T/calls")" = 1 ] && grep -q "isolamento: nsenter só enxerga lo" "$T/o" || falha "restart/isolamento"
parar; [ $rc = 0 ] && [ ! -e "$F" ] && [ ! -d "$D" ] && [ "$(estado)" = persistente ] && [ ! -e "$P" ] && [ ! -e "$R" ] || falha "parada rc=$rc"
grep -q "journalctl --flush" "$T/calls" && [ ! -e "$B" ] || falha "flush ou bloqueio"

reset "idempotente (parada forçada e nova partida)"
partir; forcar; : > "$T/calls"; partir
grep -q "drop-in já igual" "$T/o" && sem_restart || falha "reiniciou sem precisar"
parar; [ $rc = 0 ] || falha "parada"

reset "SIGTERM antes da 1ª escrita: nada feito, nada desfeito"
PAUSA_INICIO=1 sh "$T/run.sh" > "$T/o" 2>&1 & pid=$!; sleep 0.3; parar
[ $rc = 0 ] && [ ! -e "$F" ] && [ ! -e "$R" ] && sem_restart && grep -q "nada do app para desfazer" "$T/o" || falha "rc=$rc"

reset "SIGTERM antes da 1ª escrita com timeout na sondagem da parada: sem pendência"
PAUSA_APOS_SONDA=1 sh "$T/run.sh" > "$T/o" 2>&1 & pid=$!
for _ in $(seq 50); do [ ! -e "$T/apos-sonda" ] || break; sleep 0.02; done
[ -e "$T/apos-sonda" ] || falha "não chegou à pausa"
touch "$T/falha-sondagem"; parar
[ "$rc" != 0 ] && sem_rastro && sem_restart && [ ! -e "$B" ] &&
  grep -q 'sondagem falhou: 124); esta execução não alterou nada; sem pendência' "$T/o" && ! grep -q 'parada ok' "$T/o" || falha "rc=$rc"

reset "SIGTERM durante a partida"
touch "$T/lento-1"; sh "$T/run.sh" > "$T/o" 2>&1 & pid=$!; sleep 0.7; parar
[ $rc = 0 ] && [ ! -e "$F" ] && [ "$(estado)" = persistente ] && [ ! -e "$R" ] || falha "rc=$rc"

reset "parada não apaga arquivo alheio e não cria pendente"
partir; printf "[Journal]\nStorage=volatile\n" > "$F"; parar
[ $rc = 0 ] && [ -e "$F" ] && [ ! -e "$P" ] && grep -q "não é do app" "$T/o" || falha "rc=$rc"

reset "outro drop-in legitimamente volátil continua valendo"
mkdir -p "$ED"; printf "[Journal]\nStorage=volatile\n" > "$ED/50-admin.conf"; systemctl restart systemd-journald; : > "$T/calls"
partir; [ "$(cat "$R")" = "anterior=volatil" ] || falha "anterior"
parar; [ $rc = 0 ] && [ "$(estado)" = volatil ] && [ -e "$ED/50-admin.conf" ] && [ ! -e "$P" ] || falha "rc=$rc"

reset "drop-in alheio com prioridade mudando Storage: desiste sem reiniciar"
mkdir -p "$ED"; printf "[Journal]\nStorage=persistent\n" > "$ED/99-admin.conf"
sh "$T/run.sh" > "$T/o" 2>&1; rc=$?
[ $rc != 0 ] && [ ! -e "$F" ] && [ ! -e "$R" ] && [ "$(estado)" = persistente ] && [ -e "$ED/99-admin.conf" ] && sem_restart || falha "rc=$rc"

reset "modo atual não reconhecido (Storage=none): recusa sem alterar nada"
mkdir -p "$ED"; printf "[Journal]\nStorage=none\n" > "$ED/50-admin.conf"; systemctl restart systemd-journald; j0=$(cat /run/fakej.pid); : > "$T/calls"
sh "$T/run.sh" > "$T/o" 2>&1; rc=$?
[ $rc != 0 ] && [ ! -e "$F" ] && [ ! -e "$R" ] && sem_restart && [ "$(cat /run/fakej.pid)" = "$j0" ] && grep -q "não reconhecido" "$T/o" || falha "rc=$rc"

reset "registro de responsabilidade inválido: não segue"
printf "anterior=desconhecido\n" > "$R"; sh "$T/run.sh" > "$T/o" 2>&1; rc=$?
[ $rc != 0 ] && [ ! -e "$F" ] && sem_restart || falha "rc=$rc"

reset "drop-in do admin com prioridade mudando só RuntimeMaxUse: desiste sem reiniciar"
mkdir -p "$ED"; printf "[Journal]\nRuntimeMaxUse=1G\n" > "$ED/99-admin.conf"; j0=$(cat /run/fakej.pid)
sh "$T/run.sh" > "$T/o" 2>&1; rc=$?
[ $rc != 0 ] && [ ! -e "$F" ] && [ ! -e "$R" ] && sem_restart && [ "$(cat /run/fakej.pid)" = "$j0" ] && [ -e "$ED/99-admin.conf" ] && grep -q "configuração efetiva" "$T/o" || falha "rc=$rc"

reset "RuntimeMaxUse=64M em [Outra] não mascara 1G em [Journal]: recusa sem reiniciar"
mkdir -p "$ED"; printf '[Journal]\nRuntimeMaxUse=1G\n[Outra]\nRuntimeMaxUse=64M\n' > "$ED/99-admin.conf"
systemctl restart systemd-journald; j0=$(cat /run/fakej.pid); : > "$T/calls"
[ "$(cat /run/fakej.max)" = 1G ] || falha "mock não respeitou [Journal]"
sh "$T/run.sh" > "$T/o" 2>&1; rc=$?
[ "$rc" != 0 ] && [ ! -e "$F" ] && [ ! -e "$R" ] && [ ! -e "$P" ] && [ ! -e /run/hark-journal-volatil.aplicado ] && sem_restart && [ "$(cat /run/fakej.pid)" = "$j0" ] && [ -e "$ED/99-admin.conf" ] && grep -q "ERRO: configuração efetiva do journald é 'volatile 1G'" "$T/o" || falha "rc=$rc"

reset "Storage=persistent em [Outra] não impede a ativação"
mkdir -p "$ED"; printf '[Outra]\nStorage=persistent\n' > "$ED/99-admin.conf"
partir
[ "$(estado)" = volatil ] && [ "$(cat /run/fakej.max)" = 64M ] && grep -q "volátil ativo" "$T/o" || falha "não ativou"
parar; [ "$rc" = 0 ] && [ "$(estado)" = persistente ] && [ -e "$ED/99-admin.conf" ] || falha "parada rc=$rc"

reset "comentário que imita marcador inexistente: recusa sem reiniciar"
mkdir -p "$ED"; printf '[Journal]\n# /etc/systemd/journald.conf\nRuntimeMaxUse=1G\n' > "$ED/99-admin.conf"
j0=$(cat /run/fakej.pid)
sh "$T/run.sh" > "$T/o" 2>&1; rc=$?
[ "$rc" != 0 ] && sem_rastro && sem_restart && [ "$(cat /run/fakej.pid)" = "$j0" ] && grep -q 'ERRO: configuração do journald ambígua' "$T/o" || falha "rc=$rc"

reset "limite carregado diverge do arquivo: recusa e restaura o journald"
touch "$T/forca-max"
sh "$T/run.sh" > "$T/o" 2>&1; rc=$?
rm -f "$T/forca-max"
[ "$rc" = 0 ] && sem_rastro && [ -f "$B" ] && [ "$(estado)" = persistente ] && [ "$(grep -c 'systemctl restart' "$T/calls")" = 2 ] && grep -q "ERRO: limite carregado pelo journald: '1.0G'" "$T/o" || falha "rc=$rc"

reset "formato 257: max 64M confirma na ativação e na mesma geração"
FAKE_FORMATO=257 partir
[ "$(estado)" = volatil ] && grep -Fq 'limite 64 MiB confirmado pelo journald em execução (anúncio: 64M)' "$T/o" || falha "não ativou"
forcar; : > "$T/calls"
FAKE_FORMATO=257 partir
sem_restart && grep -Fq 'limite 64 MiB confirmado pelo journald em execução (anúncio: 64M)' "$T/o" || falha "não reconfirmou"
parar; [ "$rc" = 0 ] && sem_rastro && [ "$(estado)" = persistente ] || falha "parada rc=$rc"

for max in 1G 64.5M '?'; do
  reset "formato 257: max $max recusa e restaura o journald"
  FAKE_FORMATO=257 FAKE_MAX="$max" sh "$T/run.sh" > "$T/o" 2>&1; rc=$?
  [ "$rc" = 0 ] && sem_rastro && [ "$(estado)" = persistente ] && [ "$(grep -c 'systemctl restart' "$T/calls")" = 2 ] && grep -Fq "ERRO: limite carregado pelo journald: '$max' (esperado 64M (64 MiB))" "$T/o" || falha "rc=$rc"
  grep -Eq '^[0-9-]+ [0-9:]+ UTC limite carregado não confirmado$' "$B" || falha "sem bloqueio datado"
  if [ "$max" = 1G ]; then
    : > "$T/calls"
    sh "$T/run.sh" > "$T/o" 2>&1; rc=$?
    [ "$rc" = 0 ] && [ ! -s "$T/calls" ] && sem_rastro &&
      grep -Fq "ERRO: tentativa anterior falhou neste boot ($(cat "$B")); não reinicio o journald de novo. Para tentar outra vez: apague $B ou reinicie o Nonve" "$T/o" || falha "partida bloqueada rc=$rc"
    rm -f "$B"; FAKE_FORMATO=257 partir
    [ "$(estado)" = volatil ] && [ "$(grep -c 'systemctl restart' "$T/calls")" = 1 ] || falha "não ativou após desbloquear"
    parar; [ "$rc" = 0 ] && sem_rastro && [ "$(estado)" = persistente ] || falha "parada rc=$rc"
  fi
done

reset "falha ao ler o bloqueio: não segue mesmo com o marcador ausente"
touch "$T/falha-stat-bloqueio"
sh "$T/run.sh" > "$T/o" 2>&1; rc=$?
[ "$rc" = 0 ] && [ ! -s "$T/calls" ] && sem_rastro && grep -Fq 'tentativa anterior falhou neste boot (motivo indisponível)' "$T/o" || falha "rc=$rc"

reset "falha na recuperação da ativação deixa pendência e bloqueio"
touch "$T/falha-flush"
FAKE_MAX=1G sh "$T/run.sh" > "$T/o" 2>&1; rc=$?
[ "$rc" = 0 ] && [ -e "$P" ] && [ -f "$B" ] && grep -q 'recuperação pendente registrada' "$T/o" || falha "rc=$rc"
: > "$T/calls"
sh "$T/run.sh" > "$T/o" 2>&1; rc=$?
[ "$rc" = 0 ] && [ -e "$P" ] && [ -f "$B" ] && [ ! -s "$T/calls" ] || falha "partida bloqueada rc=$rc"

reset "mesma geração sem anúncio: reinicia e confirma o novo processo"
partir; forcar; j0=$(cat /run/fakej.pid); : > "$T/calls"; touch "$T/sem-anuncio"
partir
[ "$(cat /run/fakej.pid)" != "$j0" ] && [ "$(grep -c 'systemctl restart' "$T/calls")" = 1 ] && grep -Fq 'limite 64 MiB confirmado pelo journald em execução (anúncio: 64.0M)' "$T/o" || falha "não reconfirmou"
parar; [ "$rc" = 0 ] && sem_rastro || falha "parada rc=$rc"

reset "drop-in trocado por arquivo alheio antes da remoção na recusa"
mkdir -p "$ED"; printf '[Journal]\nRuntimeMaxUse=1G\n' > "$ED/99-admin.conf"
TROCAR_NA_RECUSA=1 sh "$T/run.sh" > "$T/o" 2>&1; rc=$?
[ "$rc" != 0 ] && [ "$(cat "$F")" = 'arquivo do admin' ] && [ ! -e "$R" ] && [ ! -e "$P" ] && [ ! -e /run/hark-journal-volatil.aplicado ] && sem_restart && grep -q 'não é do app; não apago' "$T/o" || falha "rc=$rc"

reset "timeout na sondagem da parada preserva o estado; próxima partida e parada recuperam"
partir; j0=$(cat /run/fakej.pid); : > "$T/calls"; touch "$T/falha-sondagem"
parar
[ "$rc" != 0 ] && [ -e "$R" ] && [ -e "$F" ] && [ -e "$P" ] && [ -e /run/hark-journal-volatil.aplicado ] && [ "$(estado)" = volatil ] && [ "$(cat /run/fakej.pid)" = "$j0" ] && sem_restart || falha "timeout rc=$rc"
grep -q 'não consegui verificar o estado do app no host (sondagem falhou: 124)' "$T/o" && ! grep -Eq 'nada do app para desfazer|parada ok' "$T/o" || falha "log da sondagem"
rm -f "$T/falha-sondagem"
partir; grep -q 'volátil ativo' "$T/o" || falha "não voltou a ativar"
parar
[ "$rc" = 0 ] && sem_rastro && [ "$(estado)" = persistente ] && grep -q 'parada ok' "$T/o" || falha "recuperação rc=$rc"

reset "timeout só na sondagem da nova partida preserva o modo original"
partir; forcar; j0=$(cat /run/fakej.pid); original=$(sha256sum "$R" "$F"); : > "$T/calls"
FALHA_SONDA_PARTIDA=1 sh "$T/run.sh" > "$T/o" 2>&1; rc=$?
[ "$rc" != 0 ] && [ "$(cat "$R")" = anterior=persistente ] && [ "$(sha256sum "$R" "$F")" = "$original" ] && [ ! -e "$P" ] && [ "$(cat /run/fakej.pid)" = "$j0" ] && [ ! -s "$T/calls" ] || falha "partida rc=$rc"
grep -q 'sondagem falhou: 124); nada alterado' "$T/o" || falha "log da sondagem"
partir; grep -q 'volátil ativo' "$T/o" || falha "não voltou a ativar"
parar
[ "$rc" = 0 ] && sem_rastro && [ "$(estado)" = persistente ] && grep -q 'parada ok' "$T/o" || falha "recuperação rc=$rc"

reset "registro publicado por outro escritor entre sondar e criar é preservado"
R_SURGIU=1 partir
[ "$(cat "$R")" = anterior=persistente ] && [ "$(stat -c %a "$R")" = 600 ] && grep -q 'volátil ativo' "$T/o" || falha "não usou o registro existente"
parar
[ "$rc" = 0 ] && sem_rastro && [ "$(estado)" = persistente ] || falha "parada rc=$rc"

reset "falha ao apagar marcador no fim da parada não anuncia sucesso"
partir; touch "$T/falha-rm-marcador"; parar
[ "$rc" != 0 ] && [ -e "$R" ] && [ -e "$P" ] && [ ! -e "$F" ] && [ "$(estado)" = persistente ] && grep -q 'ERRO: não confirmei a remoção' "$T/o" && ! grep -q 'parada ok' "$T/o" || falha "parada rc=$rc"

reset "parada após recusa com ausência confirmada"
mkdir -p "$ED"; printf '[Journal]\nRuntimeMaxUse=1G\n' > "$ED/99-admin.conf"
PAUSA_NA_RECUSA=1 sh "$T/run.sh" > "$T/o" 2>&1 & pid=$!
for _ in $(seq 50); do grep -q 'desfeito sem reiniciar' "$T/o" && break; sleep 0.05; done
grep -q 'desfeito sem reiniciar' "$T/o" || falha "não recusou"
parar
[ "$rc" = 0 ] && sem_rastro && sem_restart && grep -q 'nada do app para desfazer' "$T/o" || falha "parada rc=$rc"

reset "drop-in trocado por arquivo alheio antes da regravação"
mkdir -p "$D"; printf '%s\n' '# hark-journal-volatil: gerado pelo app thainan-journal-volatil do Umbrel; removido quando o app para.' '[Journal]' 'Storage=volatile' 'RuntimeMaxUse=1G' > "$F"
TROCAR_NA_REGRAVACAO=1 sh "$T/run.sh" > "$T/o" 2>&1; rc=$?
[ "$rc" != 0 ] && [ "$(cat "$F")" = 'arquivo do admin' ] && [ ! -e "$R" ] && [ ! -e "$P" ] && [ ! -e /run/hark-journal-volatil.aplicado ] && sem_restart && grep -q 'arquivo alheio no caminho do app; não sobrescrevo' "$T/o" || falha "rc=$rc"

reset "drop-in próprio divergente é regravado"
mkdir -p "$D"; printf '%s\n' '# hark-journal-volatil: gerado pelo app thainan-journal-volatil do Umbrel; removido quando o app para.' '[Journal]' 'Storage=volatile' 'RuntimeMaxUse=1G' > "$F"
partir; grep -q 'RuntimeMaxUse=64M' "$F" && grep -q 'volátil ativo' "$T/o" || falha "não regravou"
parar; [ "$rc" = 0 ] && sem_rastro || falha "parada rc=$rc"

reset "leitura da configuração efetiva falha: desiste sem reiniciar"
touch "$T/falha-analyze"; sh "$T/run.sh" > "$T/o" 2>&1; rc=$?
[ $rc != 0 ] && [ ! -e "$F" ] && [ ! -e "$R" ] && sem_restart || falha "rc=$rc"

reset "falha ao tirar a marca flushed na parada vira erro e pendente"
partir; mkdir -p /run/systemd/journal/flushed/x; parar
[ $rc != 0 ] && [ -e "$P" ] && grep -q "marca flushed" "$T/o" || falha "rc=$rc"
rm -rf /run/systemd/journal/flushed

reset "interrompido entre gravar e reiniciar num host já volátil (1G): a próxima partida reinicia e aplica 64M"
mkdir -p "$ED"; printf "[Journal]\nStorage=volatile\nRuntimeMaxUse=1G\n" > "$ED/50-admin.conf"; systemctl restart systemd-journald; : > "$T/calls"
[ "$(cat /run/fakej.max)" = 1G ] || falha "pré"
MATAR_ANTES_RESTART=1 sh "$T/run.sh" > "$T/o" 2>&1
[ -e "$F" ] && [ -e "$R" ] && sem_restart && [ ! -e /run/hark-journal-volatil.aplicado ] && [ "$(cat /run/fakej.max)" = 1G ] || falha "simulação da interrupção"
partir
grep -q "systemctl restart" "$T/calls" && [ "$(cat /run/fakej.max)" = 64M ] && [ "$(cat /run/hark-journal-volatil.aplicado)" = "$(cat /run/fakej.inv)" ] || falha "não reiniciou para aplicar 64M"
parar; [ $rc = 0 ] && [ "$(estado)" = volatil ] && [ "$(cat /run/fakej.max)" = 1G ] && [ ! -e /run/hark-journal-volatil.aplicado ] || falha "parada rc=$rc"

reset "recusa sem restart com rm do drop-in falhando: mantém registro e marca pendente"
mkdir -p "$ED"; printf "[Journal]\nRuntimeMaxUse=1G\n" > "$ED/99-admin.conf"; touch "$T/falha-rm"
sh "$T/run.sh" > "$T/o" 2>&1; rc=$?
rm -f "$T/falha-rm"
[ $rc != 0 ] && [ -e "$F" ] && [ -e "$R" ] && [ -e "$P" ] && grep -q "não consegui remover" "$T/o" && ! grep -q "desfeito sem reiniciar" "$T/o" && sem_restart || falha "rc=$rc"

reset "falha de restart na parada"
partir; touch "$T/falha-restart"; parar
[ $rc != 0 ] && [ -e "$P" ] && grep -q "recuperação pendente registrada" "$T/o" || falha "rc=$rc"

reset "restart recusado uma vez: reset-failed e 2ª tentativa"
partir; touch "$T/falha-restart-1"; parar
[ $rc = 0 ] && grep -q "systemctl reset-failed systemd-journald" "$T/calls" && [ "$(estado)" = persistente ] && [ ! -e "$P" ] || falha "rc=$rc"

reset "falha de flush na parada"
partir; touch "$T/falha-flush"; parar
[ $rc != 0 ] && [ -e "$P" ] || falha "rc=$rc"

reset "timeout do restart na parada"
partir; echo 10 > "$T/lento"; t0=$(date +%s); parar; dt=$(( $(date +%s) - t0 ))
[ $rc != 0 ] && [ -e "$P" ] && [ $dt -lt 12 ] || falha "rc=$rc dt=$dt"

reset "falha ao registrar a pendente não é declarada como registrada"
partir; touch "$T/falha-restart"; mkdir -p "$P"; parar
[ $rc != 0 ] && grep -q "NÃO consegui registrar" "$T/o" && ! grep -q "pendente registrada" "$T/o" || falha "rc=$rc"

reset "erro do restart na partida desfaz"
touch "$T/falha-restart"; sh "$T/run.sh" > "$T/o" 2>&1; rc=$?
[ "$rc" = 0 ] && [ ! -e "$F" ] && [ -e "$P" ] && grep -q 'restart do journald falhou' "$B" || falha "não desfez (rc=$rc)"

reset "hook depois de parada forçada também remove bloqueio"
partir; forcar; [ "$(estado)" = volatil ] || falha "pré"
printf 'bloqueio de teste\n' > "$B"
bash "$T/hook" > "$T/o" 2>&1; rc=$?
[ "$rc" = 0 ] && sem_rastro && [ ! -e "$B" ] && [ "$(estado)" = persistente ] || falha "hook rc=$rc"

reset "hook com falha de leitura preserva estado e registra pendência"
partir; forcar; : > "$T/calls"; touch "$T/falha-stat"
bash "$T/hook" > "$T/o" 2>&1; rc=$?
[ "$rc" != 0 ] && [ -e "$F" ] && [ -e "$R" ] && [ -e "$P" ] && [ -e /run/hark-journal-volatil.aplicado ] && sem_restart && grep -q 'não consegui verificar o estado do app no host' "$T/o" || falha "hook rc=$rc"
rm -f "$T/falha-stat"
bash "$T/hook" > "$T/o" 2>&1; rc=$?
[ "$rc" = 0 ] && sem_rastro && [ "$(estado)" = persistente ] || falha "recuperação do hook rc=$rc"

reset "hook confere se o marcador saiu mesmo quando rm devolve sucesso"
partir; forcar; touch "$T/falha-rm-silenciosa"
bash "$T/hook" > "$T/o" 2>&1; rc=$?
[ "$rc" != 0 ] && [ -e "$R" ] && [ -e "$P" ] && [ ! -e "$F" ] && [ "$(estado)" = persistente ] && grep -q 'ERRO: não confirmei a remoção' "$T/o" && ! grep -q 'ok: journald' "$T/o" || falha "hook rc=$rc"

reset "hook sem drop-in, com responsabilidade registrada e journald volátil"
partir; forcar; rm -f "$F"
bash "$T/hook" > "$T/o" 2>&1; rc=$?
[ $rc = 0 ] && [ "$(estado)" = persistente ] && grep -q "systemctl restart" "$T/calls" || falha "hook rc=$rc"

reset "hook com recuperação pendente repete e limpa o registro"
echo x > "$P"; bash "$T/hook" > "$T/o" 2>&1; rc=$?
[ $rc = 0 ] && [ ! -e "$P" ] && grep -q "journalctl --flush" "$T/calls" || falha "hook rc=$rc"

reset "hook com falha devolve erro e registra"
partir; forcar; touch "$T/falha-restart"
bash "$T/hook" > "$T/o" 2>&1; rc=$?
[ $rc != 0 ] && [ -e "$P" ] || falha "hook rc=$rc"

reset "hook com apenas o bloqueio: remove sem tocar no journald volátil de outro dono"
mkdir -p "$ED"; printf "[Journal]\nStorage=volatile\n" > "$ED/50-admin.conf"; systemctl restart systemd-journald; : > "$T/calls"
printf 'bloqueio de teste\n' > "$B"
bash "$T/hook" > "$T/o" 2>&1; rc=$?
[ "$rc" = 0 ] && sem_rastro && [ ! -e "$B" ] && sem_restart && [ "$(estado)" = volatil ] || falha "hook rc=$rc"

kill "$(cat /run/fakej.pid)" 2>/dev/null
echo "OK: $n cenários"
EOF
US=(unshare -m -n); [ "$(id -u)" = 0 ] || US=(unshare -r -m -n)
# 1) montagem que falha: aborta antes de qualquer cenário
if out=$(FALHA_MOUNT=1 "${US[@]}" env T="$T" PATH="$T/bin:$PATH" bash "$T/isola.sh" 2>&1); then
  echo "FALHOU: montagem com erro não abortou"; exit 1
fi
if grep -q "corpo: cenários" <<<"$out"; then echo "FALHOU: corpo rodou com montagem falha"; exit 1; fi
echo "ok: montagem falha aborta antes dos cenários"
# 2) cenários
"${US[@]}" env T="$T" PATH="$T/bin:$PATH" bash "$T/isola.sh"
