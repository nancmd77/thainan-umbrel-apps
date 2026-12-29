#!/usr/bin/env bash
# Testes do thainan-journal-volatil SEM host real: o script do compose roda sem o nsenter, num namespace próprio
# (mount + rede, só lo) com tmpfs em /etc/systemd, /run e /var/log, e um systemd-journald falso (processo que segura
# o system.journal em /run/log/journal ou /var/log/journal conforme os drop-ins). O teste em VM real é o job e2e do
# workflow thainan-journal-volatil-testes.yml. Uso: bash scripts/test-journal-volatil.sh
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
mkdir -p "$T/bin"
python3 - "$ROOT/thainan-journal-volatil/docker-compose.yml" "$T/run.sh" <<'PY'
import sys, yaml
c = yaml.safe_load(open(sys.argv[1]))['services']['journal']['command'][0].replace('$$', '$')
assert 'nsenter -t 1 -m -- "$@"' in c, 'nsenter deve entrar só no mount namespace'
c = c.replace('timeout "$t" nsenter -t 1 -m -- "$@"', 'timeout "$t" "$@"').replace('sleep 3600', 'sleep 1')
c = c.replace('TC=5', 'TC=2').replace('TL=25', 'TL=3')
open(sys.argv[2], 'w').write(c)
PY
cp "$ROOT/thainan-journal-volatil/hooks/post-uninstall" "$T/hook"
sed -i 's/timeout 25 /timeout 3 /g' "$T/hook"
cat > "$T/bin/systemctl" <<'EOF'
#!/bin/bash
echo "systemctl $*" >> "$T/calls"
case "$1" in
  show) cat /run/fakej.pid 2>/dev/null || echo 0 ;;
  restart)
    [ -e "$T/falha-restart" ] && exit 1
    [ -e "$T/lento" ] && sleep "$(cat "$T/lento")"
    [ -e "$T/lento-1" ] && { rm -f "$T/lento-1"; sleep 2; }
    [ -s /run/fakej.pid ] && kill "$(cat /run/fakej.pid)" 2>/dev/null
    if grep -qs '^Storage=volatile' /etc/systemd/journald.conf.d/*.conf; then j=/run/log/journal/m; else j=/var/log/journal/m; fi
    mkdir -p "$j"
    setsid bash -c 'exec 3>>"$1"; exec sleep 100000' _ "$j/system.journal" </dev/null >/dev/null 2>&1 &
    echo $! > /run/fakej.pid ;;
esac
EOF
cat > "$T/bin/journalctl" <<'EOF'
#!/bin/sh
echo "journalctl $*" >> "$T/calls"
[ -e "$T/falha-flush" ] && exit 1
exit 0
EOF
chmod +x "$T/bin/"*
# shellcheck disable=SC2016 # o bloco expande dentro do namespace
unshare -r -m -n env T="$T" PATH="$T/bin:$PATH" bash -uo pipefail -c '
mount -t tmpfs t /run; mount -t tmpfs t /etc/systemd; mount -t tmpfs t /var/log; mkdir -p /run/log /var/log/journal
D=/etc/systemd/journald.conf.d; F=$D/90-hark-journal-volatil.conf; P=/run/hark-journal-volatil.pendente
n=0
falha() { kill "$(cat /run/fakej.pid)" 2>/dev/null; echo "FALHOU ($cen): $*"; echo "--- saída"; cat "$T/o" 2>/dev/null; echo "--- chamadas"; cat "$T/calls" 2>/dev/null; exit 1; }
estado() { p=$(cat /run/fakej.pid); l=$(for f in /proc/$p/fd/*; do readlink "$f"; done 2>/dev/null); case "$l" in *"/run/log/journal/"*) echo volatil ;; *) echo persistente ;; esac; }
reset() { cen=$1; n=$((n+1)); rm -f "$T"/falha-* "$T"/lento* "$P"; rm -rf "$D"; : > "$T/calls"; systemctl restart systemd-journald; : > "$T/calls"; }
partir() { sh "$T/run.sh" > "$T/o" 2>&1 & pid=$!; for _ in $(seq 50); do grep -q "volátil ativo\|ERRO" "$T/o" 2>/dev/null && break; sleep 0.1; done; }
parar() { kill -TERM "$pid"; wait "$pid"; rc=$?; }

reset "arquivo alheio antes da 1ª partida"
mkdir -p "$D"; printf "[Journal]\nStorage=persistent\n" > "$F"; chmod 600 "$F"; antes=$(sha256sum "$F"); j0=$(cat /run/fakej.pid)
sh "$T/run.sh" > "$T/o" 2>&1; rc=$?
[ $rc != 0 ] || falha "devia sair com erro"
[ "$(sha256sum "$F")" = "$antes" ] && [ "$(stat -c %a "$F")" = 600 ] || falha "mexeu no arquivo alheio"
grep -q restart "$T/calls" && falha "reiniciou o journald"; [ "$(cat /run/fakej.pid)" = "$j0" ] || falha "journald mudou"
[ -z "$(ls -A "$D" | grep -v 90-hark)" ] || falha "sobrou temporário"

reset "symlink alheio"
mkdir -p "$D"; ln -s /dev/null "$F"; sh "$T/run.sh" > "$T/o" 2>&1; rc=$?
[ $rc != 0 ] && [ -L "$F" ] && [ "$(readlink "$F")" = /dev/null ] || falha "symlink"
grep -q restart "$T/calls" && falha "reiniciou o journald"

reset "partida e parada normais"
partir; [ "$(estado)" = volatil ] || falha "não ficou volátil"
[ "$(head -n1 "$F")" = "# hark-journal-volatil: gerado pelo app thainan-journal-volatil do Umbrel; removido quando o app para." ] || falha "marca"
[ "$(stat -c %a "$F")" = 644 ] || falha "modo"; [ "$(grep -c "restart" "$T/calls")" = 1 ] || falha "1 restart na partida"
grep -q "isolamento: nsenter só enxerga lo" "$T/o" || falha "isolamento"
parar; [ $rc = 0 ] && [ ! -e "$F" ] && [ ! -d "$D" ] && [ "$(estado)" = persistente ] && [ ! -e "$P" ] || falha "parada rc=$rc"
grep -q "journalctl --flush" "$T/calls" || falha "flush"

reset "idempotente (parada forçada e nova partida)"
partir; kill -9 "$pid"; wait "$pid" 2>/dev/null; : > "$T/calls"; partir
grep -q "drop-in já igual" "$T/o" || falha "não viu o arquivo igual"; grep -q restart "$T/calls" && falha "reiniciou sem precisar"
parar; [ $rc = 0 ] || falha "parada"

reset "parada não apaga arquivo alheio"
partir; printf "[Journal]\nStorage=volatile\n" > "$F"; parar
[ $rc = 0 ] && [ -e "$F" ] && grep -q "não é do app" "$T/o" || falha "apagou ou errou (rc=$rc)"

reset "falha de restart na parada"
partir; touch "$T/falha-restart"; parar
[ $rc != 0 ] && [ -e "$P" ] && grep -q "recuperação pendente" "$T/o" || falha "rc=$rc ou sem pendente"

reset "falha de flush na parada"
partir; touch "$T/falha-flush"; parar
[ $rc != 0 ] && [ -e "$P" ] || falha "rc=$rc ou sem pendente"

reset "timeout do restart na parada"
partir; echo 10 > "$T/lento"; t0=$(date +%s); parar; dt=$(( $(date +%s) - t0 ))
[ $rc != 0 ] && [ -e "$P" ] && [ $dt -lt 12 ] || falha "rc=$rc dt=$dt"

reset "SIGTERM durante a partida"
touch "$T/lento-1"; sh "$T/run.sh" > "$T/o" 2>&1 & pid=$!; sleep 0.7; parar
[ $rc = 0 ] && [ ! -e "$F" ] && [ "$(estado)" = persistente ] || falha "rc=$rc"

reset "erro do restart na partida desfaz"
touch "$T/falha-restart"; sh "$T/run.sh" > "$T/o" 2>&1; rc=$?
[ $rc != 0 ] && [ ! -e "$F" ] || falha "não desfez (rc=$rc)"

reset "hook depois de parada forçada"
partir; kill -9 "$pid"; wait "$pid" 2>/dev/null; [ "$(estado)" = volatil ] || falha "pré"
bash "$T/hook" > "$T/o" 2>&1; rc=$?
[ $rc = 0 ] && [ ! -e "$F" ] && [ "$(estado)" = persistente ] || falha "hook rc=$rc"

reset "hook sem drop-in com journald ainda volátil"
partir; kill -9 "$pid"; wait "$pid" 2>/dev/null; rm -f "$F"
bash "$T/hook" > "$T/o" 2>&1; rc=$?
[ $rc = 0 ] && [ "$(estado)" = persistente ] && grep -q "systemctl restart" "$T/calls" || falha "hook rc=$rc"

reset "hook com recuperação pendente repete e limpa o registro"
echo x > "$P"; bash "$T/hook" > "$T/o" 2>&1; rc=$?
[ $rc = 0 ] && [ ! -e "$P" ] && grep -q "journalctl --flush" "$T/calls" || falha "hook rc=$rc"

reset "hook com falha devolve erro e registra"
partir; kill -9 "$pid"; wait "$pid" 2>/dev/null; touch "$T/falha-restart"
bash "$T/hook" > "$T/o" 2>&1; rc=$?
[ $rc != 0 ] && [ -e "$P" ] || falha "hook rc=$rc"

reset "hook não apaga drop-in alheio"
mkdir -p "$D"; printf "x\n" > "$F"; bash "$T/hook" > "$T/o" 2>&1; rc=$?
[ $rc = 0 ] && [ -e "$F" ] || falha "hook rc=$rc"
kill "$(cat /run/fakej.pid)" 2>/dev/null
echo "OK: $n cenários"
'
