#!/usr/bin/env bash
# Testa o script do thainan-journal-volatil sem host real: tira o nsenter, põe systemctl/journalctl falsos no PATH e
# roda num mount namespace próprio com tmpfs em /etc/systemd e /run (nada do sistema é tocado).
# Uso: bash scripts/test-journal-volatil.sh   (como root: unshare -m; senão: unshare -r -m)
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
mkdir -p "$T/bin"
python3 - "$ROOT/thainan-journal-volatil/docker-compose.yml" "$T/run.sh" <<'PY'
import sys, yaml
c = yaml.safe_load(open(sys.argv[1]))['services']['journal']['command'][0]
c = c.replace('$$', '$').replace('timeout 60 nsenter -t 1 -m -u -i -n -p -- ', '').replace('sleep 3600', 'sleep 2')
open(sys.argv[2], 'w').write(c)
PY
cat > "$T/bin/systemctl" <<EOF2
#!/bin/sh
echo "systemctl \$*" >> "$T/calls"
if grep -q '^Storage=volatile' /etc/systemd/journald.conf.d/volatile.conf 2>/dev/null; then mkdir -p /run/log/journal/m && touch /run/log/journal/m/system.journal; else rm -rf /run/log/journal/m; fi
EOF2
printf '#!/bin/sh\necho "journalctl $*" >> "%s/calls"\n' "$T" > "$T/bin/journalctl"
chmod +x "$T/bin/"*
US=(unshare -m); [ "$(id -u)" = 0 ] || US=(unshare -r -m)
# shellcheck disable=SC2016 # o bloco roda dentro do namespace, expande lá
"${US[@]}" env T="$T" PATH="$T/bin:$PATH" bash -euo pipefail -c '
mount -t tmpfs t /run; mkdir -p /run/log; mount -t tmpfs t /etc/systemd
F=/etc/systemd/journald.conf.d/volatile.conf
falha() { echo "FALHOU: $*"; cat "$T/o" "$T/calls" 2>/dev/null; exit 1; }
# 1. partida limpa: grava o drop-in e reinicia uma vez
sh "$T/run.sh" > "$T/o" 2>&1 & p=$!; sleep 1
grep -qx "Storage=volatile" "$F" && grep -qx "RuntimeMaxUse=64M" "$F" || falha "drop-in"
[ "$(grep -c "^systemctl restart systemd-journald$" "$T/calls")" = 1 ] || falha "1 restart na partida"
# 2. SIGTERM: remove o drop-in, reinicia e faz flush
kill -TERM $p; wait $p || falha "saída do SIGTERM"
[ ! -e "$F" ] && [ ! -d /etc/systemd/journald.conf.d ] || falha "drop-in ficou"
grep -q "^journalctl --flush$" "$T/calls" || falha "flush"
# 3. idempotente: arquivo igual e volátil ativo (parada sem trap) = sem restart
: > "$T/calls"
sh "$T/run.sh" > "$T/o" 2>&1 & p=$!; sleep 1; kill -9 $p; wait $p 2>/dev/null || true
: > "$T/calls"
sh "$T/run.sh" > "$T/o" 2>&1 & p=$!; sleep 1
grep -q "drop-in já igual" "$T/o" || falha "idempotência"
grep -q restart "$T/calls" && falha "reiniciou sem precisar"
kill -TERM $p; wait $p
# 4. arquivo de outra origem (sem a marca) não é apagado no stop
: > "$T/calls"
sh "$T/run.sh" > "$T/o" 2>&1 & p=$!; sleep 1
printf "[Journal]\nStorage=volatile\n" > "$F"; kill -TERM $p; wait $p
[ -e "$F" ] || falha "apagou drop-in que não é do app"
echo "OK: 4 cenários"
'
