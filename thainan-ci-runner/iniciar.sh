#!/bin/bash
# Runner self-hosted do GitHub Actions (nancmd77/pagina-bio) em container.
# Usado no Nonve (app Umbrel thainan-ci-runner) e no PC thainan (WSL nan-ci, docker compose).
# Persistente (não efêmero): /data guarda o registro do runner, o work dir (checkouts e tool cache),
# o cache do npm e os navegadores do Playwright, então nada disso é baixado de novo a cada job.
# Registro: na 1ª vez lê data/secrets/registration-token (token de uso curto da página
# Settings > Actions > Runners > New), registra e apaga o token. Variáveis: REPO_URL, RUNNER_NAME,
# RUNNER_LABELS, PW_VERSION.
set -u
D=/data
log() { echo "[ci $(date '+%d/%m %H:%M:%S')] $*"; }
status() { mkdir -p "$D/status"; printf '%s\n' "<!doctype html><meta charset=utf-8><meta http-equiv=refresh content=30><title>Runner $RUNNER_NAME</title><body style='font:16px system-ui;margin:2rem'><h1>Runner $RUNNER_NAME</h1><p>$1</p><p>Repo: $REPO_URL<br>Labels: self-hosted, Linux, X64, $RUNNER_LABELS<br>Atualizado: $(date '+%d/%m/%Y %H:%M:%S')</p>" > "$D/status/index.html.tmp" && mv "$D/status/index.html.tmp" "$D/status/index.html"; }

sudo mkdir -p $D/config $D/work $D/npm $D/ms-playwright $D/secrets $D/status
sudo chown runner:runner $D $D/config $D/work $D/npm $D/ms-playwright $D/secrets $D/status
sudo chmod 700 $D/config $D/secrets

# Dependências de sistema do Chromium (Playwright). Ficam no container; refeitas só se ele for recriado.
if [ ! -f /var/tmp/.deps-ok ]; then
  status "instalando dependências do Chromium"
  NODE_DIR=$(ls -d /home/runner/externals/node* 2>/dev/null | grep -v alpine | sort -V | tail -1)
  log "deps do Chromium com playwright@$PW_VERSION ($NODE_DIR)"
  if sudo env PATH="$NODE_DIR/bin:$PATH" npm_config_cache=/var/tmp/npx-cache npx -y "playwright@$PW_VERSION" install-deps chromium > /var/tmp/deps.log 2>&1 \
     && sudo apt-get install -y -q --no-install-recommends xz-utils zstd python3 > /var/tmp/deps2.log 2>&1; then
    sudo touch /var/tmp/.deps-ok; log "deps ok"
  else
    log "deps falharam (tail do log abaixo); nova tentativa em 60 s"; tail -20 /var/tmp/deps.log /var/tmp/deps2.log 2>/dev/null; sleep 60; exit 1
  fi
fi

cd /home/runner
for f in .runner .credentials .credentials_rsaparams; do
  [ -f "$D/config/$f" ] && cp "$D/config/$f" "./$f"
done
if [ ! -f .runner ]; then
  status "esperando o token de registro em data/secrets/registration-token"
  while [ ! -s "$D/secrets/registration-token" ]; do log "esperando data/secrets/registration-token"; sleep 30; done
  log "registrando $RUNNER_NAME em $REPO_URL"
  if ! ./config.sh --unattended --url "$REPO_URL" --token "$(cat "$D/secrets/registration-token")" \
        --name "$RUNNER_NAME" --labels "$RUNNER_LABELS" --work "$D/work" --replace; then
    log "registro falhou; nova tentativa em 60 s"; sleep 60; exit 1
  fi
  cp .runner .credentials .credentials_rsaparams "$D/config/" && chmod 600 "$D/config/"*
  shred -u "$D/secrets/registration-token" 2>/dev/null || rm -f "$D/secrets/registration-token"
  log "registrado; token apagado"
fi

# Hook de início de job (27/12 16:10): um job com sparse-checkout (ex. "segredos" do workflow segurança)
# deixa skip-worktree e .git/info/sparse-checkout no checkout persistente; o actions/checkout do job seguinte
# não restaura os arquivos (clube-app some). Se o checkout herdado tiver esse estado, esvazia a pasta do repo
# (mantém a pasta, que é o cwd dos passos; o checkout clona de novo). Também evita que um `playwright install` de outra versão apague navegadores do cache comum.
cat > /home/runner/hook-inicio-job.sh <<'HOOK'
#!/bin/bash
ws=${GITHUB_WORKSPACE:-}
[ -n "$ws" ] && [ -d "$ws/.git" ] || exit 0
if [ -s "$ws/.git/info/sparse-checkout" ] || git -c safe.directory='*' -C "$ws" ls-files -v 2>/dev/null | grep -q '^S'; then
  echo "[hook nan-ci] checkout herdado com sparse/skip-worktree de outro job: esvaziando $ws pra clonar limpo"
  find "$ws" -mindepth 1 -maxdepth 1 -exec rm -rf -- {} +
else
  echo "[hook nan-ci] checkout herdado ok"
fi
HOOK
chmod +x /home/runner/hook-inicio-job.sh
export ACTIONS_RUNNER_HOOK_JOB_STARTED=/home/runner/hook-inicio-job.sh PLAYWRIGHT_SKIP_BROWSER_GC=1
export npm_config_cache=$D/npm PLAYWRIGHT_BROWSERS_PATH=$D/ms-playwright
status "no ar (escutando jobs). Logs no app."
log "iniciando o runner"
exec ./run.sh
