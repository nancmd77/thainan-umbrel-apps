#!/bin/bash
# Uma rodada de testadores (Explore-Compile-Replay) contra o clube local. Chamado pelo testers.sh com o JSON do job.
# Explore: um Pi por persona (pi_agent.py) usando só o wat. Compile: o wat grava trace + teste Playwright por caminho.
# Replay: os testes compilados rodam de novo SEM modelo. Um Pi coordenador junta os relatórios no REPORT.md.
# Job em /testers/jobs/<id>.json: sha completo (40 hex), pr (número opcional),
# alvo (base ou pr-<N>; padrão: pr-<pr> se houver, senão base),
# diff (opcional): caminhos do git diff --name-only, como lista JSON, texto com um por linha ou arquivo em /testers.
set -u
JOB=$(realpath -- "$1") || exit 2
T=${T:-/testers}; O=${O:-/opt/t/atual}; B=${B:-/app-bin}; PUB=${PUB:-/run-pub}
j() { python3 -c 'import json,sys;d=json.load(open(sys.argv[1]));v=d.get(sys.argv[2],sys.argv[3]);print(" ".join(v) if isinstance(v,list) else v)' "$JOB" "$1" "$2"; }
ID=$(j id rodada); SHA=$(j sha ""); PERSONAS=$(j personas "visitante membro admin")
FOCO=$(j foco "o caminho principal do clube"); MAXT=$(j max_turns 150); TO=$(j timeout_s 1800)
MODEL=$(j model cliproxy/gpt-6.2-sol); THINK=$(j thinking medium)
[[ "$ID" =~ ^[A-Za-z0-9._-]+$ && "$ID" != . && "$ID" != .. ]] || { echo "id inválido"; exit 2; }
PR=$(j pr "") || exit 2
ALVO=$(j alvo "${PR:+pr-$PR}") || exit 2
ALVO=${ALVO:-base}
[[ -z "$PR" || "$PR" =~ ^[0-9]{1,6}$ ]] && [[ "$ALVO" =~ ^(base|pr-[0-9]{1,6})$ ]] || { echo "pr ou alvo inválido"; exit 2; }
if [[ -z "$PR" && "$ALVO" = pr-* ]]; then PR=${ALVO#pr-}; fi
R=$T/out/$ID; mkdir -p "$R" && cd "$R" || exit 2
DIFF=
FOCO_ARGS=()
limpa_rodada() {
  if [ -n "${MET:-}" ]; then kill "$MET" 2>/dev/null || :; fi
  if [ -n "${FWD:-}" ]; then kill "$FWD" 2>/dev/null || :; fi
  if [ "${WAT_ATIVO:-0}" -eq 1 ]; then $WAT stop --all >/dev/null 2>&1 || :; fi
  rm -f "$T/RODANDO"
  if [ -n "$DIFF" ]; then rm -f -- "$DIFF"; fi
}
exec 9<"$PUB/rodada.lock" || exit 2
flock -x 9 || exit 2
MARCA=$(mktemp "$T/.rodando.XXXXXX") || exit 2
if ! printf '%s %s\n' "$ID" "$(date -Iseconds)" > "$MARCA" || ! mv -fT "$MARCA" "$T/RODANDO"; then
  rm -f "$MARCA"
  exit 2
fi
trap limpa_rodada EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM
# O prep pode ter publicado um head entre a seleção do job e este lock.
SHA_PRONTO=$(cut -d' ' -f1 "$PUB/pronto" 2>/dev/null)
HEAD_ATUAL=$(cat "$PUB/head" 2>/dev/null || printf '%s' "$SHA_PRONTO")
exec 9<&-
if [ "$SHA_PRONTO" != "$SHA" ] || [ "$HEAD_ATUAL" != "$SHA" ]; then
  python3 - "$ID" "$SHA" <<'PY'
import json, sys
msg = "clube local fora: head do job não está mais pronto"
with open("rodada.json", "w") as f:
    json.dump(dict(id=sys.argv[1], sha=sys.argv[2], erro=msg), f, ensure_ascii=False)
print(msg, file=sys.stderr)
PY
  exit 3
fi
[[ "$SHA" =~ ^[a-f0-9]{40}$ ]] || { echo "o job precisa do SHA completo (40 hex)" >&2; exit 2; }
DIFF=$(mktemp "$R/.diff.XXXXXX") || exit 2
python3 - "$JOB" "$T" > "$DIFF" <<'PY' || exit 2
import json, os, stat, sys
from pathlib import Path

with open(sys.argv[1], encoding="utf-8") as f:
    diff = json.load(f).get("diff")
limite = 1024 * 1024
try:
    if diff is None:
        diff = ""
    elif isinstance(diff, list) and all(isinstance(a, str) and len(a.splitlines()) == 1 for a in diff):
        diff = "\n".join(diff)
    elif not isinstance(diff, str):
        raise ValueError
    elif diff.startswith("/") and "\n" not in diff:
        raiz = Path(sys.argv[2]).resolve(strict=True)
        caminho = Path(diff).resolve(strict=True)
        if not caminho.is_relative_to(raiz):
            raise ValueError
        with os.fdopen(os.open(caminho, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
            aberto = Path(f"/proc/self/fd/{f.fileno()}").resolve(strict=True)
            if aberto != caminho or not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                raise ValueError
            diff = f.read(limite + 1).decode("utf-8")
    if len(diff.encode("utf-8")) > limite or "\0" in diff:
        raise ValueError
except (OSError, ValueError, RuntimeError):
    sys.exit("diff inválido: use uma lista de caminhos ou um arquivo regular dentro de /testers (até 1 MiB)")
if diff.strip():
    print(diff)
PY
if [ -s "$DIFF" ]; then
  FOCO_ARGS=(--arquivos-de "$DIFF")
else
  rm -f -- "$DIFF"
  DIFF=
fi
export PATH="$O/node/bin:$PATH" WAT_HOME="$R/.wat-home" WAT_PLAYWRIGHT="$O/wat-pw" PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
PLUGIN=$O/wat/plugins/web-agent-testers; WATJS=$PLUGIN/scripts/wat.ts; WAT="node $WATJS"
set -a; . "$PUB/contas.env"; set +a
T0=$(date +%s); echo "rodada $ID head $SHA personas: $PERSONAS ($(date '+%F %T'))"

# métricas do contêiner a cada 5 s (cgroup v2) e load do Nonve
( echo "epoch,mem_bytes,cpu_usec,load1"
  while :; do echo "$(date +%s),$(cat /sys/fs/cgroup/memory.current 2>/dev/null),$(awk '/usage_usec/{print $2}' /sys/fs/cgroup/cpu.stat 2>/dev/null),$(cut -d' ' -f1 /proc/loadavg)"; sleep 5; done
) > metrics.csv & MET=$!

node $B/fwd.mjs 8080 clube 8080 > fwd.log 2>&1 & FWD=$!
. "$B/saude.sh" || exit 2
clube_ok "$ID" "$SHA" "$R/rodada.json" || exit "$?"
WAT_ATIVO=1

mkdir -p web-agent-testers/fixtures
cat > web-agent-testers/accounts.json <<'JSON'
{ "membro": { "email": { "env": "CONTA_MEMBRO_EMAIL" }, "password": { "env": "CONTA_MEMBRO_SENHA" } },
  "admin": { "email": { "env": "CONTA_ADMIN_EMAIL" }, "password": { "env": "CONTA_ADMIN_SENHA" } } }
JSON
$WAT setup --check > setup-check.txt 2>&1; echo "setup --check rc=$?"
sed "s#\${CLAUDE_PLUGIN_ROOT}#$PLUGIN#g" $O/web-tester.md > brief-tester.md
cat >> brief-tester.md <<'TXT'

## Clube local (regras desta rodada)
- Escreva o report.md em português do Brasil. Para cada problema dê uma gravidade sugerida: P0 (quebra o site, perde
  dado ou fura segurança), P1 (impede o objetivo da persona), P2 (atrapalha, tem contorno), P3 (detalhe visual ou de texto).
- Este é um clube de TESTE sem internet. Vídeos (YouTube/Mux), imagens e links de fora (example.com, lojas), atualização
  ao vivo (/realtime) e envio de arquivos (/storage) não funcionam aqui de propósito. Não reporte isso como problema do
  clube: cite numa linha "limites do ambiente" no fim do relatório.
- O clube escreve tudo em minúsculas e fala na 1ª pessoa do dono: isso é intencional.
- Assinatura: pare antes de qualquer pagamento (o checkout é de teste e não completa aqui).
- Criar conta: só com e-mail inventado @testadores.invalid. A confirmação chega no Mailpit local (/__mail/); siga o ponto de parada da missão.
TXT

pids=()
for p in $PERSONAS; do
  rc=0
  FOCO_P=$(python3 "$B/monta_foco.py" --persona "$p" --pr "$PR" --sha "$SHA" "${FOCO_ARGS[@]}" --extra="$FOCO") || rc=$?
  if [ "$rc" -eq 3 ]; then echo "persona $p pulada: o diff não toca telas mapeadas"; continue; fi
  [ "$rc" -eq 0 ] || { echo "não foi possível montar o foco de $p" >&2; exit 2; }
  mkdir -p "web-agent-testers/runs/$p"
  ALLOWED="Bash(node $WATJS:*),Read(web-agent-testers/runs/$p/**),Read(web-agent-testers/traces/**),Read(web-agent-testers/tests/**),Read(web-agent-testers/fixtures/**),Write(web-agent-testers/runs/$p/**)"
  PROMPT="Site: http://localhost:8080
Persona: $p
What the user wants checked: $FOCO_P
The wat command: node $WATJS"
  ( python3 $B/pi_agent.py --pi "$O/pi/node_modules/.bin/pi" --model "$MODEL" --thinking "$THINK" --base-url http://llm:8317/v1 \
      --results-root "$T/out" --max-turns "$MAXT" --timeout "$TO" --allowed "$ALLOWED" --system-prompt-file brief-tester.md \
      --events "web-agent-testers/runs/$p/agent-events.jsonl" --prompt "$PROMPT" \
      > "web-agent-testers/runs/$p/agent-output.json" 2> "web-agent-testers/runs/$p/agent-errors.txt"
    echo "persona $p terminou rc=$? em $(( $(date +%s) - T0 )) s" ) &
  pids+=($!); sleep 20   # espaça a abertura dos navegadores
done
if [ "${#pids[@]}" -eq 0 ]; then echo "rodada $ID pulada: nenhuma persona a executar"; exit 0; fi
wait "${pids[@]}"
$WAT stop --all >/dev/null 2>&1
T1=$(date +%s)

# coordenador: junta os relatórios (passo 5 da skill test-site)
mkdir -p web-agent-testers/junta
cat > brief-coord.md <<'TXT'
Você coordena testadores de um site. Eles já terminaram. Leia web-agent-testers/runs/<persona>/report.md de cada persona
(e, se precisar, os prints citados) e escreva web-agent-testers/junta/REPORT.md em português do Brasil:
1. Uma linha: o site, a data, as personas e seus aparelhos.
2. Os problemas, do mais grave ao menos grave. Junte o mesmo problema visto por várias personas numa entrada e diga quem viu.
   Cada entrada: id curto (A1, A2...), gravidade sugerida (P0-P3), o que acontece, onde (endereço), em quais aparelhos,
   os passos, o caminho do print e quão seguro o testador estava. Não invente nada que não esteja nos relatórios.
3. O que funciona bem, em duas ou três linhas. 4. Os testes: uma linha por arquivo de web-agent-testers/tests/.
5. Limites do ambiente citados pelos testadores, numa lista à parte (não são problemas do clube).
TXT
python3 $B/pi_agent.py --pi "$O/pi/node_modules/.bin/pi" --model "$MODEL" --thinking "$THINK" --base-url http://llm:8317/v1 \
  --results-root "$T/out" --max-turns 60 --timeout 900 --allowed "Read(web-agent-testers/runs/**),Read(web-agent-testers/tests/**),Read(web-agent-testers/traces/**),Write(web-agent-testers/junta/**)" \
  --system-prompt-file brief-coord.md --events web-agent-testers/junta/agent-events.jsonl \
  --prompt "Junte os relatórios das personas $PERSONAS no REPORT.md." > web-agent-testers/junta/agent-output.json 2> web-agent-testers/junta/agent-errors.txt
cp -f web-agent-testers/junta/REPORT.md web-agent-testers/REPORT.md 2>/dev/null
$WAT report > report.txt 2>&1; echo "wat report rc=$?"
T2=$(date +%s)

# Replay sem modelo dos testes compilados. Regressão candidata e ausência de testes não abortam o resumo.
python3 "$B/compilados.py" guardar --rodada "$R" --alvo "$ALVO" --sha "$SHA" --rodada-id "$ID" || echo "guardar compilados rc=$?"
RESULTADOS="$T/out" PRONTO="$PUB/pronto" bash "$B/replay.sh" --sha-novo "$SHA" --alvo "$ALVO" --de "$ALVO/$SHA" --estabilidade 5 --id "$ID-estab" || echo "estabilidade rc=$?"
RESULTADOS="$T/out" PRONTO="$PUB/pronto" bash "$B/replay.sh" --sha-novo "$SHA" --alvo "$ALVO" ${DIFF:+--diff "$DIFF"} --id "$ID" || echo "replay rc=$?"
T3=$(date +%s)
python3 "$B/resumo.py" "$R" "$ID" "$SHA" "$T0" "$T1" "$T2" "$T3" || exit 1
echo "rodada $ID terminou em $(( $(date +%s) - T0 )) s"
