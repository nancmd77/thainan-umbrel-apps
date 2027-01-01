#!/bin/bash
# Entrada do serviço desk do thainan-cliproxyapi.
# 1. Exporta o runtime do Camoufox para /opt/rt/<versão> (volume compartilhado com o CPA, que monta só leitura)
#    e aponta /opt/rt/atual para ele (troca atômica do link). Só copia quando a versão muda.
# 2. Sobe Xvfb :99 só por socket Unix (/tmp/.X11-unix, pasta compartilhada com o CPA; sem TCP), openbox,
#    x11vnc preso em 127.0.0.1 e noVNC (websockify) na 6080 com senha (HTTP Basic + senha VNC).
# Se qualquer processo cair, o contêiner sai e o Docker reinicia (restart: unless-stopped).
set -euo pipefail
RT_SRC=/rt-src
DEST=/opt/rt
VERSAO=$(cat "$RT_SRC/VERSAO")
NOVO="$DEST/$VERSAO"
TELA="${RESOLUCAO:-1920x1080x24}"
log() { echo "[desk $(date '+%F %T')] $*"; }

if [ -z "${SENHA_NOVNC:-}" ] || [ "${#SENHA_NOVNC}" -lt 12 ]; then
  log "ERRO: SENHA_NOVNC ausente ou curta (vem do exports.sh do app)"; exit 1
fi

# Senha à mão do nan (Umbrel > Arquivos > Apps > thainan-cliproxyapi > desk > info), nunca no log.
# A pasta info só existe neste contêiner (o CPA não monta).
if [ -d /info ]; then
  ( umask 077; printf 'noVNC do CLIProxyAPI: http://<IP do Nonve>:8318\nusuário: nan\nsenha: %s\n' "$SENHA_NOVNC" > /info/senha-novnc.txt )
  chown 1000:1000 /info /info/senha-novnc.txt 2>/dev/null || true
fi

# --- 1. runtime -------------------------------------------------------------------------------------
mkdir -p "$DEST"
if [ ! -f "$NOVO/.completo" ]; then
  log "exportando runtime $VERSAO (primeira vez nesta versão; ~3 GB, pode levar alguns minutos)"
  rm -rf "$NOVO" "$NOVO.tmp"
  cp -a "$RT_SRC" "$NOVO.tmp"
  while IFS= read -r rel; do
    [ -n "$rel" ] && sed -i "s#@RT@#$NOVO#g" "$NOVO.tmp/$rel"
  done < "$RT_SRC/.modelos"
  mv "$NOVO.tmp" "$NOVO"
fi
ANTERIOR=$(readlink "$DEST/atual" 2>/dev/null || true)
ln -sfn "$VERSAO" "$DEST/atual.novo"
mv -Tf "$DEST/atual.novo" "$DEST/atual"
if [ ! -f "$NOVO/.completo" ]; then
  # cache do fontconfig com os mesmos caminhos reais que o CPA vê (o wrapper faz cd para a pasta do Camoufox)
  ( cd "$NOVO/camoufox" && FONTCONFIG_PATH="$NOVO/camoufox/fontconfig/windows" XDG_CACHE_HOME="$NOVO/cache" fc-cache >/dev/null 2>&1 ) \
    || log "aviso: fc-cache (fontes do Camoufox) falhou; o navegador monta o cache sozinho"
  ( FONTCONFIG_FILE="$NOVO/sys/etc/fonts/fonts.conf" fc-cache >/dev/null 2>&1 ) || true
  touch "$NOVO/.completo"
  log "runtime pronto em $DEST/atual -> $VERSAO"
fi
# Limpeza: fica a versão atual e a imediatamente anterior (um Camoufox aberto antes da troca do link usa o
# caminho físico dela); as mais velhas saem. Troca de versão só vem com update do app, que reinicia o CPA junto.
for d in "$DEST"/*; do
  b=$(basename "$d")
  case "$b" in
    atual|"$VERSAO") ;;
    "$ANTERIOR") [ "$ANTERIOR" != "$VERSAO" ] && log "mantendo o runtime anterior $b até a próxima troca" ;;
    *) [ -d "$d" ] && [ ! -L "$d" ] && { log "removendo runtime antigo $b"; rm -rf "$d"; } ;;
  esac
done

# --- 2. tela ----------------------------------------------------------------------------------------
mkdir -p /tmp/.X11-unix
chmod 1777 /tmp/.X11-unix
rm -f /tmp/.X11-unix/X99 /tmp/.X99-lock
Xvfb :99 -screen 0 "$TELA" -nolisten tcp -dpi 96 +extension RANDR &
pids=($!)
for _ in $(seq 1 50); do [ -S /tmp/.X11-unix/X99 ] && break; sleep 0.2; done
[ -S /tmp/.X11-unix/X99 ] || { log "ERRO: Xvfb não criou o socket"; exit 1; }
export DISPLAY=:99
openbox >/dev/null 2>&1 &
pids+=($!)

mkdir -p /run/desk
chmod 700 /run/desk
x11vnc -storepasswd "${SENHA_NOVNC:0:8}" /run/desk/vnc.pass >/dev/null 2>&1
x11vnc -display :99 -rfbauth /run/desk/vnc.pass -localhost -rfbport 5900 -forever -shared \
       -noxdamage -quiet -nopw -o /dev/null &
pids+=($!)
websockify --web /usr/share/novnc --web-auth --auth-plugin BasicHTTPAuth --auth-source "nan:${SENHA_NOVNC}" \
           0.0.0.0:6080 127.0.0.1:5900 >/dev/null 2>&1 &
pids+=($!)
log "pronto: noVNC na porta 6080 do contêiner (usuário nan; senha = APP_THAINAN_CLIPROXYAPI_NOVNC_PASSWORD)"

trap 'kill "${pids[@]}" 2>/dev/null; exit 0' TERM INT
wait -n "${pids[@]}"
log "um processo da tela caiu; saindo para o Docker reiniciar"
kill "${pids[@]}" 2>/dev/null || true
exit 1
