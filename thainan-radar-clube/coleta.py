"""Coleta do radar: um adaptador por tipo de fonte, todos devolvem itens no mesmo formato.

Item = dict(titulo, url, resumo_fonte, data (datetime UTC ou None), fonte, tema, peso,
            oficial, social (int), midia (lista de dicts), extra (dict))
"""
from __future__ import annotations

import html
import json
import os
import re
import time
from datetime import datetime, timezone, timedelta
from urllib.parse import urlparse, urlunparse, parse_qsl, urlencode, unquote

import logging

import feedparser
import httpx

# Scrapling saiu na 0.3.1 (decisão do nan 24/12 00:07): página que barra o httpx é lida pela busca do FreeLLMAPI
# (Exa/Keenable devolvem o texto da própria página quando a consulta é a URL), ver ler_via_busca.
logging.getLogger("trafilatura").setLevel(logging.ERROR)

PROXY = os.environ.get("RADAR_PROXY", "socks5://localhost:1055")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36 radar-clube/0.1")

_client = None


def cliente() -> httpx.Client:
    global _client
    if _client is None:
        _client = httpx.Client(proxy=PROXY or None, timeout=25, follow_redirects=True,
                               headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.8,pt-BR;q=0.6"})
    return _client


def agora() -> datetime:
    return datetime.now(timezone.utc)


# ---------------- utilidades ----------------
RASTREIO = re.compile(r"^(utm_|fbclid|gclid|ref$|ref_src|mc_|cmpid|ito|icid|guccounter|taid|smid)")


def url_canonica(u: str) -> str:
    try:
        p = urlparse(u.strip())
    except Exception:
        return u
    q = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=False) if not RASTREIO.match(k.lower())]
    host = (p.netloc or "").lower().removeprefix("www.").removeprefix("m.")
    path = re.sub(r"/+$", "", p.path or "")
    return urlunparse(("https", host, path, "", urlencode(sorted(q)), ""))


def limpa_html(s: str | None) -> str:
    if not s:
        return ""
    s = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", s, flags=re.S | re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def _data_feed(e) -> datetime | None:
    for k in ("published_parsed", "updated_parsed", "created_parsed"):
        t = e.get(k)
        if t:
            return datetime(*t[:6], tzinfo=timezone.utc)
    return None


def _img_feed(e) -> str | None:
    for k in ("media_content", "media_thumbnail"):
        for m in e.get(k) or []:
            u = m.get("url")
            if u and (m.get("medium") in (None, "image") or re.search(r"\.(jpe?g|png|webp)", u, re.I)):
                return u
    for l in e.get("links") or []:
        if l.get("rel") == "enclosure" and (l.get("type") or "").startswith("image"):
            return l.get("href")
    m = re.search(r'<img[^>]+src="([^"]+)"', e.get("summary", "") or "")
    if not m and e.get("content"):
        m = re.search(r'<img[^>]+src="([^"]+)"', e["content"][0].get("value", ""))
    return html.unescape(m.group(1)) if m else None


def item(fonte, titulo, url, resumo="", data=None, imagem=None, social=0, extra=None, midia=None):
    md = list(midia or [])
    if imagem and not any(m.get("tipo") == "foto" for m in md):
        md.append({"tipo": "foto", "url": imagem, "miniatura": imagem, "credito": fonte["nome"], "origem": "feed"})
    return {
        "titulo": limpa_html(titulo), "url": url, "resumo_fonte": limpa_html(resumo)[:700],
        "data": data, "fonte": fonte["nome"], "tema": fonte["tema"], "peso": float(fonte.get("peso", 1.0)),
        "oficial": bool(fonte.get("oficial")), "social": int(social or 0), "midia": md, "extra": extra or {},
    }


# ---------------- adaptadores ----------------
def baixar(url: str) -> bytes:
    """GET normal (feeds e APIs). Sem Scrapling desde a 0.3.1: se o site barrar, a fonte falha nesta rodada."""
    r = cliente().get(url)
    r.raise_for_status()
    return r.content


def a_rss(f):
    d = feedparser.parse(baixar(f["url"]))
    if not d.entries:
        raise RuntimeError("feed sem itens")
    out = []
    for e in d.entries[:40]:
        out.append(item(f, e.get("title", ""), e.get("link", ""), e.get("summary", ""), _data_feed(e), _img_feed(e)))
    return out


def a_bing(f):
    """Busca de notícias do Bing em RSS, usada só para DESCOBRIR a matéria; o link guardado é o do veículo."""
    u = "https://www.bing.com/news/search?" + urlencode({"q": f["q"], "format": "rss", "setlang": f.get("lang", "en-us")})
    r = cliente().get(u)
    r.raise_for_status()
    d = feedparser.parse(r.content)
    out = []
    for e in d.entries[:20]:
        link = e.get("link", "")
        q = dict(parse_qsl(urlparse(link).query))
        real = unquote(q.get("url", link))
        it = item(f, e.get("title", ""), real, e.get("summary", ""), _data_feed(e), None)
        src = e.get("news_source") or ""
        if src:
            it["extra"]["veiculo"] = src
        out.append(it)
    if not out:
        raise RuntimeError("busca vazia")
    return out


def a_reddit(f):
    # Reddit pela API/HTTP simples segue bloqueado sem login (23/12/2026, Scrapling: reCAPTCHA/403). Desde 24/12 os
    # posts dos subs vêm da descoberta por busca (tipo busca, consultas site:reddit.com/r/... no brief).
    raise RuntimeError("reddit bloqueado sem login (reCAPTCHA/403); usar a busca (brief, site:reddit.com/r/...)")


a_reddit_busca = a_reddit


# ---------------- Descoberta por busca (FreeLLMAPI do Nonve), decisão do nan 23/12/2026 23:13 ----------------
# As consultas vêm do brief (seção "## Buscas", "tema: consulta"). Cada consulta roda de 3 em 3 horas (hora de Brasília
# múltipla de 3, ou se a última passou de 3,5 h); entre uma e outra o adaptador devolve o que guardou no SQLite.
# O robô junta "after:AAAA-MM-DD" (ontem, UTC) pra trazer só coisa recente. Só usa URL que a busca devolveu (no resultado
# ou dentro do texto do resultado); a matéria continua sendo lida por trafilatura. Reddit: o post não é aberto (o Reddit
# bloqueia sem login); título e texto vêm do resultado da busca; a data é estimada pelo id do post (ids do Reddit são
# sequenciais), com âncora que se corrige sozinha a cada rodada.
import hashlib
import sqlite3
import threading

BUSCA_BASE = os.environ.get("RADAR_BUSCA_BASE", "http://thainan-freellmapi_web_1:3001/v1")
BUSCA_KEY_FILE = os.environ.get("RADAR_BUSCA_KEY_FILE", "/workspace/tools/freellmapi/.key")
BUSCA_INTERVALO_H = float(os.environ.get("RADAR_BUSCA_INTERVALO_H", "3"))
BUSCA_STATUS = {}          # consulta -> texto pra saude_fontes / log
BUSCA_IDS_RODADA = set()   # ids do Reddit vistos nas buscas desta rodada (corrige a âncora no fim)
BUSCA_SEM = threading.BoundedSemaphore(int(os.environ.get("RADAR_BUSCA_PARALELAS", "1")))  # o Parallel barra rajada
BUSCA_FORCAR = {"sim": False}
EVITAR = set()             # domínios do brief ("## Evitar fontes")
_LOCK_DB = threading.Lock()
_bc = None
_BRT = None

# Âncora inicial da data do Reddit: post 1ys88el (r/decomps) criado 23/12/2026 21:17 de Brasília; 16,34 ids/s medido
# com os 10 posts que o Crawl4AI trouxe com data (erro de até ~1 h no mesmo dia).
REDDIT_ANCORA0 = (int("1ys88el", 36), "2026-12-24T00:17:00+00:00")
REDDIT_IDS_POR_S = float(os.environ.get("RADAR_REDDIT_IDS_POR_S", "16.34"))
REDDIT_ATRASO_INDICE_H = 3.0  # o post mais novo que a busca traz costuma ter 2-3 h (medição 23/12)


def _brt():
    global _BRT
    if _BRT is None:
        from zoneinfo import ZoneInfo
        _BRT = ZoneInfo("America/Sao_Paulo")
    return _BRT


def _bdb():
    caminho = os.environ.get("RADAR_ESTADO") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "estado.db")
    db = sqlite3.connect(caminho, timeout=30)
    db.execute("create table if not exists busca_consulta (q text primary key, ultima text, status text, obs text)")
    db.execute("create table if not exists busca_itens (q text, url text, json text, coletado text, primary key (q, url))")
    db.execute("create table if not exists pagina_meta (url text primary key, json text, quando text)")
    db.execute("create table if not exists reddit_ancora (k text primary key, id int, ts text)")
    return db


def _busca_cli():
    global _bc
    if _bc is None:
        key = (os.environ.get("RADAR_BUSCA_KEY") or open(BUSCA_KEY_FILE).read()).strip()
        # o FreeLLMAPI é interno (rede do Umbrel ou tailnet): sem o proxy do exit node quando a base é IP/nome interno
        _bc = httpx.Client(base_url=BUSCA_BASE, proxy=(os.environ.get("RADAR_BUSCA_PROXY") or None), timeout=60,
                           headers={"Authorization": f"Bearer {key}"})
    return _bc


# ---- motores do FreeLLMAPI: cada um no que faz melhor (medição 24/12 00:10, medicao/matriz.json) ----
# O FreeLLMAPI só repassa query, max_results, topic (general|news) e engine; frescor e domínio vão no texto da consulta
# (after:, site:) para os motores que entendem, e topic=news para os que têm vertical de notícias.
# after: funciona no Parallel e no Firecrawl; site: funciona em Exa, Parallel, Brave, Keenable e Firecrawl;
# Tavily recusa consulta só com site: (precisa de palavra junto); SerpSearch devolve link google.com/goto fora do news.
MOTOR = {
    #                 entende after:  entende site:  usa topic=news  cota/dia
    "parallel-search":   dict(after=True,  site=True,  news=False, cota=80),
    "firecrawl-search":  dict(after=True,  site=True,  news=True,  cota=12),
    "exa-search":        dict(after=False, site=True,  news=True,  cota=60),
    "brave-search":      dict(after=False, site=True,  news=True,  cota=40),
    "keenable-search":   dict(after=False, site=True,  news=False, cota=40),
    "tavily-search":     dict(after=False, site=False, news=True,  cota=30),
    "linkup-search":     dict(after=False, site=False, news=False, cota=30),
    "serpsearch-search": dict(after=False, site=False, news=True,  cota=20),
    "outcrawl-search":   dict(after=False, site=False, news=False, cota=20),
    "tinyfish-search":   dict(after=False, site=True,  news=True,  cota=30),
}
try:
    for _m, _c in json.loads(os.environ.get("RADAR_BUSCA_COTAS") or "{}").items():
        MOTOR.setdefault(_m, dict(after=False, site=False, news=False))["cota"] = int(_c)
except Exception:
    pass
# quem atende cada tipo de consulta, do melhor pro pior (o rodízio começa num ponto diferente a cada consulta/rodada)
POOL = {
    # posts do Reddit: só Parallel e Firecrawl trouxeram post das últimas 24 h; os dois rodam e os resultados se somam
    "reddit": ["parallel-search", "firecrawl-search"],
    # página oficial (site:discord.com/blog, site:nvidia.com/...): todos acertaram 10/10 no domínio; 2 rodam e somam
    "site": ["exa-search", "parallel-search", "brave-search", "keenable-search", "tinyfish-search", "firecrawl-search"],
    # notícia por tema: rodízio entre todos, 1 por consulta (o próximo só se der erro/429/cota)
    "tema": ["tavily-search", "exa-search", "linkup-search", "parallel-search", "brave-search", "keenable-search",
             "serpsearch-search", "tinyfish-search", "outcrawl-search", "firecrawl-search"],
}
QUANTOS = {"reddit": 2, "site": 2, "tema": 1}
BUSCA_USO = {}   # motor -> {"chamadas", "ok", "erros", "itens"} nesta rodada


def tipo_consulta(q):
    if re.search(r"site:\S*reddit\.com", q, re.I):
        return "reddit"
    if re.search(r"\bsite:\S+", q, re.I):
        return "site"
    return "tema"


def _uso(m, k, n=1):
    BUSCA_USO.setdefault(m, {"chamadas": 0, "ok": 0, "erros": 0, "itens": 0})[k] += n


def _cota_ok(m, db):
    dia = agora().astimezone(_brt()).strftime("%Y-%m-%d")
    db.execute("create table if not exists busca_uso (dia text, motor text, n int, primary key (dia, motor))")
    row = db.execute("select n from busca_uso where dia=? and motor=?", (dia, m)).fetchone()
    return (row[0] if row else 0) < MOTOR.get(m, {}).get("cota", 20)


def _conta(m, db):
    dia = agora().astimezone(_brt()).strftime("%Y-%m-%d")
    with _LOCK_DB:
        db.execute("insert into busca_uso values (?,?,1) on conflict(dia, motor) do update set n=n+1", (dia, m))
        db.commit()


def _consulta_para(m, q, desde):
    """Monta a consulta no dialeto do motor: after: só pra quem entende; site: só pra quem entende (os outros recebem
    o domínio como palavra); topic=news pra quem tem vertical de notícias e não recebeu after:."""
    p = MOTOR.get(m, {})
    tipo = tipo_consulta(q)
    texto = q
    if not p.get("site") and tipo != "tema":
        texto = re.sub(r"\bsite:(\S+)", lambda x: x.group(1).split("/")[0].removeprefix("www."), texto)
    body = {"query": texto + (f" after:{desde}" if p.get("after") else ""), "engine": m}
    if p.get("news") and not p.get("after") and tipo == "tema":
        body["topic"] = "news"
    return body


def ordem_motores(q, tipo, rodada):
    pool = POOL[tipo]
    k = (int(hashlib.sha1(q.encode()).hexdigest(), 16) + rodada) % len(pool)
    resto = [m for m in MOTOR if m not in pool]
    return pool[k:] + pool[:k] + (resto if tipo == "tema" else [])


def buscar(q, max_results=10, db=None):
    """Busca no FreeLLMAPI em rodízio de motores. Devolve (resultados com campo _motor, motores usados, erros).
    reddit/site: os 2 primeiros motores que responderem somam resultados; tema: o primeiro que responder."""
    tipo = tipo_consulta(q)
    desde = (agora() - timedelta(days=1)).strftime("%Y-%m-%d")
    rodada = int(agora().timestamp() // (3600 * BUSCA_INTERVALO_H))
    quer = QUANTOS[tipo]
    juntos, vistos, usados, erros = [], set(), [], []
    for m in ordem_motores(q, tipo, rodada):
        if len(usados) >= quer:
            break
        if db is not None and not _cota_ok(m, db):
            erros.append(f"{m}: cota do dia"); continue
        body = dict(_consulta_para(m, q, desde), max_results=max_results)
        for tentativa in range(2):  # 429 do motor: espera (Retry-After, até 60 s) e tenta 1 vez; depois passa pro próximo
            _uso(m, "chamadas")
            if db is not None:
                _conta(m, db)
            try:
                with BUSCA_SEM:
                    r = _busca_cli().post("/search", json=body)
                js = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
            except Exception as e:  # noqa
                _uso(m, "erros"); erros.append(f"{m}: {type(e).__name__} {str(e)[:80]}"); break
            if r.status_code == 200 and js.get("results"):
                _uso(m, "ok"); usados.append(m)
                for h in js["results"]:
                    c = url_canonica(h.get("url") or "")
                    if c and c not in vistos:
                        vistos.add(c); juntos.append(dict(h, _motor=m))
                break
            _uso(m, "erros")
            msg = str((js.get("error") or {}).get("message", ""))
            erros.append(f"{m}: HTTP {r.status_code} {msg[:80]}")
            ra = str(r.headers.get("retry-after") or "")
            if tentativa == 0 and r.status_code == 429 and "cooling" not in msg:
                time.sleep(min(60, int(ra)) if ra.isdigit() else 20)
                continue
            break
    return juntos, usados, erros


RX_REDDIT_POST = re.compile(r"https?://(?:www\.|old\.|new\.)?reddit\.com/r/([A-Za-z0-9_]+)/comments/([a-z0-9]{4,10})(?:/([^/?#\s)]*))?", re.I)
HOSTS_IMAGEM = re.compile(r"(^|\.)(imgur\.com|i\.redd\.it|preview\.redd\.it|gfycat\.com|tenor\.com|giphy\.com|"
                          r"redgifs\.com|reddit\.com|redd\.it|redditmedia\.com|redditstatic\.com|discord\.gg)$")
HOSTS_REPO = re.compile(r"(^|\.)(github\.com|gitlab\.com|codeberg\.org|sourceforge\.net)$")
HOSTS_VIDEO = re.compile(r"(^|\.)(youtube\.com|youtu\.be|vimeo\.com|streamable\.com|twitch\.tv)$")
CONSOLE = re.compile(r"\b(ps5|ps4|playstation|xbox|switch ?2?|nintendo)\b", re.I)
PC = re.compile(r"\b(pc|steam|epic|windows)\b", re.I)
TITULO_GENERICO = re.compile(r"^(reddit\s*-\s*the heart of the internet|reddit|r/\w+)$", re.I)


def _host(u):
    try:
        return urlparse(u).netloc.lower().removeprefix("www.")
    except Exception:
        return ""


def evitado(u):
    h = _host(u)
    return any(h == d or h.endswith("." + d) for d in EVITAR)


# ---- data do post do Reddit pelo id ----
def _ancora(db):
    row = db.execute("select id, ts from reddit_ancora where k='a'").fetchone()
    return (row[0], datetime.fromisoformat(row[1])) if row else (REDDIT_ANCORA0[0], datetime.fromisoformat(REDDIT_ANCORA0[1]))


def reddit_data(pid, db):
    aid, ats = _ancora(db)
    return ats + timedelta(seconds=(int(pid, 36) - aid) / REDDIT_IDS_POR_S)


def reddit_corrige_ancora():
    """No fim da rodada: o post mais novo que a busca traz costuma ter ~3 h. Se a âncora diz que o id mais alto visto é
    do futuro, ela está atrasada e é refeita na hora. Se diz que é de mais de 8 h atrás em 3 rodadas de busca seguidas
    (com 20+ ids, pra não confundir com busca que só trouxe post velho), ela está adiantada e é refeita também."""
    if not BUSCA_IDS_RODADA:
        return None
    db = _bdb()
    try:
        ids = sorted(BUSCA_IDS_RODADA, key=lambda p: int(p, 36))
        mx = ids[-1]
        est = reddit_data(mx, db)
        a = agora()
        row = db.execute("select id from reddit_ancora where k='velho'").fetchone()
        velho = row[0] if row else 0
        refaz = est > a + timedelta(minutes=30)
        if not refaz and est < a - timedelta(hours=8) and len(ids) >= 20:
            velho += 1
            refaz = velho >= 3
        elif not refaz:
            velho = 0
        if refaz:
            nova = a - timedelta(hours=REDDIT_ATRASO_INDICE_H)
            db.execute("insert or replace into reddit_ancora values ('a', ?, ?)", (int(mx, 36), nova.isoformat()))
            velho = 0
        db.execute("insert or replace into reddit_ancora values ('velho', ?, ?)", (velho, a.isoformat()))
        db.commit()
        if refaz:
            return f"âncora do Reddit refeita (o id {mx} parecia de {est.astimezone(_brt()):%d/%m %H:%M}; {len(ids)} ids)"
        return f"âncora do Reddit mantida (id mais alto {mx} ~ {est.astimezone(_brt()):%d/%m %H:%M}; {len(ids)} ids; velho={velho})"
    finally:
        db.close()


def _limpa_md(s):
    s = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", s or "")
    s = re.sub(r"\[([^\]]*)\]\((https?://[^)\s]+)\)", r"\1", s)
    s = re.sub(r"[#*_`>|]+", " ", s)
    s = re.sub(r"\b(Go to \w+|media poster|Share|Upvote|Downvote|Reply|Award)\b", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _links_do_texto(s):
    us = re.findall(r"\]\((https?://[^)\s]+)\)", s or "") + re.findall(r"(?<![(\[])\bhttps?://[^\s)\]>\"']+", s or "")
    out = []
    for u in us:
        u = u.rstrip(".,;")
        if u not in out:
            out.append(u)
    return out


def _item_reddit(f, h, m, db):
    sub, pid = m.group(1), m.group(2).lower()
    conteudo = h.get("content") or ""
    perm = f"https://www.reddit.com/r/{sub}/comments/{pid}/" + (m.group(3) + "/" if m.group(3) else "")
    tit = (h.get("title") or "").strip()
    tit = re.sub(r"\s*:\s*r/\w+\s*(-\s*reddit)?$", "", tit, flags=re.I).strip()
    if TITULO_GENERICO.match(tit) or not tit:
        mh = re.search(r"^#\s+(.+)$", conteudo, re.M)
        tit = mh.group(1).strip() if mh else ""
    if not tit and m.group(3):
        tit = m.group(3).replace("_", " ")
    if not tit:
        return None, "sem título"
    texto = _limpa_md(conteudo)
    # link concreto do post (repo > vídeo > notícia), só entre os que vieram no texto do resultado da busca
    cands = [u for u in _links_do_texto(conteudo) if not HOSTS_IMAGEM.search(_host(u)) and not evitado(u)]
    link, tipo = None, None
    for u in cands:
        if HOSTS_REPO.search(_host(u)) and re.match(r"https?://[^/]+/[^/]+/[^/?#]+", u):
            link, tipo = u, "repo"; break
    if not link:
        for u in cands:
            if HOSTS_VIDEO.search(_host(u)):
                link, tipo = u, "video"; break
    if not link and cands:
        link, tipo = cands[0], "noticia"
    if not link and re.search(r"v\.redd\.it|reddit\.com/link/\w+/video", conteudo):
        link, tipo = perm, "video_reddit"
    if not link:
        return None, "sem link concreto (só texto)"
    if sub.lower() == "gaming" and CONSOLE.search(tit) and not PC.search(tit):
        return None, "exclusivo de console"
    data = reddit_data(pid, db)
    midia = []
    if tipo == "repo" and _host(link) == "github.com":
        try:
            dono_repo = "/".join(urlparse(link).path.strip("/").split("/")[:2])
            rp = cliente().get(f"https://api.github.com/repos/{dono_repo}", headers={"Accept": "application/vnd.github+json"})
            if rp.status_code == 200:
                rj = rp.json()
                midia.append({"tipo": "repo", "url": rj["html_url"], "nome": rj["full_name"], "descricao": rj.get("description") or "",
                              "estrelas": rj.get("stargazers_count", 0), "forks": rj.get("forks_count", 0),
                              "issues": rj.get("open_issues_count", 0), "miniatura": rj["owner"].get("avatar_url"),
                              "credito": "GitHub"})
        except Exception:
            pass
    resumo = texto[:600] + f" (post em r/{sub}, achado pela busca)"
    it = item(f, tit, link, resumo, data, None, midia=midia,
              extra={"discussao": perm, "credito": f"r/{sub}", "credito_url": perm, "sub": f"r/{sub}",
                     "tipo_reddit": tipo, "data_estimada": True, "busca": f["q"]})
    return it, tipo


def data_do_texto(s):
    """1ª data escrita por extenso no texto ("December 22, 2026" / "22 December 2026"), pra página lida pela busca."""
    s = (s or "").lower()
    m = re.search(r"\b(" + "|".join(MESES) + r")\s+(\d{1,2}),?\s+(20\d\d)", s)
    try:
        if m:
            return datetime(int(m.group(3)), MESES[m.group(1)], int(m.group(2)), 12, tzinfo=timezone.utc)
        m = re.search(r"\b(\d{1,2})\s+(" + "|".join(MESES) + r")\s+(20\d\d)", s)
        if m:
            return datetime(int(m.group(3)), MESES[m.group(2)], int(m.group(1)), 12, tzinfo=timezone.utc)
    except ValueError:
        return None
    return None


def _meta_pagina(url, db, conteudo=""):
    row = db.execute("select json from pagina_meta where url=?", (url,)).fetchone()
    if row:
        js = json.loads(row[0])
        js["data"] = datetime.fromisoformat(js["data"]) if js.get("data") else None
        return js
    pg = ler_pagina(url, texto=False)
    if pg.get("via_busca") and not pg.get("data"):
        pg["data"] = data_do_texto(pg.get("texto") or conteudo)
    js = {k: pg.get(k) for k in ("titulo", "descricao", "imagem", "midia", "data", "url_final", "erro", "via_busca")}
    guarda = dict(js); guarda["data"] = js["data"].isoformat() if js.get("data") else None
    with _LOCK_DB:
        db.execute("insert or replace into pagina_meta values (?,?,?)", (url, json.dumps(guarda, ensure_ascii=False, default=str),
                                                                         agora().isoformat()))
        db.commit()
    return js


def _item_web(f, h, db):
    u = h.get("url") or ""
    if not u.startswith("http") or evitado(u):
        return None, "fonte evitada"
    if HOSTS_IMAGEM.search(_host(u)):
        return None, "página do Reddit que não é post / imagem"
    meta = _meta_pagina(u, db, h.get("content") or "")
    if meta.get("erro"):
        return None, f"página não abriu ({meta['erro'][:60]})"
    if not meta.get("data"):
        return None, "página sem data de publicação"
    final = meta.get("url_final") or u
    if evitado(final):
        return None, "fonte evitada"
    tit = (meta.get("titulo") or h.get("title") or "").strip()
    resumo = meta.get("descricao") or (h.get("content") or "")[:600]
    it = item(f, tit, final, resumo, meta["data"], meta.get("imagem"), midia=meta.get("midia"),
              extra={"busca": f["q"], **({"lido_pela_busca": True} if meta.get("via_busca") else {})})
    ms = re.search(r"\bsite:(\S+)", f["q"])
    if ms and tipo_consulta(f["q"]) == "site":  # página oficial achada por site: vale como a fonte fixa que era
        dom = ms.group(1).removeprefix("www.")
        cam = dom.split("/", 1)[1].strip("/") if "/" in dom else ""
        resto = urlparse(final).path.strip("/")
        if dom.split("/")[0] in _host(final) and (not cam or (resto.startswith(cam) and len(resto) > len(cam) + 1)):
            it["oficial"], it["peso"] = True, max(it["peso"], 1.2)
        else:
            return None, "fora do domínio pedido"
    return it, "ok"


def busca_vez(f, db):
    if BUSCA_FORCAR["sim"]:
        return True, "forçado"
    row = db.execute("select ultima from busca_consulta where q=?", (f["q"],)).fetchone()
    ultima = datetime.fromisoformat(row[0]) if row and row[0] else None
    if ultima is None:
        return True, "primeira vez"
    passou = (agora() - ultima).total_seconds() / 3600
    hora = agora().astimezone(_brt()).hour
    if passou >= BUSCA_INTERVALO_H - 0.3 and hora % int(BUSCA_INTERVALO_H) == 0:
        return True, "horário da busca"
    if passou >= BUSCA_INTERVALO_H + 0.5:
        return True, f"atrasada ({passou:.1f} h)"
    return False, f"última há {passou:.1f} h"


def _busca_cache(f, db, janela_h=30):
    lim = (agora() - timedelta(hours=janela_h)).isoformat()
    out = []
    for (js,) in db.execute("select json from busca_itens where q=? and coletado>=?", (f["q"], lim)):
        it = json.loads(js)
        it["data"] = datetime.fromisoformat(it["data"]) if it.get("data") else None
        it["tema"], it["fonte"], it["peso"] = f["tema"], f["nome"], float(f.get("peso", 0.9))
        out.append(it)
    return out


def a_busca(f):
    db = _bdb()
    try:
        vez, motivo = busca_vez(f, db)
        if not vez:
            cache = _busca_cache(f, db)
            BUSCA_STATUS[f["q"]] = f"sem busca ({motivo}); {len(cache)} do cache"
            return cache
        res, usados, erros = buscar(f["q"], max_results=int(f.get("max", 10)), db=db)
        motor = "+".join(usados) or None
        agora_iso = agora().isoformat()
        if not res:
            with _LOCK_DB:
                db.execute("insert or replace into busca_consulta values (?,?,?,?)", (f["q"], agora_iso, "falha", "; ".join(erros)[:300]))
                db.commit()
            cache = _busca_cache(f, db)
            BUSCA_STATUS[f["q"]] = f"busca falhou ({'; '.join(erros)[:160]}); {len(cache)} do cache"
            if not cache:
                raise RuntimeError("busca vazia: " + "; ".join(erros)[:120])
            return cache
        novos, descartes = [], []
        for h in res:
            m = RX_REDDIT_POST.match(h.get("url") or "")
            if m and h.get("_motor") == "parallel-search":  # só o Parallel traz post novo (medição 23/12): ele calibra a âncora
                BUSCA_IDS_RODADA.add(m.group(2).lower())
            try:
                it, mot = _item_reddit(f, h, m, db) if m else _item_web(f, h, db)
            except Exception as e:  # noqa
                it, mot = None, f"erro {type(e).__name__}"
            if it:
                it["extra"]["motor"] = h.get("_motor")
                _uso(h.get("_motor") or "?", "itens")
                novos.append(it)
            else:
                descartes.append(mot)
        with _LOCK_DB:
            for it in novos:
                js = dict(it); js["data"] = it["data"].isoformat() if it["data"] else None
                db.execute("insert or replace into busca_itens values (?,?,?,?)",
                           (f["q"], it["url"], json.dumps(js, ensure_ascii=False, default=str), agora_iso))
            db.execute("insert or replace into busca_consulta values (?,?,?,?)",
                       (f["q"], agora_iso, "ok", f"{motor}: {len(res)} resultados, {len(novos)} aproveitáveis"))
            db.execute("delete from busca_itens where coletado < ?", ((agora() - timedelta(days=3)).isoformat(),))
            db.execute("delete from pagina_meta where quando < ?", ((agora() - timedelta(days=7)).isoformat(),))
            db.commit()
        motivos = {}
        for d in descartes:
            motivos[d] = motivos.get(d, 0) + 1
        BUSCA_STATUS[f["q"]] = (f"buscou ({motor}): {len(res)} resultados, {len(novos)} aproveitáveis"
                                + (f"; descartes: {motivos}" if motivos else ""))
        urls = {i["url"] for i in novos}
        return novos + [i for i in _busca_cache(f, db) if i["url"] not in urls]
    finally:
        db.close()


def a_steam_news(f):
    u = f"https://api.steampowered.com/ISteamNews/GetNewsForApp/v2/?appid={f['appid']}&count=15&maxlength=600&format=json"
    r = cliente().get(u)
    r.raise_for_status()
    its = r.json()["appnews"]["newsitems"]
    out = []
    for n in its:
        txt = n.get("contents", "")
        img = None
        m = re.search(r"\{STEAM_CLAN_IMAGE\}(/[^\s\[\]\"]+\.(?:png|jpe?g|gif|webp))", txt)
        if m:
            img = "https://clan.akamai.steamstatic.com/images" + m.group(1)
        txt = re.sub(r"\[/?[^\]]+\]|\{STEAM_CLAN_IMAGE\}\S+", " ", txt)
        out.append(item(f, n["title"], n["url"], txt, datetime.fromtimestamp(n["date"], timezone.utc), img))
    return out


def a_nvidia_driver(f):
    """API pública que o próprio site de drivers da NVIDIA usa. psid 131/pfid 1066 = linha GeForce RTX recente (Windows 11, DCH)."""
    base = ("https://gfwsl.geforce.com/services_toolkit/services/com/nvidia/services/AjaxDriverService.php?"
            "func=DriverManualLookup&psid={psid}&pfid={pfid}&osID=57&languageCode=1033&beta=0&isWHQL=1&dltype=-1"
            "&dch=1&upCRD={crd}&qnf=0&sort1=0&numberOfResults=3")
    out = []
    for crd, nome in ((0, "Game Ready"), (1, "Studio")):
        r = cliente().get(base.format(psid=f.get("psid", 129), pfid=f.get("pfid", 1008), crd=crd))
        r.raise_for_status()
        js = r.json()
        for d in js.get("IDS", [])[:1]:
            i = d["downloadInfo"]
            ver = i.get("Version")
            dt = None
            try:
                dt = datetime.strptime(unquote(i.get("ReleaseDateTime", "")), "%a %b %d, %Y").replace(tzinfo=timezone.utc)
            except Exception:
                pass
            notas = limpa_html(unquote(i.get("ReleaseNotes", "")))[:900]
            link = unquote(i.get("DetailsURL") or "") or f"https://www.nvidia.com/en-us/drivers/"
            out.append(item(f, f"NVIDIA {nome} Driver {ver}", link, notas, dt, None,
                            extra={"versao": ver, "linha": nome, "notas_url": unquote(i.get("ReleaseNotesURL", "") or "")}))
    if not out:
        raise RuntimeError("sem driver")
    return out


def a_epic_free(f):
    u = "https://store-site-backend-static.ak.epicgames.com/freeGamesPromotions?locale=pt-BR&country=BR&allowCountries=BR"
    r = cliente().get(u)
    r.raise_for_status()
    els = r.json()["data"]["Catalog"]["searchStore"]["elements"]
    out = []
    for g in els:
        promos = g.get("promotions") or {}
        atual = [o for p in promos.get("promotionalOffers") or [] for o in p.get("promotionalOffers", [])]
        prox = [o for p in promos.get("upcomingPromotionalOffers") or [] for o in p.get("promotionalOffers", [])]
        gratis_agora = [o for o in atual if (o.get("discountSetting") or {}).get("discountPercentage") == 0]
        gratis_prox = [o for o in prox if (o.get("discountSetting") or {}).get("discountPercentage") == 0]
        if not (gratis_agora or gratis_prox):
            continue
        if "mystery" in g.get("title", "").lower():
            continue  # jogo misterioso ainda não revelado: nada a afirmar
        slug = g.get("productSlug") or ""
        for m in (g.get("catalogNs") or {}).get("mappings") or []:
            slug = slug or m.get("pageSlug")
        for m in g.get("offerMappings") or []:
            slug = slug or m.get("pageSlug")
        slug = (slug or "").replace("/home", "")
        url = f"https://store.epicgames.com/pt-BR/p/{slug}" if slug else "https://store.epicgames.com/pt-BR/free-games"
        img = None
        for k in g.get("keyImages") or []:
            if k.get("type") in ("OfferImageWide", "DieselStoreFrontWide", "featuredMedia"):
                img = k.get("url"); break
        o = (gratis_agora or gratis_prox)[0]
        ini = datetime.fromisoformat(o["startDate"].replace("Z", "+00:00"))
        fim = datetime.fromisoformat(o["endDate"].replace("Z", "+00:00"))
        estado = "grátis agora" if gratis_agora else "grátis em breve"
        preco = ((g.get("price") or {}).get("totalPrice") or {}).get("fmtPrice", {}).get("originalPrice")
        from zoneinfo import ZoneInfo
        brt = ZoneInfo("America/Sao_Paulo")
        out.append(item(f, f"{g['title']} — {estado} na Epic", url, g.get("description", ""), ini, img,
                        extra={"estado": estado, "inicio": ini.isoformat(), "fim": fim.isoformat(),
                               "inicio_brasilia": ini.astimezone(brt).strftime("%d/%m às %Hh%M (horário de Brasília)"),
                               "fim_brasilia": fim.astimezone(brt).strftime("%d/%m às %Hh%M (horário de Brasília)"),
                               "preco_original": preco}))
    if not out:
        raise RuntimeError("nenhum grátis listado")
    return out


def a_github_busca(f):
    out = []
    vistos = set()
    for q in f["qs"]:
        r = cliente().get("https://api.github.com/search/repositories",
                          params={"q": q, "sort": "updated", "per_page": 10},
                          headers={"Accept": "application/vnd.github+json"})
        r.raise_for_status()
        for rp in r.json().get("items", []):
            if rp["full_name"] in vistos:
                continue
            vistos.add(rp["full_name"])
            card = {"tipo": "repo", "url": rp["html_url"], "nome": rp["full_name"], "descricao": rp.get("description") or "",
                    "estrelas": rp.get("stargazers_count", 0), "forks": rp.get("forks_count", 0),
                    "issues": rp.get("open_issues_count", 0), "miniatura": rp["owner"].get("avatar_url"),
                    "credito": "GitHub"}
            dt = datetime.fromisoformat(rp["pushed_at"].replace("Z", "+00:00"))
            criado = datetime.fromisoformat(rp["created_at"].replace("Z", "+00:00"))
            out.append(item(f, f"{rp['full_name']}: {rp.get('description') or ''}", rp["html_url"],
                            rp.get("description") or "", dt, None, social=rp.get("stargazers_count", 0),
                            extra={"criado": criado.isoformat(), "estrelas": rp.get("stargazers_count", 0)}, midia=[card]))
        time.sleep(2)
    return out


def a_hn(f):
    """Hacker News pela API pública do Algolia (hnrss estava dando 502)."""
    desde = int((agora() - timedelta(hours=f.get("janela_h", 48))).timestamp())
    r = cliente().get("https://hn.algolia.com/api/v1/search_by_date",
                      params={"query": f["q"], "tags": "story", "hitsPerPage": 40,
                              "numericFilters": f"points>{f.get('min_pontos', 100)},created_at_i>{desde}"})
    r.raise_for_status()
    out = []
    for h in r.json().get("hits", []):
        url = h.get("url") or f"https://news.ycombinator.com/item?id={h['objectID']}"
        it = item(f, h.get("title", ""), url, "", datetime.fromtimestamp(h["created_at_i"], timezone.utc), None,
                  social=h.get("points", 0), extra={"discussao": f"https://news.ycombinator.com/item?id={h['objectID']}"})
        out.append(it)
    return out


ADAPT = {
    "hn": a_hn,
    "rss": a_rss, "bing": a_bing, "reddit": a_reddit, "reddit_busca": a_reddit_busca, "steam_news": a_steam_news,
    "nvidia_driver": a_nvidia_driver, "epic_free": a_epic_free, "github_busca": a_github_busca,
    "busca": a_busca,
}


def coletar_fonte(f):
    its = ADAPT[f["tipo"]](f)
    if f.get("filtro"):
        rx = re.compile(f["filtro"], re.I)
        its = [i for i in its if rx.search(i["titulo"] + " " + i["resumo_fonte"])]
    return its


# ---------------- leitura de página (texto, og, mídia) ----------------
def _meta(doc: str, *nomes):
    for n in nomes:
        m = re.search(rf'<meta[^>]+(?:property|name|itemprop)=["\']{re.escape(n)}["\'][^>]*content=["\']([^"\']+)', doc, re.I) \
            or re.search(rf'<meta[^>]+content=["\']([^"\']+)["\'][^>]*(?:property|name|itemprop)=["\']{re.escape(n)}["\']', doc, re.I)
        if m:
            return html.unescape(m.group(1)).strip()
    return None


def _videos(doc: str, base: str):
    vids = []
    ogv = _meta(doc, "og:video:secure_url", "og:video:url", "og:video", "twitter:player")
    if ogv:
        vids.append(ogv)
    for m in re.finditer(r'(?:src|data-src)=["\'](https?://(?:www\.)?(?:youtube(?:-nocookie)?\.com/embed/[\w-]+|player\.vimeo\.com/video/\d+)[^"\']*)', doc):
        vids.append(html.unescape(m.group(1)))
    for m in re.finditer(r'https?://(?:www\.)?youtube\.com/watch\?v=([\w-]{11})', doc):
        vids.append(f"https://www.youtube.com/embed/{m.group(1)}")
    # mp4 solto na página fica de fora: em blogs costuma ser vídeo de matéria antiga na barra lateral
    seen, out = set(), []
    for v in vids:
        v = v.split("?")[0] if "youtube" in v else v
        if v not in seen:
            seen.add(v); out.append(v)
    return out[:2]


MESES = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august", "september",
                                     "october", "november", "december"], 1)}


def data_da_url(u):
    """Data escrita no endereço: /2026/12/23/ ou ...-december-22-2026. Meio-dia UTC (o dia é o que importa)."""
    m = re.search(r"/(20\d\d)/(\d{1,2})/(\d{1,2})(?:/|$)", u or "")
    try:
        if m:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), 12, tzinfo=timezone.utc)
        m = re.search(r"(" + "|".join(MESES) + r")-(\d{1,2})-(20\d\d)", (u or "").lower())
        if m:
            return datetime(int(m.group(3)), MESES[m.group(1)], int(m.group(2)), 12, tzinfo=timezone.utc)
    except ValueError:
        return None
    return None


LEITORES = [m.strip() for m in os.environ.get("RADAR_LEITORES", "exa-search,keenable-search").split(",") if m.strip()]


def ler_via_busca(url):
    """Lê uma página pelo FreeLLMAPI: consulta = a própria URL nos motores que devolvem o texto da página (Exa e Keenable
    deram ~1.500 caracteres da página exata no teste de 24/12). Só aceita resultado com a mesma URL."""
    alvo = url_canonica(url)
    for m in LEITORES:
        try:
            with BUSCA_SEM:
                r = _busca_cli().post("/search", json={"query": url, "max_results": 3, "engine": m})
            _uso(m, "chamadas")
            if r.status_code != 200:
                _uso(m, "erros"); continue
            for h in r.json().get("results", []):
                if url_canonica(h.get("url") or "") == alvo and len(h.get("content") or "") > 200:
                    _uso(m, "ok")
                    txt = h["content"]
                    return {"titulo": h.get("title"), "descricao": _limpa_md(txt)[:400], "texto": txt[:6000],
                            "url_final": url, "midia": [], "imagem": None, "data": data_da_url(url),
                            "via_busca": m}
        except Exception:
            continue
    return None


def ler_pagina(url: str, texto: bool = True, max_chars: int = 6000) -> dict:
    res = {"url": url}
    try:
        r = cliente().get(url)
        doc = r.text
        res["url_final"] = re.sub(r"[?&]utm_[^&#]*", "", str(r.url)).rstrip("?&")
    except Exception as e:
        r, doc = None, ""
        res["erro"] = str(e)[:200]
    if r is None or r.status_code >= 400 or len(doc) < 500:
        # página barrou (403 do Cloudflare, etc.): o texto vem do motor de busca que lê a própria página
        vb = ler_via_busca(res.get("url_final") or url)
        if vb:
            res.pop("erro", None)
            res.update(vb)
            return res
        res.setdefault("erro", f"HTTP {r.status_code if r is not None else '?'} e a busca não trouxe a página")
        return res
    res["titulo"] = _meta(doc, "og:title", "twitter:title")
    res["descricao"] = _meta(doc, "og:description", "description", "twitter:description")
    img = _meta(doc, "og:image:secure_url", "og:image", "twitter:image", "twitter:image:src")
    res["imagem"] = img
    pub = _meta(doc, "article:published_time", "datePublished", "pubdate", "og:updated_time")
    if not pub:
        m = re.search(r'"datePublished"\s*:\s*"([^"]+)"', doc)
        pub = m.group(1) if m else None
    if not pub:
        m = re.search(r'<time[^>]+datetime=["\']([^"\']+)', doc)
        pub = m.group(1) if m else None
    if pub:
        try:
            dt = datetime.fromisoformat(pub.replace("Z", "+00:00"))
            res["data"] = dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except Exception:
            pass
    if not res.get("data"):
        try:  # htmldate (vem com o trafilatura) acha a data em páginas sem meta de publicação (ex.: blog do Discord)
            import trafilatura
            md = trafilatura.extract_metadata(doc)
            if md and md.date:
                res["data"] = datetime.fromisoformat(md.date).replace(tzinfo=timezone.utc)
        except Exception:
            pass
    if not res.get("data"):
        res["data"] = data_da_url(res.get("url_final") or url)
    midia = []
    if img:
        midia.append({"tipo": "foto", "url": img, "miniatura": img, "credito": urlparse(url).netloc.removeprefix("www.")})
    ogv = _meta(doc, "og:video:secure_url", "og:video:url", "og:video")
    titulo_pg = (res.get("titulo") or "") + " " + (res.get("descricao") or "")
    for v in _videos(doc, url):
        yt = re.search(r"youtube(?:-nocookie)?\.com/embed/([\w-]{11})", v)
        credito, vt = urlparse(url).netloc.removeprefix("www."), None
        if yt:
            # vídeo embutido só entra se o título dele tem a ver com a matéria (barra lateral traz vídeo de outro assunto)
            try:
                oe = cliente().get("https://www.youtube.com/oembed",
                                   params={"url": f"https://www.youtube.com/watch?v={yt.group(1)}", "format": "json"}).json()
                vt, credito = oe.get("title"), f"YouTube · {oe.get('author_name')}"
            except Exception:
                vt = None
            pal = lambda s: {w for w in re.findall(r"[a-z0-9]{4,}", (s or "").lower())}
            # vale até pro og:video: há site que põe o último vídeo do canal no og:video de toda matéria
            if len(pal(vt) & pal(titulo_pg)) < 2:
                continue
        midia.append({"tipo": "video", "url": v, "titulo": vt,
                      "miniatura": f"https://i.ytimg.com/vi/{yt.group(1)}/hqdefault.jpg" if yt else img,
                      "credito": credito})
    res["midia"] = midia
    if texto:
        try:
            import trafilatura
            t = trafilatura.extract(doc, include_comments=False, include_tables=False, favor_precision=True) or ""
        except Exception:
            t = ""
        res["texto"] = t[:max_chars]
    return res
