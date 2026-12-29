import json, sys, os, glob, csv, math
r, idr, sha, t0, t1, t2, t3 = sys.argv[1], sys.argv[2], sys.argv[3], *map(int, sys.argv[4:])
out = {"id": idr, "sha": sha, "explorar_s": t1 - t0, "juntar_s": t2 - t1, "replay_s": t3 - t2, "total_s": t3 - t0, "personas": {}}
for f in glob.glob(f"{r}/web-agent-testers/runs/*/agent-output.json"):
    p = f.split("/")[-2]
    try: d = json.loads(open(f).read().strip().splitlines()[-1])
    except Exception as e: d = {"erro": str(e)}
    out["personas"][p] = {k: d.get(k) for k in ("subtype", "num_turns", "duration_ms", "usage")}
    out["personas"][p]["caminhos"] = len(glob.glob(f"{r}/web-agent-testers/traces/*{p}*")) or None
sem_amostra = "sem amostra"

def numero(valor, tipo):
    try:
        n = tipo(valor)
        return n if math.isfinite(n) and n >= 0 else None
    except (ValueError, TypeError, OverflowError):
        return None

with open(f"{r}/metrics.csv") as f:
    rows = list(csv.DictReader(f))
mem, load, cpu = [], [], []
anterior = None
contador_voltou = False
ultimo_cpu = None
for row in rows:
    epoch = numero(row.get("epoch"), int)
    m = numero(row.get("mem_bytes"), int)
    l = numero(row.get("load1"), float)
    c = numero(row.get("cpu_usec"), int)
    if epoch is not None:
        if m is not None:
            mem.append(m)
        if l is not None:
            load.append(l)
    if epoch is None or c is None:
        anterior = None
        continue
    if ultimo_cpu is not None and c < ultimo_cpu:
        contador_voltou = True
    ultimo_cpu = c
    if anterior is not None:
        ts, uso = anterior
        if epoch > ts and c >= uso:
            cpu.append((c - uso) / 1e6 / (epoch - ts))
    anterior = (epoch, c)
if contador_voltou:
    cpu.clear()
try:
    with open("/sys/fs/cgroup/memory.peak") as f:
        peak = numero(f.read(), int)
except OSError:
    peak = None
out["recursos"] = {
    "mem_pico_mb": round(max(mem) / 2**20) if len(mem) >= 2 else sem_amostra,
    "mem_peak_cgroup_mb": round(peak / 2**20) if len(mem) >= 2 and peak is not None else sem_amostra,
    "cpu_pico_nucleos": round(max(cpu), 2) if cpu else sem_amostra,
    "cpu_media_nucleos": round(sum(cpu) / len(cpu), 2) if cpu else sem_amostra,
    "load_nonve_max": max(load) if len(load) >= 2 else sem_amostra,
}
try:
    rep = json.load(open(f"{r}/replay.json")); st = rep.get("stats", {})
    out["replay"] = {"ok": st.get("expected"), "falhou": st.get("unexpected"), "instavel": st.get("flaky"), "pulado": st.get("skipped")}
except Exception: out["replay"] = None
out["testes"] = sorted(os.path.basename(x) for x in glob.glob(f"{r}/web-agent-testers/tests/*"))
json.dump(out, open(f"{r}/rodada.json", "w"), indent=1, ensure_ascii=False)
print(json.dumps(out, ensure_ascii=False)[:1500])
