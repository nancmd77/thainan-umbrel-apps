#!/usr/bin/env python3
"""Publica o resultado do dia do Horizon em arquivos estáticos (só biblioteca padrão).

Uso: publicar.py <resultado.json> <summary.md ou ""> <pasta www/horizon> [limiar]
Gera na pasta:
  hoje.json                 itens do dia, prontos pro Radar (nota 0-10, útil = nota >= limiar)
  hoje.md                   briefing em Markdown do Horizon (cópia do summary do dia)
  index.html                página simples com o Markdown
  dias/horizon-AAAA-MM-DD.json e .md   histórico (mantém os últimos DIAS_HISTORICO dias)
Escrita atômica (arquivo .tmp + os.replace): quem lê nunca pega arquivo pela metade.
"""
import html
import json
import os
import re
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

BRT = ZoneInfo("America/Sao_Paulo")
DIAS_HISTORICO = int(os.environ.get("HORIZON_DIAS_HISTORICO", "30"))
ONDE = {"homelab", "skill_hark", "mcp", "agentes", "pi", "n8n", "video", "engenharia_reversa", "ui", "vibe_coding", "nenhum"}
INSTALACAO = {"app_umbrel", "skill", "mcp", "cli", "extensao_pi", "lib", "so_ler", "nenhum"}


def _num(v):
    try:
        return int(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def _fonte(it):
    meta = it.get("meta") or {}
    cat = meta.get("category")
    if cat == "skill-leaderboard":
        return "skill-leaderboard"
    if it.get("fonte") == "hackernews":
        return "hackernews"
    if cat == "github-trending":
        return "github-trending"
    return it.get("fonte") or "outra"


def _repo(url):
    m = re.match(r"https?://github\.com/([\w.-]+/[\w.-]+)/?$", str(url or ""))
    return m.group(1) if m else None


def _blocos(it):
    enr = it.get("enriquecido") or {}
    arts = enr.get("artifacts") or {}
    art = arts.get("pt-BR") or next(iter(arts.values()), {}) if arts else {}
    return {b.get("id"): (b.get("content") or "").strip() for b in (art.get("blocks") or []) if b.get("id")}


def item(it, limiar):
    an = ((it.get("processing") or {}).get("analysis")) or {}
    meta = it.get("meta") or {}
    tags = [str(t) for t in (an.get("tags") or [])]
    nota = an.get("score")
    nota = float(nota) if isinstance(nota, (int, float)) else None
    onde = tags[0] if tags and tags[0] in ONDE else "nenhum"
    inst = tags[1] if len(tags) > 1 and tags[1] in INSTALACAO else "nenhum"
    b = _blocos(it)
    fonte = _fonte(it)
    out = {
        "repo": _repo(it.get("url")),
        "titulo": it.get("titulo"),
        "url": it.get("url"),
        "fonte": fonte,
        "periodo": meta.get("trending_period"),
        "linguagem": meta.get("language"),
        "estrelas_periodo": _num(meta.get("stars_period")),
        "estrelas_total": _num(meta.get("stars_total")),
        "nota": nota,
        "util": nota is not None and nota >= limiar,
        "onde": onde,
        "tipo_instalacao": inst,
        "tags": tags,
        "ja_tem": "ja_tem" in tags,
        "porque": (an.get("reason") or "").strip(),
        "resumo": (an.get("summary") or "").strip(),
        "pra_que_serve": b.get("pra_que_serve") or None,
        "onde_encaixa": b.get("onde_encaixa") or None,
        "como_instalar": b.get("tipo_de_instalacao") or None,
        "ressalvas": b.get("ressalvas") or None,
    }
    if fonte == "skill-leaderboard":
        out["skill_rank"] = meta.get("skill_rank")
    if fonte == "hackernews":
        out["hn_pontos"] = meta.get("score")
        out["hn_link"] = meta.get("discussion_url")
    return out


def _ordem(i):
    return (-(i["nota"] if i["nota"] is not None else -1), -(i["estrelas_periodo"] or 0), i["titulo"] or "")


def _tokens(md):
    m = re.search(r"◈\s*([\d.,]+k?)\s*tokens", md or "")
    return m.group(1) if m else None


# ---------- Markdown -> HTML (subconjunto usado pelo briefing do Horizon; todo o resto é escapado) ----------
_ANCORA = re.compile(r'^<a id="([\w-]+)"></a>$')


def _inline(t):
    t = t.replace("「", "").replace("」", "")  # colchetes CJK do template do Horizon
    t = html.escape(t, quote=True)
    t = re.sub(r"`([^`]+)`", r"<code>\1</code>", t)
    t = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", t)

    def link(m):
        txt, url = m.group(1), m.group(2)
        if not re.match(r"^(https?://|#)", html.unescape(url)):
            return m.group(0)
        ext = "" if url.startswith("#") else ' target="_blank" rel="noreferrer noopener"'
        return f'<a href="{url}"{ext}>{txt}</a>'

    return re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", link, t)


def md_html(md):
    out, par, lista = [], [], None

    def fecha_par():
        if par:
            out.append("<p>" + "<br>".join(_inline(x) for x in par) + "</p>")
            par.clear()

    def fecha_lista():
        nonlocal lista
        if lista:
            out.append(f"</{lista}>")
            lista = None

    for bruta in (md or "").splitlines():
        l = bruta.rstrip()
        s = l.strip()
        a = _ANCORA.match(s)
        if a:
            fecha_par(); fecha_lista()
            out.append(f'<a id="{a.group(1)}"></a>')
            continue
        if not s:
            fecha_par(); fecha_lista()
            continue
        h = re.match(r"^(#{1,4})\s+(.*)$", s)
        if h:
            fecha_par(); fecha_lista()
            n = len(h.group(1))
            out.append(f"<h{n}>{_inline(h.group(2))}</h{n}>")
            continue
        if re.fullmatch(r"-{3,}|\*{3,}", s):
            fecha_par(); fecha_lista()
            out.append("<hr>")
            continue
        if s.startswith(">"):
            fecha_par(); fecha_lista()
            out.append(f"<blockquote>{_inline(s.lstrip('> ').rstrip())}</blockquote>")
            continue
        ol = re.match(r"^\d+\.\s+(.*)$", s)
        ul = re.match(r"^[-*]\s+(.*)$", s)
        if ol or ul:
            fecha_par()
            tipo = "ol" if ol else "ul"
            if lista != tipo:
                fecha_lista()
                out.append(f"<{tipo}>")
                lista = tipo
            out.append(f"<li>{_inline((ol or ul).group(1))}</li>")
            continue
        fecha_lista()
        par.append(s)
    fecha_par(); fecha_lista()
    return "\n".join(out)


PAGINA = """<!doctype html>
<html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Horizon do dia · {dia}</title>
<style>
body{{margin:0;background:#101114;color:#e8e8ea;font:17px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}}
main{{max-width:860px;margin:0 auto;padding:28px 20px 80px}}
a{{color:#8ab4ff}} h1{{font-size:30px;line-height:1.2}} h2{{font-size:24px;margin-top:40px}} h3{{font-size:20px;margin-top:32px}}
code{{background:#1d1f25;padding:1px 5px;font-size:15px}} hr{{border:0;border-top:1px solid #2a2d35;margin:28px 0}}
blockquote{{margin:0;padding:8px 14px;border-left:3px solid #3a3f4b;color:#b9bcc4}}
.topo{{color:#b9bcc4;font-size:15px}} li{{margin:2px 0}}
</style></head><body><main>
<p class="topo">Gerado em {gerado} (Brasília) · {uteis} úteis de {itens} · dados em <a href="hoje.json">hoje.json</a> · <a href="hoje.md">hoje.md</a> · <a href="status.json">status</a></p>
{corpo}
</main></body></html>
"""


def grava(caminho, texto):
    tmp = caminho + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(texto)
    os.replace(tmp, caminho)


def publicar(resultado, summary, pasta, limiar=7.0, agora=None):
    agora = agora or datetime.now(BRT)
    dia = agora.strftime("%Y-%m-%d")
    with open(resultado, encoding="utf-8") as f:
        r = json.load(f)
    md = ""
    if summary and os.path.exists(summary):
        with open(summary, encoding="utf-8") as f:
            md = f.read()
    itens = sorted((item(i, limiar) for i in r.get("itens") or []), key=_ordem)
    res = r.get("resumo") or {}
    doc = {
        "dia": dia,
        "gerado": agora.strftime("%Y-%m-%d %H:%M"),
        "fuso": "America/Sao_Paulo",
        "limiar": limiar,
        "modelo": os.environ.get("HORIZON_MODELO"),
        "versao_app": os.environ.get("HORIZON_APP_VERSAO"),
        "resumo": {
            "itens": len(itens),
            "uteis": sum(1 for i in itens if i["util"]),
            "segundos": res.get("segundos"),
            "tokens": _tokens(md),
            "fontes": res.get("source_counts"),
            "por_fonte": {k: sum(1 for i in itens if i["fonte"] == k) for k in sorted({i["fonte"] for i in itens})},
            "run_id": res.get("run_id"),
        },
        "itens": itens,
    }
    os.makedirs(os.path.join(pasta, "dias"), exist_ok=True)
    js = json.dumps(doc, ensure_ascii=False, indent=1)
    grava(os.path.join(pasta, "dias", f"horizon-{dia}.json"), js)
    grava(os.path.join(pasta, "hoje.json"), js)
    grava(os.path.join(pasta, "dias", f"horizon-{dia}.md"), md)
    grava(os.path.join(pasta, "hoje.md"), md)
    corpo = md_html(md) if md.strip() else "<h1>Horizon do dia</h1><p>O briefing em Markdown não saiu nesta rodada; os itens estão em hoje.json.</p>"
    grava(os.path.join(pasta, "index.html"), PAGINA.format(dia=dia, gerado=doc["gerado"], uteis=doc["resumo"]["uteis"],
                                                           itens=doc["resumo"]["itens"], corpo=corpo))
    # histórico: só os últimos DIAS_HISTORICO dias
    dias = sorted({n[8:18] for n in os.listdir(os.path.join(pasta, "dias")) if re.fullmatch(r"horizon-\d{4}-\d{2}-\d{2}\.(json|md)", n)})
    for velho in dias[:-DIAS_HISTORICO] if DIAS_HISTORICO > 0 else []:
        for ext in ("json", "md"):
            p = os.path.join(pasta, "dias", f"horizon-{velho}.{ext}")
            if os.path.exists(p):
                os.remove(p)
    return doc


if __name__ == "__main__":
    if len(sys.argv) < 4:
        sys.exit(__doc__)
    d = publicar(sys.argv[1], sys.argv[2], sys.argv[3], float(sys.argv[4]) if len(sys.argv) > 4 else 7.0)
    print(json.dumps({"dia": d["dia"], **d["resumo"]}, ensure_ascii=False))
