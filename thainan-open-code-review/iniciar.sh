#!/bin/sh
set -eu
unset OCR_ENABLE_TELEMETRY OTEL_EXPORTER_OTLP_ENDPOINT OTEL_EXPORTER_OTLP_PROTOCOL OCR_CONTENT_LOGGING OCR_RAW_LOGGING
# Nada de provedor por variável: o modelo vem só do config.json gerado aqui.
unset OCR_LLM_URL OCR_LLM_TOKEN OCR_LLM_MODEL OCR_LLM_PROTOCOL OCR_LLM_AUTH_HEADER OCR_LLM_EXTRA_HEADERS OCR_USE_ANTHROPIC
export OTEL_SDK_DISABLED=true LC_ALL=C
umask 077

erro() { printf '%s\n' "$1" >&2; exit 1; }

DATA_DIR=${DATA_DIR:-/data}
export DATA_DIR HOME="$DATA_DIR/home" OCR_HOME="${OCR_HOME:-$DATA_DIR/ocr-home}"
bin=$DATA_DIR/bin
secrets=$DATA_DIR/secrets
fila=$DATA_DIR/pedidos
resultados=$DATA_DIR/resultados
: "${OCR_EFFORT=medium}" "${OCR_LANGUAGE=pt-BR}" "${CLIPROXY_MODEL=gpt-6.2-sol}"
# Perfis de modelo (todos pelo CLIProxy, mesma chave): cliproxy = gpt-6.2-sol (openai-responses, padrão);
# cliproxy-team = pi-team (openai-responses); cliproxy-neon = agy/gemini-4-neon-medium (openai).
# OCR_PROVIDER escolhe o padrão; o pedido pode trocar (provider=).
: "${CLIPROXY_PROTOCOL=openai-responses}" "${CLIPROXY_MODEL_TEAM=pi-team}" "${CLIPROXY_PROTOCOL_TEAM=openai-responses}"
: "${CLIPROXY_MODEL_NEON=agy/gemini-4-neon-medium}" "${CLIPROXY_PROTOCOL_NEON=openai}" "${OCR_PROVIDER=cliproxy}"
case $OCR_PROVIDER in cliproxy|cliproxy-team|cliproxy-neon) ;; *) erro 'OCR_PROVIDER inválido (cliproxy, cliproxy-team ou cliproxy-neon)' ;; esac
for valor in "$CLIPROXY_PROTOCOL" "$CLIPROXY_PROTOCOL_TEAM" "$CLIPROXY_PROTOCOL_NEON"; do
    case $valor in openai|openai-responses|anthropic) ;; *) erro 'Protocolo inválido' ;; esac
done
for valor in "$DATA_DIR" "${CLIPROXY_URL-}" "$CLIPROXY_MODEL" "$CLIPROXY_MODEL_TEAM" "$CLIPROXY_MODEL_NEON" "$OCR_EFFORT" "$OCR_LANGUAGE"; do
    case $valor in ''|*[!A-Za-z0-9._:/\(\)-]*) erro 'Valor inválido para config.json' ;; esac
done
case ${OCR_VERSION-} in ''|*[!A-Za-z0-9._-]*) erro 'OCR_VERSION inválida' ;; esac
mkdir -p "$bin" "$secrets" "$DATA_DIR/ocr-home" "$OCR_HOME" "$HOME" "$DATA_DIR/repos" \
    "$fila/feitos" "$fila/recusados" "$resultados"
chmod 700 "$secrets"

case $(uname -m) in
    x86_64) arch=amd64; esperado=${OCR_SHA256_AMD64:?} ;;
    aarch64) arch=arm64; esperado=${OCR_SHA256_ARM64:?} ;;
    *) erro 'Arquitetura não suportada' ;;
esac
confere() {
    soma=$(sha256sum < "$1") || return 1
    [ "${soma%% *}" = "$esperado" ]
}

tmp=
trap 'if [ -n "$tmp" ]; then rm -f "$tmp"; fi' EXIT
destino=$bin/ocr-$OCR_VERSION
if [ ! -f "$destino" ] || ! confere "$destino"; then
    tmp=$(mktemp "$bin/.ocr.XXXXXX")
    if [ "${OCR_SKIP_DOWNLOAD:-0}" = 1 ]; then
        cp "${OCR_BIN_SRC:?}" "$tmp"
    else
        base=${OCR_DOWNLOAD_BASE:-https://github.com/alibaba/open-code-review/releases/download}
        wget -q -T 60 -O "$tmp" "$base/v$OCR_VERSION/opencodereview-linux-$arch"
    fi
    confere "$tmp" || erro 'SHA256 do OCR não confere'
    mv -f "$tmp" "$destino"
fi
chmod 755 "$destino"
ln -sf "ocr-$OCR_VERSION" "$bin/ocr"
for antigo in "$bin"/ocr-*; do
    [ "$antigo" = "$destino" ] || rm -f "$antigo"
done

chave=$secrets/cliproxy.key
if [ -n "${CLIPROXY_KEY:-}" ]; then
    tmp=$(mktemp "$secrets/.key.XXXXXX")
    printf '%s' "$CLIPROXY_KEY" > "$tmp"
    if [ -f "$chave" ] && cmp -s "$tmp" "$chave"; then
        rm -f "$tmp"
    else
        mv -f "$tmp" "$chave"
    fi
fi
unset CLIPROXY_KEY
[ -s "$chave" ] || erro 'Defina CLIPROXY_KEY ou forneça secrets/cliproxy.key'
chmod 600 "$chave"

tmp=$(mktemp "$OCR_HOME/.config.XXXXXX")
cat > "$tmp" <<EOF
{
  "provider": "$OCR_PROVIDER",
  "effort": "$OCR_EFFORT",
  "language": "$OCR_LANGUAGE",
  "custom_providers": {
    "cliproxy": {
      "url": "$CLIPROXY_URL",
      "protocol": "$CLIPROXY_PROTOCOL",
      "model": "$CLIPROXY_MODEL",
      "api_key_cmd": "cat $chave"
    },
    "cliproxy-team": {
      "url": "$CLIPROXY_URL",
      "protocol": "$CLIPROXY_PROTOCOL_TEAM",
      "model": "$CLIPROXY_MODEL_TEAM",
      "api_key_cmd": "cat $chave"
    },
    "cliproxy-neon": {
      "url": "$CLIPROXY_URL",
      "protocol": "$CLIPROXY_PROTOCOL_NEON",
      "model": "$CLIPROXY_MODEL_NEON",
      "api_key_cmd": "cat $chave"
    }
  },
  "telemetry": { "enabled": false }
}
EOF
mv -f "$tmp" "$OCR_HOME/config.json"
trap - EXIT
export PATH="$bin:$PATH" GIT_TERMINAL_PROMPT=0
if ! git config --global --get-all safe.directory | grep -Fxq '*'; then
    git config --global --add safe.directory '*'
fi
cat > "$bin/git-cred" <<'EOF'
#!/bin/sh
# Só responde a "get" para https://github.com (o git manda protocol/host no stdin). Qualquer outro destino: nada.
set -eu
[ "${1-}" = get ] || exit 0
proto= host=
while IFS= read -r l; do
    [ -n "$l" ] || break
    case $l in protocol=*) proto=${l#protocol=} ;; host=*) host=${l#host=} ;; esac
done
[ "$proto" = https ] && [ "$host" = github.com ] || exit 0
t=${DATA_DIR:-/data}/secrets/github.token
[ -s "$t" ] || exit 0
printf 'username=x-access-token\npassword='
tr -d '\r\n' < "$t"
printf '\n'
EOF
chmod 700 "$bin/git-cred"

git_repo() {
    if [ -s "$secrets/github.token" ]; then
        set -- -c credential.helper= -c "credential.helper=$bin/git-cred" "$@"
    fi
    git "$@"
}

cat > "$bin/revisar" <<'EOF'
#!/bin/sh
# Atalho do terminal do container: cria um pedido na fila e espera o resultado.
# revisar <repo> <from> [to] [--effort low|medium|high] [--background-file <arquivo no repo>]
#         [--background "<texto>"] [--analysis] [--provider cliproxy|cliproxy-team|cliproxy-neon]
set -eu
umask 077
uso() { echo 'Uso: revisar <repo> <from> [to] [--effort E] [--background-file F] [--background T] [--analysis] [--provider P]' >&2; exit 1; }
[ "$#" -ge 2 ] || uso
repo=$1 from=$2; shift 2
to=
case ${1-} in ''|--*) ;; *) to=$1; shift ;; esac
extra=
while [ "$#" -gt 0 ]; do
    case $1 in
        --effort) [ "$#" -ge 2 ] || uso; extra="${extra}effort=$2
"; shift 2 ;;
        --background-file) [ "$#" -ge 2 ] || uso; extra="${extra}background_file=$2
"; shift 2 ;;
        --background) [ "$#" -ge 2 ] || uso; extra="${extra}background=$2
"; shift 2 ;;
        --provider) [ "$#" -ge 2 ] || uso; extra="${extra}provider=$2
"; shift 2 ;;
        --analysis) extra="${extra}analysis=1
"; shift ;;
        *) uso ;;
    esac
done
case $repo$from$to in *'
'*) echo 'Argumento inválido' >&2; exit 1 ;; esac
data=${DATA_DIR:-/data}
id=manual-$(date +%Y%m%d-%H%M%S)-$$
pedido=$data/pedidos/$id.pedido
saida=$data/resultados/$id
{ printf 'repo=%s\nfrom=%s\n' "$repo" "$from"; [ -z "$to" ] || printf 'to=%s\n' "$to"; printf '%s' "$extra"; } > "$pedido.tmp"
mv "$pedido.tmp" "$pedido"
echo "pedido $id na fila; acompanhe $saida.log"
while [ -f "$pedido" ]; do sleep 2; done
if [ -f "$saida.erro" ]; then cat "$saida.erro" >&2; exit 1; fi
rc=$(cat "$saida.rc")
printf '%s.json rc=%s\n' "$saida" "$rc"
exit "$rc"
EOF
chmod 755 "$bin/revisar"

validar() {
    repo='' from='' to='' commit='' pr='' effort='' background='' bgfile='' analysis='' provider='' vistas=,
    while IFS= read -r linha || [ -n "$linha" ]; do
        case $linha in ''|'#'*) continue ;; *=*) ;; *) return 1 ;; esac
        campo=${linha%%=*}
        valor=${linha#*=}
        case $vistas in *",$campo,"*) return 1 ;; esac
        vistas=$vistas$campo,
        case $campo in
            repo) repo=$valor ;;
            from|to|commit)
                case $valor in ''|-*|*..*|*[!A-Za-z0-9._/-]*) return 1 ;; esac
                [ "${#valor}" -le 200 ] || return 1
                case $campo in from) from=$valor ;; to) to=$valor ;; commit) commit=$valor ;; esac ;;
            pr)
                case $valor in ''|*[!0-9]*|???????*) return 1 ;; esac
                pr=$valor ;;
            effort)
                case $valor in low|medium|high) effort=$valor ;; *) return 1 ;; esac ;;
            background)
                [ "${#valor}" -le 500 ] || return 1
                background=$valor ;;
            background_file)
                # caminho relativo dentro do repo (resolvido pelo ocr a partir da raiz do clone)
                case $valor in ''|/*|-*|*..*|*[!A-Za-z0-9._/-]*) return 1 ;; esac
                [ "${#valor}" -le 200 ] || return 1
                bgfile=$valor ;;
            analysis)
                case $valor in 1|true|sim) analysis=1 ;; 0|false|nao) analysis='' ;; *) return 1 ;; esac ;;
            provider)
                case $valor in cliproxy|cliproxy-team|cliproxy-neon) provider=$valor ;; *) return 1 ;; esac ;;
            *) motivo='chave desconhecida'; return 1 ;;
        esac
    done < "$pedido"
    motivo='repositório inválido ou não permitido'
    case $repo in /*|*/|*/*/*|*[!A-Za-z0-9_./-]*|./*|../*|*/.|*/..) return 1 ;; */*) ;; *) return 1 ;; esac
    case ,${OCR_REPOS-}, in *",$repo,"*) ;; *) return 1 ;; esac
    motivo='informe commit isolado ou from com to ou pr opcional'
    if [ -n "$commit" ]; then
        [ -z "$from$to$pr" ] || return 1
    else
        [ -n "$from" ] || return 1
        if [ -n "$pr" ]; then to=origin/pr/$pr; fi
        to=${to:-origin/HEAD}
    fi
}

revisao() {
    clone=$DATA_DIR/repos/${repo%/*}__${repo#*/}
    url=${OCR_GIT_BASE:-https://github.com}/$repo.git
    if [ -d "$clone/.git" ]; then
        [ "$(git -C "$clone" remote get-url origin)" = "$url" ] || return 1
        git_repo -C "$clone" fetch --prune origin || return $?
    else
        git_repo clone -c core.symlinks=false --filter=blob:none --no-checkout "$url" "$clone" || return $?
    fi
    # Links do repo viram arquivos de texto comuns no checkout: nada na árvore aponta para fora do clone.
    git -C "$clone" config core.symlinks false
    if [ -n "$pr" ]; then
        git_repo -C "$clone" fetch origin "+refs/pull/$pr/head:refs/remotes/origin/pr/$pr" || return $?
    fi
    # O Git chamado pelo OCR também busca blobs sob demanda no clone parcial.
    if [ -s "$secrets/github.token" ]; then
        export GIT_CONFIG_COUNT=2 GIT_CONFIG_KEY_0=credential.helper GIT_CONFIG_VALUE_0=''
        export GIT_CONFIG_KEY_1=credential.https://github.com.helper GIT_CONFIG_VALUE_1="$bin/git-cred"
    fi
    # Deixa o clone no código revisado: o ocr lê <repo>/.opencodereview/rule.json e o --background-file
    # da árvore de trabalho, então valem as regras e o arquivo da versão que está sendo revisada.
    if [ -n "$commit" ]; then alvo=$commit; else alvo=$to; fi
    git_repo -C "$clone" -c advice.detachedHead=false checkout -q --force --detach "$alvo" || return $?
    # background_file: só blob regular versionado no alvo (modo 100644/100755, caminho exato, até 256 KiB),
    # extraído do objeto git para um arquivo privado fora do clone. Link, pasta, submódulo ou caminho fora
    # da árvore = recusa antes de chamar o modelo (rc 65).
    bgabs=
    if [ -n "$bgfile" ]; then
        linha=$(git -C "$clone" ls-tree -z "$alvo" -- "$bgfile" | tr '\0' '\n' | head -n 1)
        modo=${linha%% *}; resto=${linha#* }; tipo=${resto%% *}; resto=${resto#* }; oid=${resto%%"$(printf '\t')"*}; caminho=${resto#*"$(printf '\t')"}
        case $modo in 100644|100755) ;; *) echo "background_file recusado: não é arquivo regular versionado no alvo"; return 65 ;; esac
        [ "$tipo" = blob ] && [ "$caminho" = "$bgfile" ] || { echo "background_file recusado: caminho não confere"; return 65; }
        tam=$(git -C "$clone" cat-file -s "$oid") || return 65
        [ "$tam" -le 262144 ] || { echo "background_file recusado: maior que 256 KiB"; return 65; }
        mkdir -p "$DATA_DIR/tmp"; chmod 700 "$DATA_DIR/tmp"
        bgabs=$DATA_DIR/tmp/$id.background.md
        git -C "$clone" cat-file blob "$oid" > "$bgabs" || return 65
    fi
    set -- "${OCR_BIN_CMD:-$bin/ocr}" review --repo "$clone"
    if [ -n "$commit" ]; then
        set -- "$@" --commit "$commit"
    else
        set -- "$@" --from "$from" --to "$to"
    fi
    set -- "$@" --format json --output "$saida.json" --audience agent
    if [ -n "$effort" ]; then set -- "$@" --effort "$effort"; fi
    if [ -n "$background" ]; then set -- "$@" --background "$background"; fi
    if [ -n "$bgabs" ]; then set -- "$@" --background-file "$bgabs"; fi
    if [ -n "$analysis" ]; then set -- "$@" --analysis; fi
    if [ -n "$provider" ]; then set -- "$@" --provider "$provider"; fi
    if command -v timeout >/dev/null 2>&1; then set -- timeout 3600 "$@"; fi
    "$@"
}

processar() {
    nome=${pedido##*/}
    id=${nome%.pedido}
    saida=$resultados/$id
    case $id in
        ''|[!A-Za-z0-9]*|*[!A-Za-z0-9._-]*) invalido=1 ;;
        *) invalido=0 ;;
    esac
    if [ "$invalido" = 1 ] || [ "${#id}" -gt 64 ]; then
        mv "$pedido" "$fila/recusados/"
        rm -f "$saida.erro"
        printf 'nome inválido\n' > "$saida.erro"
        printf '[fila] %s recusado: nome inválido\n' "$(printf '%s' "$id" | tr -c 'A-Za-z0-9._-' '_')"
        return
    fi
    rm -f "$saida.erro" "$saida.rc" "$saida.json" "$saida.rodando"
    motivo='campo inválido ou repetido'
    if [ -L "$pedido" ] || [ ! -f "$pedido" ] || ! validar; then
        printf '%s\n' "$motivo" > "$saida.erro"
        mv "$pedido" "$fila/recusados/"
        printf '[fila] %s recusado: %s\n' "$id" "$motivo"
        return
    fi
    printf '[fila] %s inicio\n' "$id"
    : > "$saida.rodando"
    trap 'rm -f "$saida.rodando"' EXIT
    rc=0
    revisao > "$saida.log" 2>&1 || rc=$?
    printf '%s\n' "$rc" > "$saida.rc"
    rm -f "$saida.rodando" "$DATA_DIR/tmp/$id.background.md"
    trap - EXIT
    mv "$pedido" "$fila/feitos/"
    printf '[fila] %s fim rc=%s\n' "$id" "$rc"
}

# Limpeza: pedidos feitos/recusados, resultados, temporários e sessões do ocr com mais de OCR_RETENCAO_DIAS.
limpar() {
    dias=${OCR_RETENCAO_DIAS:-30}
    case $dias in ''|*[!0-9]*) dias=30 ;; esac
    for d in "$fila/feitos" "$fila/recusados" "$resultados" "$DATA_DIR/tmp" "$OCR_HOME/sessions"; do
        [ -d "$d" ] && find "$d" -type f -mtime +"$dias" -delete 2>/dev/null || :
    done
}

rodada() {
    limpar
    for pedido in "$fila"/.pedido "$fila"/.*.pedido "$fila"/*.pedido; do
        [ -e "$pedido" ] || [ -L "$pedido" ] || continue
        set +e
        (set -e; processar) 2>/dev/null
        status=$?
        set -e
        if [ "$status" -ne 0 ]; then printf '[fila] falha ao processar arquivo\n' >&2; fi
    done
}

if [ "${OCR_RUN_ONCE:-0}" = 1 ]; then
    rodada
    exit 0
fi
"$bin/ocr" viewer --addr "${VIEWER_ADDR:-0.0.0.0:5483}" --open=never &
viewer=$!
while :; do rodada; sleep "${POLL_SECONDS:-10}"; done &
worker=$!
trap 'kill "$viewer" "$worker" 2>/dev/null || :; exit 0' TERM INT
wait "$viewer" || :
kill "$worker" 2>/dev/null || :
erro 'Viewer encerrado'
