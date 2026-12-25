#!/bin/sh
# Pi Roam (Earendil) no Nonve. Instala/atualiza pelo instalador oficial (canal stable) a cada partida,
# escreve o models.json do CLIProxy e roda o servidor em primeiro plano. Um vigia confere o manifest
# a cada CHECK_HOURS; quando sai build nova, para o servidor e o container reinicia já atualizado.
set -eu
umask 077
export HOME=/data/home
export PATH="$HOME/.local/bin:$PATH"
mkdir -p "$HOME" /data/cache
CHANNEL=${PI_ROAM_CHANNEL:-stable}
PUBLIC_HOST=${PUBLIC_HOST:-roam.thainancaldeira.com.br}
MANIFEST="https://dl.earendil.com/pi-roam/$CHANNEL/manifest.json"

log() { echo "[pi-roam-app] $(date '+%F %T') $*"; }

instalar() {
  if curl -fsSL -m 60 https://pi.dev/roam/install.sh -o /data/cache/install.sh.new; then
    mv /data/cache/install.sh.new /data/cache/install.sh
  fi
  [ -s /data/cache/install.sh ] || { log "sem instalador"; return 1; }
  sh /data/cache/install.sh --yes --no-enroll --channel "$CHANNEL" </dev/null
}

build_atual() { readlink "$HOME/.local/share/pi/install/current" 2>/dev/null | sed 's#.*/##'; }
build_canal() { curl -fsSL -m 30 "$MANIFEST" | sed -n 's/^[[:space:]]*"build": "\([0-9]*\)".*/\1/p' | head -n1; }

log "instalando/atualizando (canal $CHANNEL)"
if ! instalar; then
  command -v pi-roam >/dev/null 2>&1 || { log "instalação falhou e não há build anterior"; exit 1; }
  log "instalador falhou, seguindo com a build $(build_atual)"
fi
log "build $(build_atual)"

# Modelos: CLIProxy do Nonve (rede interna do Umbrel). A chave vem do ambiente, nunca do repo.
CFG="$HOME/.config/pi/server/default"
mkdir -p "$CFG"
chmod 700 "$HOME/.config" "$HOME/.config/pi" "$HOME/.config/pi/server" "$CFG"
# Chave em arquivo privado (o models.json lê com "!cat"); o "$VAR" do Pi lê o shell de login, que no container não herda.
printf '%s' "${CLIPROXY_KEY:-}" > /data/cliproxy.key; chmod 600 /data/cliproxy.key
log "chave do CLIProxy: $( [ -s /data/cliproxy.key ] && echo presente || echo AUSENTE )"
cat > "$CFG/models.json.new" <<JSON
{
  "providers": {
    "cliproxy": {
      "baseUrl": "${CLIPROXY_URL}",
      "api": "openai-completions",
      "apiKey": "!cat /data/cliproxy.key",
      "models": [
        { "id": "gpt-6.2-sol(low)", "name": "GPT 6.2 Sol (low)" },
        { "id": "gpt-6.2-sol", "name": "GPT 6.2 Sol", "reasoning": true },
        { "id": "claude-opus-5-6", "name": "Claude Opus 5.6", "reasoning": true },
        { "id": "claude-sonnet-5-6", "name": "Claude Sonnet 5.6", "reasoning": true },
        { "id": "claude-haiku-5-5", "name": "Claude Haiku 5.5", "reasoning": true },
        { "id": "claude-fable-5-2", "name": "Claude Fable 5.2", "reasoning": true }
      ]
    }
  }
}
JSON
mv "$CFG/models.json.new" "$CFG/models.json"
chmod 600 "$CFG/models.json"

# Página do tile do Umbrel: só leva ao subdomínio.
mkdir -p /data/page
cat > /data/page/index.html <<HTML
<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" content="0;url=https://$PUBLIC_HOST">
<title>Pi Roam</title><p><a href="https://$PUBLIC_HOST">Abrir o Pi Roam</a></p>
HTML
( cd /data/page && exec python3 -m http.server "${PAGE_PORT:-8800}" --bind 0.0.0.0 >/dev/null 2>&1 ) &

# Vigia de atualização.
(
  while sleep "$(( ${CHECK_HOURS:-6} * 3600 ))"; do
    novo=$(build_canal || true); atual=$(build_atual)
    if [ -n "$novo" ] && [ "$novo" != "$atual" ]; then
      log "build nova $novo (atual $atual): reiniciando para atualizar"
      pi-roam stop --wait 30 || true
      kill 1 2>/dev/null || true
    fi
  done
) &

log "servidor em 0.0.0.0:8799, host público $PUBLIC_HOST"
exec pi-roam server --host 0.0.0.0 --public-host "$PUBLIC_HOST"
