#!/bin/bash
# Uma rodada de testadores (Explore-Compile-Replay) contra o clube local. Chamado pelo testers.sh com o JSON do job.
# Explore: um Pi por persona (pi_agent.py) usando só o wat. Compile: o wat grava trace + teste Playwright por caminho.
# Replay: os testes compilados rodam de novo SEM modelo. Depois um Pi coordenador junta os relatórios no REPORT.md.
set -u
JOB=$1; T=/testers; O=/opt/t/atual; B=/app-bin
j() { python3 -c 'import json,sys;d=json.load(open(sys.argv[1]));v=d.get(sys.argv[2],sys.argv[3]);print(" ".join(v) if isinstance(v,list) else v)' "$JOB" "$1" "$2"; }
ID=$(j id rodada); SHA=$(j sha ""); PERSONAS=$(j personas "visitante membro admin")
FOCO=$(j foco "o caminho principal do clube"); MAXT=$(j max_turns 150); TO=$(j timeout_s 1800)
MODEL=$(j model cliproxy/gpt-6.2-sol); THINK=$(j thinking medium)
echo "$ID" | grep -Eq '^[A-Za-z0-9._-]+$' || { echo "id inválido"; exit 2; }
R=$T/out/$ID; mkdir -p "$R" && cd "$R" || exit 2
export PATH="$O/node/bin:$PATH" WAT_HOME="$R/.wat-home" WAT_PLAYWRIGHT="$O/wat-pw" PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
PLUGIN=$O/wat/plugins/web-agent-testers; WATJS=$PLUGIN/scripts/wat.ts; WAT="node $WATJS"
set -a; . /run-pub/contas.env; set +a
T0=$(date +%s); echo "rodada $ID head $SHA personas: $PERSONAS ($(date '+%F %T'))"

# métricas do contêiner a cada 5 s (cgroup v2) e load do Nonve
( echo "epoch,mem_bytes,cpu_usec,load1"
  while :; do echo "$(date +%s),$(cat /sys/fs/cgroup/memory.current 2>/dev/null),$(awk '/usage_usec/{print $2}' /sys/fs/cgroup/cpu.stat 2>/dev/null),$(cut -d' ' -f1 /proc/loadavg)"; sleep 5; done
) > metrics.csv & MET=$!

node $B/fwd.mjs 8080 clube 8080 > fwd.log 2>&1 & FWD=$!
trap 'kill $MET $FWD 2>/dev/null; $WAT stop --all >/dev/null 2>&1' EXIT
for i in $(seq 1 30); do python3 -c 'import urllib.request;urllib.request.urlopen("http://localhost:8080/",timeout=3)' 2>/dev/null && break; sleep 2; done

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
- Criar conta: só com e-mail inventado @example.com. A confirmação vai pra uma caixa de teste que você não lê: pare ali.
TXT

pids=()
for p in $PERSONAS; do
  mkdir -p "web-agent-testers/runs/$p"
  ALLOWED="Bash(node $WATJS:*),Read(web-agent-testers/runs/$p/**),Read(web-agent-testers/traces/**),Read(web-agent-testers/tests/**),Read(web-agent-testers/fixtures/**),Write(web-agent-testers/runs/$p/**)"
  PROMPT="Site: http://localhost:8080
Persona: $p
What the user wants checked: $FOCO
The wat command: node $WATJS"
  ( python3 $B/pi_agent.py --pi "$O/pi/node_modules/.bin/pi" --model "$MODEL" --thinking "$THINK" --base-url http://llm:8317/v1 \
      --max-turns "$MAXT" --timeout "$TO" --allowed "$ALLOWED" --system-prompt-file brief-tester.md \
      --events "web-agent-testers/runs/$p/agent-events.jsonl" --prompt "$PROMPT" \
      > "web-agent-testers/runs/$p/agent-output.json" 2> "web-agent-testers/runs/$p/agent-errors.txt"
    echo "persona $p terminou rc=$? em $(( $(date +%s) - T0 )) s" ) &
  pids+=($!); sleep 20   # espaça a abertura dos navegadores
done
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
  --max-turns 60 --timeout 900 --allowed "Read(web-agent-testers/runs/**),Read(web-agent-testers/tests/**),Read(web-agent-testers/traces/**),Write(web-agent-testers/junta/**)" \
  --system-prompt-file brief-coord.md --events web-agent-testers/junta/agent-events.jsonl \
  --prompt "Junte os relatórios das personas $PERSONAS no REPORT.md." > web-agent-testers/junta/agent-output.json 2> web-agent-testers/junta/agent-errors.txt
cp -f web-agent-testers/junta/REPORT.md web-agent-testers/REPORT.md 2>/dev/null
$WAT report > report.txt 2>&1; echo "wat report rc=$?"
T2=$(date +%s)

# Replay sem modelo dos testes compilados
ln -sfn "$O/wat-pw/node_modules" node_modules
cat > replay.config.mjs <<'CFG'
export default { testDir: "web-agent-testers/tests", workers: 1, retries: 0, timeout: 120000,
  reporter: [["list"], ["json", { outputFile: "replay.json" }]], use: { trace: "off", baseURL: "http://localhost:8080" } };
CFG
if ls web-agent-testers/tests/*.ts >/dev/null 2>&1; then
  BASE_URL=http://localhost:8080 timeout 1500 node "$O/wat-pw/node_modules/@playwright/test/cli.js" test -c replay.config.mjs > replay.txt 2>&1
  echo "replay rc=$?"
else echo "replay: nenhum teste compilado"; fi
T3=$(date +%s)
python3 - "$R" "$ID" "$SHA" "$T0" "$T1" "$T2" "$T3" <<'PY'
import json, sys, os, glob, csv
r, idr, sha, t0, t1, t2, t3 = sys.argv[1], sys.argv[2], sys.argv[3], *map(int, sys.argv[4:])
out = {"id": idr, "sha": sha, "explorar_s": t1 - t0, "juntar_s": t2 - t1, "replay_s": t3 - t2, "total_s": t3 - t0, "personas": {}}
for f in glob.glob(f"{r}/web-agent-testers/runs/*/agent-output.json"):
    p = f.split("/")[-2]
    try: d = json.loads(open(f).read().strip().splitlines()[-1])
    except Exception as e: d = {"erro": str(e)}
    out["personas"][p] = {k: d.get(k) for k in ("subtype", "num_turns", "duration_ms", "usage")}
    out["personas"][p]["caminhos"] = len(glob.glob(f"{r}/web-agent-testers/traces/*{p}*")) or None
rows = list(csv.DictReader(open(f"{r}/metrics.csv")))
mem = [int(x["mem_bytes"]) for x in rows if x.get("mem_bytes", "").isdigit()]
cpu = [(int(b["cpu_usec"]) - int(a["cpu_usec"])) / 1e6 / max(1, int(b["epoch"]) - int(a["epoch"]))
       for a, b in zip(rows, rows[1:]) if a.get("cpu_usec", "").isdigit() and b.get("cpu_usec", "").isdigit()]
load = [float(x["load1"]) for x in rows if x.get("load1")]
try: peak = int(open("/sys/fs/cgroup/memory.peak").read())
except Exception: peak = None
out["recursos"] = {"mem_pico_mb": round(max(mem) / 2**20) if mem else None, "mem_peak_cgroup_mb": round(peak / 2**20) if peak else None,
                   "cpu_pico_nucleos": round(max(cpu), 2) if cpu else None, "cpu_media_nucleos": round(sum(cpu) / len(cpu), 2) if cpu else None,
                   "load_nonve_max": max(load) if load else None}
try:
    rep = json.load(open(f"{r}/replay.json")); st = rep.get("stats", {})
    out["replay"] = {"ok": st.get("expected"), "falhou": st.get("unexpected"), "instavel": st.get("flaky"), "pulado": st.get("skipped")}
except Exception: out["replay"] = None
out["testes"] = sorted(os.path.basename(x) for x in glob.glob(f"{r}/web-agent-testers/tests/*"))
json.dump(out, open(f"{r}/rodada.json", "w"), indent=1, ensure_ascii=False)
print(json.dumps(out, ensure_ascii=False)[:1500])
PY
echo "rodada $ID terminou em $(( $(date +%s) - T0 )) s"
