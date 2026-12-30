#!/usr/bin/env bash
# Testes do serviço desk do thainan-cliproxyapi. Uso: test-cliproxyapi-desk.sh <imagem-desk> <imagem-cpa-oficial> <pasta>
# Monta como no Umbrel: desk e CPA em contêineres separados (sem IPC compartilhado), socket X numa pasta comum,
# runtime em volume (rw no desk, ro no CPA). O navegador roda na imagem OFICIAL do CPA com o wrapper camoufox-hark.
set -euo pipefail
DESK="$1"; CPA="$2"; W="$3"
A="$W/artefatos"; SENHA="senha-de-teste-ci1"
mkdir -p "$W/rt" "$W/info" "$A"
# pasta própria do teste para o socket (não mexe no /tmp/.X11-unix do runner)
X11=$(mktemp -d "$W/x11.XXXXXX"); chmod 1777 "$X11"
falha() { echo "::error::$*"; docker logs desk > "$A/desk.log" 2>&1 || true; docker logs cpa-navegador > "$A/navegador.log" 2>&1 || true; exit 1; }
limpar() { docker rm -f desk cpa-navegador >/dev/null 2>&1 || true; }
trap limpar EXIT

echo "== 1. desk sobe, exporta o runtime e cria o socket :99"
docker run -d --name desk --memory 512m -e SENHA_NOVNC="$SENHA" -e TZ=America/Sao_Paulo \
  -p 127.0.0.1:8318:6080 -v "$X11:/tmp/.X11-unix" -v "$W/rt:/opt/rt" -v "$W/info:/info" "$DESK" >/dev/null
t0=$(date +%s)
until sudo test -f "$W/rt/atual/.completo" && [ -S "$X11/X99" ]; do
  [ $(( $(date +%s) - t0 )) -gt 900 ] && falha "desk não ficou pronto em 15 min"
  docker inspect -f '{{.State.Running}}' desk | grep -q true || falha "desk caiu"
  sleep 3
done
echo "pronto em $(( $(date +%s) - t0 )) s; runtime: $(sudo readlink "$W/rt/atual") ($(sudo du -sh "$W/rt" | cut -f1))"
sudo test "$(sudo stat -c '%u %a' "$W/info/senha-novnc.txt")" = "1000 600" || falha "senha-novnc.txt sem dono 1000/modo 600"
docker logs desk 2>&1 | grep -q "$SENHA" && falha "a senha apareceu no log do desk"
ss -ltn | grep -q ':5900 ' && falha "x11vnc exposto fora do contêiner"

echo "== 2. ldd dentro da imagem oficial do CPA (wrapper --hark-verifica)"
docker run --rm -v "$W/rt:/opt/rt:ro" --entrypoint /opt/rt/atual/camoufox/camoufox-hark "$CPA" --hark-verifica \
  | tee "$A/ldd.txt" || falha "faltam libs para o Camoufox na imagem do CPA"
docker run --rm --entrypoint sh "$CPA" -c 'cat /etc/debian_version; ldd --version | head -n1' | tee -a "$A/ldd.txt"

echo "== 3. noVNC com senha"
c=$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8318/vnc.html); [ "$c" = 401 ] || falha "noVNC sem senha devolveu $c (esperado 401)"
c=$(curl -s -o /dev/null -w '%{http_code}' -u "nan:errada-errada" http://127.0.0.1:8318/vnc.html); [ "$c" = 401 ] || falha "senha errada devolveu $c"
c=$(curl -s -o /dev/null -w '%{http_code}' -u "nan:$SENHA" http://127.0.0.1:8318/vnc.html); [ "$c" = 200 ] || falha "senha certa devolveu $c"
c=$(curl -s -o /dev/null -w '%{http_code}' -u "nan:$SENHA" -L http://127.0.0.1:8318/); [ "$c" = 200 ] || falha "/ devolveu $c"
hs=$(curl -s -i -m 4 -u "nan:$SENHA" -H 'Connection: Upgrade' -H 'Upgrade: websocket' -H 'Sec-WebSocket-Version: 13' \
     -H 'Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==' -H 'Sec-WebSocket-Protocol: binary' http://127.0.0.1:8318/websockify || true)
printf '%s\n' "$hs" | head -n1 | grep -q ' 101' || falha "websocket do noVNC não abriu: $(printf '%s' "$hs" | head -n1)"
python3 - "$SENHA" <<'PY' || falha "handshake VNC (RFB) não chegou pelo websocket"
import asyncio, base64, sys, websockets
async def main():
    h = {"Authorization": "Basic " + base64.b64encode(f"nan:{sys.argv[1]}".encode()).decode()}
    async with websockets.connect("ws://127.0.0.1:8318/websockify", additional_headers=h, subprotocols=["binary"]) as ws:
        msg = await asyncio.wait_for(ws.recv(), 5)
        assert bytes(msg).startswith(b"RFB "), msg
        print("RFB:", bytes(msg).strip().decode())
asyncio.run(main())
PY

echo "== 4. Camoufox headful na imagem oficial do CPA, tela :99 do desk, sem IPC compartilhado"
docker run -d --name cpa-navegador --network host --shm-size 256m --memory 1536m \
  -e DISPLAY=:99 -e MOZ_NO_REMOTE=1 -v "$X11:/tmp/.X11-unix" -v "$W/rt:/opt/rt:ro" \
  --entrypoint sh "$CPA" -c '
    # mesmo perfil que o plugin monta (camoufox_login.go: buildCamoufoxUserPrefs + buildCamoufoxLaunchArgs)
    mkdir -p /tmp/p/tmp && cat > /tmp/p/user.js <<JS
user_pref("browser.sessionstore.resume_from_crash", false);
user_pref("browser.shell.checkDefaultBrowser", false);
user_pref("browser.tabs.warnOnClose", false);
user_pref("devtools.chrome.enabled", true);
user_pref("devtools.debugger.remote-enabled", true);
user_pref("media.sanity-test.disabled", true);
user_pref("remote.active-protocols", 1);
user_pref("webgl.force-enabled", true);
JS
    export TMPDIR=/tmp/p/tmp TMP=/tmp/p/tmp TEMP=/tmp/p/tmp
    exec /opt/rt/atual/camoufox/camoufox-hark --remote-debugging-port=0 -no-remote -profile /tmp/p' >/dev/null
ws=""; t0=$(date +%s)
until [ -n "$ws" ]; do
  [ $(( $(date +%s) - t0 )) -gt 180 ] && falha "Camoufox não publicou o endpoint WebDriver BiDi em 3 min"
  docker inspect -f '{{.State.Running}}' cpa-navegador | grep -q true || falha "Camoufox saiu: $(docker logs --tail 30 cpa-navegador 2>&1)"
  ws=$(docker logs cpa-navegador 2>&1 | grep -o 'ws://[^[:space:]]*' | head -n1 || true)
  sleep 1
done
echo "BiDi: $ws ($(( $(date +%s) - t0 )) s)"
python3 .github/scripts/test_cliproxyapi_desk_bidi.py "$ws" "$A" || falha "teste BiDi falhou"
sleep 2
docker inspect -f '{{.State.Running}}' cpa-navegador | grep -q true || falha "Camoufox caiu depois de navegar"
# print da tela real (o que o nan vê no noVNC): o xwd do runner procura /tmp/.X11-unix/X99
sudo mkdir -p /tmp/.X11-unix
[ -e /tmp/.X11-unix/X99 ] || sudo ln -s "$X11/X99" /tmp/.X11-unix/X99
DISPLAY=:99 xwd -root -silent 2>/dev/null | convert xwd:- "$A/tela-99.png" 2>/dev/null && echo "print da tela :99 salvo" || echo "aviso: xwd do runner não conectou na :99 (só diagnóstico)"
docker stats --no-stream --format 'memória: {{.Name}} {{.MemUsage}}' desk cpa-navegador | tee "$A/memoria.txt"
docker logs cpa-navegador > "$A/navegador.log" 2>&1 || true
if grep -E 'BadAccess|X_ShmAttach|Segmentation fault' "$A/navegador.log"; then falha "erro grave no log do navegador"; fi
docker logs desk > "$A/desk.log" 2>&1 || true
echo "todos os testes passaram"
