#!/usr/bin/env python3
"""Roda o Horizon uma vez com o perfil repos-stack e exporta todos os itens pontuados.

Uso (dentro do checkout do Horizon, com `uv run`):
  HORIZON_PATH=<pasta com data/config.json e profiles/> CLIPROXY_BASE_URL=... CLIPROXY_KEY_FILE=... \
    uv run python rodar.py
Saída: <HORIZON_PATH>/data/resultado.json (todos os itens com nota, porquê, tags e blocos) e
o Markdown do dia em data/summaries/.
Extra: injeta o top 15 da semana do Skill Leaderboard (CSV) como itens, porque o Horizon não tem fonte CSV.
"""
import asyncio, csv, io, json, os, sys, time, urllib.request
from datetime import datetime, timezone
from pathlib import Path

WS = Path(os.environ.get("HORIZON_PATH", ".")).resolve()
sys.path.insert(0, os.environ.get("HORIZON_SRC", "/app"))
os.chdir(WS)
key_file = os.environ.get("CLIPROXY_KEY_FILE")
if key_file and not os.environ.get("CLIPROXY_API_KEY"):
    os.environ["CLIPROXY_API_KEY"] = Path(key_file).read_text().strip()

from src.mcp.service import HorizonPipelineService  # noqa: E402
from src.orchestrator import HorizonOrchestrator  # noqa: E402
from src.models import ContentItem, SourceType  # noqa: E402

CSV_URL = "https://www.skillleaderboard.com/weekly/stars/data.csv"


def skill_items(limit=15):
    try:
        raw = urllib.request.urlopen(urllib.request.Request(CSV_URL, headers={"User-Agent": "Mozilla/5.0"}), timeout=30).read().decode()
    except Exception as exc:  # fonte opcional
        print("skill leaderboard falhou:", exc, file=sys.stderr)
        return []
    try:  # formato inesperado só descarta esta fonte, nunca a rodada
        rows = [r for r in csv.DictReader(io.StringIO(raw))
                if (r.get("Week ending") or "").strip() and (r.get("Repository") or "").strip().count("/") == 1
                and str(r.get("Rank") or "").strip().isdigit()]
        if not rows:
            return []
        semana = max(r["Week ending"] for r in rows)
        rows = sorted((r for r in rows if r["Week ending"] == semana), key=lambda r: int(r["Rank"]))[:limit]
    except Exception as exc:
        print("skill leaderboard com formato inesperado:", exc, file=sys.stderr)
        return []
    out = []
    for r in rows:
        try:
            ganho = int(str(r.get("Net gain") or "0").replace(",", "") or 0)
        except ValueError:
            ganho = 0
        repo = r["Repository"].strip()
        out.append(ContentItem(
            id=f"skillleaderboard:weekly:{semana}:{repo}",
            source_type=SourceType.GITHUB,
            title=repo,
            url=f"https://github.com/{repo}",
            content=(f"Skill/plugin de agente de IA em alta no Skill Leaderboard (semana até {semana}).\n"
                     f"Repositório: {repo}\nCategoria: {r.get('Category')}\n"
                     f"Estrelas: {r.get('Ending stars')} (+{ganho} na semana)"),
            author=repo.split("/")[0],
            published_at=datetime.now(timezone.utc),
            profile="repos-stack",
            metadata={"category": "skill-leaderboard", "stars_period": ganho,
                      "stars_total": r.get("Ending stars"), "skill_rank": int(r["Rank"])},
        ))
    return out


# Repos que o nan já tem como skill (copiado de /workspace/tools/skills/fontes.json; arquivo ja_tem.json opcional no workspace)
JA_TEM = set()
try:
    JA_TEM = {x.lower() for x in json.load(open(WS / "ja_tem.json"))}
except Exception:
    pass

import re
from concurrent.futures import ThreadPoolExecutor


def _readme(repo):
    """Começo do README (sem badges/HTML), pra o modelo julgar pelo que o repo faz e não só pela frase do Trending."""
    for nome in ("HEAD/README.md", "HEAD/readme.md", "HEAD/README.MD", "HEAD/Readme.md", "HEAD/README.rst"):
        try:
            t = urllib.request.urlopen(urllib.request.Request(f"https://raw.githubusercontent.com/{repo}/{nome}",
                                       headers={"User-Agent": "Mozilla/5.0"}), timeout=15).read(60000).decode(errors="replace")
        except Exception:
            continue
        t = re.sub(r"<[^>]+>", " ", t)
        t = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", t)          # imagens/badges
        t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)        # links -> texto
        t = re.sub(r"```.*?```", " ", t, flags=re.S)             # blocos de código
        t = re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n", t)).strip()
        return t[:1400]
    return ""


def _enriquecer(items):
    alvo = []
    for it in items:
        url = str(it.url).rstrip("/")
        if "github.com/" in url:
            repo = url.split("github.com/")[-1]
            if repo.count("/") == 1:
                alvo.append((it, repo))
    if os.environ.get("HORIZON_README", "1") == "1":
        with ThreadPoolExecutor(12) as ex:
            textos = list(ex.map(lambda a: _readme(a[1]), alvo))
    else:
        textos = [""] * len(alvo)
    for (it, repo), txt in zip(alvo, textos):
        extra = ""
        if repo.lower() in JA_TEM:
            extra += "\nO nan JÁ TEM este repo instalado como skill."
        if txt:
            extra += "\nREADME (início):\n" + txt
        if extra:
            it.content = (it.content or "") + extra
    return items


_orig = HorizonOrchestrator.collect_for_digest


def _itens_votados(caminho):
    """Modo avaliação: só os repos que o nan votou (Serve/Não serve), sem mostrar o voto ao modelo."""
    out = []
    for a in json.load(open(caminho)):
        repo = a["repo"]
        out.append(ContentItem(
            id=f"voto:{repo}", source_type=SourceType.GITHUB, title=repo, url=f"https://github.com/{repo}",
            content=f"Repositório GitHub: {repo}\nDescrição: {a.get('desc') or ''}\nLinguagem: {a.get('lang') or ''}",
            author=repo.split("/")[0], published_at=datetime.now(timezone.utc), profile="repos-stack",
            metadata={"category": "avaliacao-votos"}))
    return out


async def _collect_with_skills(self, since):
    if os.environ.get("HORIZON_SO_VOTOS"):
        report, _ = await _orig(self, since)
        return report, _enriquecer(_itens_votados(os.environ["HORIZON_SO_VOTOS"]))
    report, items = await _orig(self, since)
    extra = skill_items()
    have = {str(i.url).rstrip("/").lower() for i in items}
    items = list(items) + [i for i in extra if str(i.url).rstrip("/").lower() not in have]
    return report, _enriquecer(items)

HorizonOrchestrator.collect_for_digest = _collect_with_skills


async def main():
    t0 = time.monotonic()
    svc = HorizonPipelineService(runs_root=WS / "data" / "mcp-runs")
    res = await svc.run_pipeline(save_to_horizon_data=True)
    run_id = res["run_id"]
    items = svc._read_stage_payload(run_id, "scored")
    try:
        enriched = {i["id"]: i for i in svc._read_stage_payload(run_id, "enriched")}
    except Exception:
        enriched = {}
    out = []
    for it in items:
        p = it.get("processing") or {}
        e = (enriched.get(it["id"]) or {}).get("processing") or {}
        out.append({
            "id": it["id"], "titulo": it["title"], "url": it["url"], "fonte": it["source_type"],
            "meta": it.get("metadata", {}), "processing": p, "enriquecido": e or None,
        })
    dur = time.monotonic() - t0
    resumo = {"run_id": run_id, "segundos": round(dur, 1), "itens": len(out),
              "score": res.get("score"), "filter": res.get("filter"), "enrich": res.get("enrich"),
              "summaries": [{k: s.get(k) for k in ("language", "summary_path", "published_path", "items_used")} for s in res.get("summaries", [])],
              "fetch_status": res["fetch"]["fetch_status"], "source_counts": res["fetch"].get("source_counts")}
    json.dump({"resumo": resumo, "itens": out}, open(WS / "data" / "resultado.json", "w"), ensure_ascii=False, indent=1, default=str)
    print(json.dumps(resumo, ensure_ascii=False, default=str)[:3000])

asyncio.run(main())
