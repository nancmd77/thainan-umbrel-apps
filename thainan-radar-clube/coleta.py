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

import feedparser
import httpx

PROXY = os.environ.get("RADAR_PROXY", "socks5://localhost:1055")
# Scrapling (curl_cffi) quer socks5h pra resolver DNS pelo proxy; sem proxy (no Nonve, que já é o exit node) vai None
PROXY_SCR = PROXY.replace("socks5://", "socks5h://") if PROXY else None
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
    """GET normal; se o site barrar (403/429/503, comum com Cloudflare), tenta de novo com Scrapling (impersona Chrome)."""
    r = cliente().get(url)
    if r.status_code in (403, 429, 503):
        from scrapling.fetchers import Fetcher
        pg = Fetcher.get(url, proxy=PROXY_SCR, impersonate="chrome", timeout=30,
                         stealthy_headers=True)
        if pg.status != 200:
            raise RuntimeError(f"HTTP {r.status_code}, Scrapling {pg.status}")
        return pg.body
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
    # Reddit pela API/HTTP simples segue bloqueado sem login (23/12/2026, Scrapling: reCAPTCHA/403). Usar o tipo
    # reddit_crawl4ai (navegador indetectável, poucas visitas), decisão do nan 23/12 22:25.
    raise RuntimeError("reddit bloqueado sem login (reCAPTCHA/403); usar tipo reddit_crawl4ai")


a_reddit_busca = a_reddit


# ---------------- Reddit pelo Crawl4AI (decisão do nan, 23/12/2026 22:25) ----------------
# Regras: sem login, nunca resolver captcha. Cada sub no máximo 1 visita a cada 6 h (estado no SQLite), subs
# escalonados em horas diferentes (slot = hora de Brasília % 6), 1 visita por rodada, 1 aba, 1 página
# (/top/?t=day ou /new/), navegador fechado no fim (roda num subprocesso que termina). Entre visitas o adaptador
# devolve os posts guardados da última visita (cache no SQLite), então o pipeline continua vendo esses posts.
import sqlite3
import subprocess
import sys
import threading

REDDIT_INTERVALO_H = 6
REDDIT_LOCK = threading.Lock()
REDDIT_RODADA = {"visitas": 0}          # 1 visita por rodada (processo)
REDDIT_STATUS = {}                      # sub -> texto pra saude_fontes / log
_BRT = None


def _brt():
    global _BRT
    if _BRT is None:
        from zoneinfo import ZoneInfo
        _BRT = ZoneInfo("America/Sao_Paulo")
    return _BRT


def _rdb():
    caminho = os.environ.get("RADAR_ESTADO") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "estado.db")
    db = sqlite3.connect(caminho, timeout=30)
    db.execute("create table if not exists reddit_visita (sub text primary key, ultima text, status text, obs text)")
    db.execute("create table if not exists reddit_itens (sub text, url text, json text, coletado text, primary key (sub, url))")
    return db


def _sub(f):
    return f["sub"].removeprefix("r/")


def reddit_url(f):
    pg = f.get("pagina", "top")
    return f"https://www.reddit.com/r/{_sub(f)}/" + ("new/" if pg == "new" else "top/?t=day")


def reddit_vez(f, db, agora_utc=None, forcar=False):
    """(visitar?, motivo). Nunca visita com menos de 6 h desde a última visita, nem com forcar."""
    agora_utc = agora_utc or agora()
    row = db.execute("select ultima from reddit_visita where sub=?", (_sub(f),)).fetchone()
    ultima = datetime.fromisoformat(row[0]) if row and row[0] else None
    passou_h = (agora_utc - ultima).total_seconds() / 3600 if ultima else 1e9
    if passou_h < REDDIT_INTERVALO_H - 0.2:  # 10 min de folga pro relógio da rodada
        prox = (ultima + timedelta(hours=REDDIT_INTERVALO_H)).astimezone(_brt())
        return False, f"última visita há {passou_h:.1f} h; próxima a partir de {prox:%d/%m %H:%M}"
    if forcar:
        return True, "forçado"
    fd = f.get("forcar_desde")
    if fd:
        fdt = datetime.fromisoformat(str(fd))
        if agora_utc >= fdt and (ultima is None or ultima < fdt):
            return True, f"forçado desde {fd}"
    hora = agora_utc.astimezone(_brt()).hour
    if hora % 6 == int(f.get("slot", 0)):
        return True, f"horário do sub (hora % 6 = {f.get('slot', 0)})"
    if ultima and passou_h >= REDDIT_INTERVALO_H + 1:  # perdeu o horário (app parado, rodada falhou): vai na próxima rodada
        return True, f"atrasado ({passou_h:.0f} h sem visita)"
    return False, f"fora do horário (slot {f.get('slot', 0)}: horas {', '.join(str(h) for h in range(int(f.get('slot', 0)), 24, 6))})"


def _reddit_cache(f, db, janela_h=30):
    lim = (agora() - timedelta(hours=janela_h)).isoformat()
    out = []
    for (js,) in db.execute("select json from reddit_itens where sub=? and coletado>=?", (_sub(f), lim)):
        it = json.loads(js)
        it["data"] = datetime.fromisoformat(it["data"]) if it.get("data") else None
        it["tema"], it["fonte"], it["peso"] = f["tema"], f["nome"], float(f.get("peso", 1.0))
        out.append(it)
    return out


def _attr(s, n):
    m = re.search(r'\s' + re.escape(n) + r'="([^"]*)"', s)
    return html.unescape(m.group(1)) if m else None


HOSTS_IMAGEM = re.compile(r"(^|\.)(imgur\.com|i\.redd\.it|preview\.redd\.it|gfycat\.com|tenor\.com|giphy\.com|"
                          r"redgifs\.com|reddit\.com|redd\.it|discord\.gg|discord\.com/invite)$")
HOSTS_REPO = re.compile(r"(^|\.)(github\.com|gitlab\.com|codeberg\.org|sourceforge\.net)$")
HOSTS_VIDEO = re.compile(r"(^|\.)(youtube\.com|youtu\.be|vimeo\.com|streamable\.com|twitch\.tv)$")
CONSOLE = re.compile(r"\b(ps5|ps4|playstation|xbox|switch ?2?|nintendo)\b", re.I)
PC = re.compile(r"\b(pc|steam|epic|windows)\b", re.I)


def _host(u):
    try:
        return urlparse(u).netloc.lower().removeprefix("www.")
    except Exception:
        return ""


def reddit_parse(doc):
    """Posts do HTML do shreddit: título, votos, comentários, tipo, link externo, links do texto, data, mídia."""
    posts = []
    for m in re.finditer(r"<shreddit-post\s([^>]*)>(.*?)</shreddit-post>", doc, re.S):
        a, corpo = m.group(1), m.group(2)
        tit = _attr(a, "post-title")
        perm = _attr(a, "permalink")
        if not tit or not perm:
            continue
        tb = re.search(r'slot="text-body"[^>]*>(.*?)</div>', corpo, re.S)
        texto_html = tb.group(1) if tb else ""
        links_txt = [html.unescape(u) for u in re.findall(r'href="(https?://[^"]+)"', texto_html)]
        try:
            dt = datetime.fromisoformat((_attr(a, "created-timestamp") or "").replace("Z", "+00:00"))
        except Exception:
            dt = None
        thumb = None
        mt = re.search(r'<img[^>]+src="(https://(?:external-preview|preview|b\.thumbs)\.redd(?:it)?\.(?:it|com)/[^"]+)"', corpo)
        if mt:
            thumb = html.unescape(mt.group(1))
        def _num(v):
            try:
                return int(float(v or 0))
            except Exception:
                return 0
        posts.append({
            "titulo": tit, "permalink": "https://www.reddit.com" + perm, "tipo": _attr(a, "post-type") or "",
            "dominio": _attr(a, "domain") or "", "href": _attr(a, "content-href") or "",
            "votos": _num(_attr(a, "score")), "comentarios": _num(_attr(a, "comment-count")),
            "autor": _attr(a, "author"), "sub": _attr(a, "subreddit-prefixed-name"), "data": dt,
            "texto": limpa_html(texto_html)[:700], "links_texto": links_txt, "miniatura": thumb,
        })
    return posts


def reddit_aproveitavel(f, p):
    """(item ou None, motivo). Só post com notícia, repositório ou vídeo concreto."""
    if p["votos"] < int(f.get("min_votos", 0)):
        return None, f"poucos votos ({p['votos']})"
    candidatos = []
    if p["href"].startswith("http") and not HOSTS_IMAGEM.search(_host(p["href"])) and p["tipo"] not in ("image", "gallery", "text"):
        candidatos.append(p["href"])
    candidatos += [u for u in p["links_texto"] if not HOSTS_IMAGEM.search(_host(u))]
    link, tipo = None, None
    for u in candidatos:  # repo > vídeo > notícia
        h = _host(u)
        if HOSTS_REPO.search(h) and re.match(r"https?://[^/]+/[^/]+/[^/?#]+", u):
            link, tipo = u, "repo"; break
    if not link:
        for u in candidatos:
            if HOSTS_VIDEO.search(_host(u)):
                link, tipo = u, "video"; break
    if not link and candidatos:
        link, tipo = candidatos[0], "noticia"
    if not link and (p["tipo"] == "video" or p["dominio"] == "v.redd.it") and f.get("aceita_video_reddit"):
        link, tipo = p["permalink"], "video_reddit"
    if not link:
        return None, f"sem link concreto (tipo {p['tipo']}, domínio {p['dominio']})"
    if f.get("sem_console") and CONSOLE.search(p["titulo"]) and not PC.search(p["titulo"]):
        return None, "exclusivo de console"
    if f.get("filtro") and not re.search(f["filtro"], p["titulo"] + " " + p["texto"] + " " + link, re.I):
        return None, "fora do filtro do sub"
    midia = []
    if tipo == "repo":
        try:
            dono_repo = "/".join(urlparse(link).path.strip("/").split("/")[:2])
            if _host(link) == "github.com":
                rp = cliente().get(f"https://api.github.com/repos/{dono_repo}", headers={"Accept": "application/vnd.github+json"})
                if rp.status_code == 200:
                    rj = rp.json()
                    midia.append({"tipo": "repo", "url": rj["html_url"], "nome": rj["full_name"], "descricao": rj.get("description") or "",
                                  "estrelas": rj.get("stargazers_count", 0), "forks": rj.get("forks_count", 0),
                                  "issues": rj.get("open_issues_count", 0), "miniatura": rj["owner"].get("avatar_url"),
                                  "credito": "GitHub"})
        except Exception:
            pass
    if tipo == "video_reddit" and p["miniatura"]:
        midia.append({"tipo": "foto", "url": p["miniatura"], "miniatura": p["miniatura"], "credito": p["sub"], "origem": "feed"})
    resumo = (p["texto"] + " " if p["texto"] else "") + f"(post em {p['sub']} com {p['votos']} votos e {p['comentarios']} comentários)"
    it = item(f, p["titulo"], link, resumo, p["data"], None, social=p["votos"], midia=midia,
              extra={"discussao": p["permalink"], "credito": p["sub"], "credito_url": p["permalink"], "sub": p["sub"],
                     "votos": p["votos"], "comentarios": p["comentarios"], "tipo_reddit": tipo})
    return it, tipo


def _reddit_visita_sub(url, html_out, meta_out, proxy):
    """Roda NUM SUBPROCESSO: 1 navegador, 1 aba, 1 página; fecha tudo no fim. Mede o pico de memória do navegador."""
    import asyncio
    meta = {"url": url, "inicio": agora().isoformat()}
    pico = {"rss_mb": 0}
    parar = threading.Event()

    def mede():
        eu = os.getpid()
        while not parar.is_set():
            tot = 0
            for pid in os.listdir("/proc"):
                if not pid.isdigit():
                    continue
                try:
                    st = open(f"/proc/{pid}/status").read()
                    pp = int(re.search(r"PPid:\s+(\d+)", st).group(1))
                    # processo do navegador = qualquer descendente deste
                    anc, ok = pp, int(pid) == eu
                    for _ in range(6):
                        if ok or anc in (0, 1):
                            break
                        if anc == eu:
                            ok = True; break
                        anc = int(re.search(r"PPid:\s+(\d+)", open(f"/proc/{anc}/status").read()).group(1))
                    if ok:  # PSS (divide a memória compartilhada entre os processos do Chromium; RSS somado exagera)
                        mr = re.search(r"Pss:\s+(\d+)", open(f"/proc/{pid}/smaps_rollup").read())
                        tot += int(mr.group(1)) if mr else 0
                except Exception:
                    pass
            pico["rss_mb"] = max(pico["rss_mb"], tot // 1024)
            parar.wait(0.5)

    th = threading.Thread(target=mede, daemon=True); th.start()

    async def vai():
        from crawl4ai import AsyncWebCrawler, BrowserConfig, CrawlerRunConfig, CacheMode
        from crawl4ai.async_crawler_strategy import AsyncPlaywrightCrawlerStrategy
        try:
            from crawl4ai.browser_adapter import UndetectedAdapter
            adapt = UndetectedAdapter(); meta["modo"] = "undetected+stealth"
        except Exception as e:  # sem patchright: só o stealth do playwright
            adapt = None; meta["modo"] = f"stealth (sem undetected: {str(e)[:80]})"
        # memória (Nonve apertado): descarte agressivo de cache e teto do heap JS; imagens, vídeos e fontes bloqueados
        # (a miniatura sai do atributo src do HTML, não precisa baixar). Com tudo carregado o pico foi 1,2 GB (23/12).
        kw = dict(headless=True, enable_stealth=True, verbose=False, viewport_width=1366, viewport_height=900,
                  memory_saving_mode=True)
        if proxy:
            kw["proxy_config"] = {"server": proxy}
        bc = BrowserConfig(**kw)  # User-Agent: o padrão do Crawl4AI (Chrome comum)
        st = AsyncPlaywrightCrawlerStrategy(browser_config=bc, browser_adapter=adapt) if adapt else None
        cfg = CrawlerRunConfig(cache_mode=CacheMode.BYPASS, wait_until="domcontentloaded", delay_before_return_html=6,
                               page_timeout=60000, simulate_user=True, override_navigator=True, magic=True,
                               scan_full_page=True, max_scroll_steps=3, scroll_delay=1.5)
        bloqueados = {"n": 0}

        async def corta_midia(page, context=None, **_):
            async def rota(route):
                if route.request.resource_type in ("image", "media", "font"):
                    bloqueados["n"] += 1
                    await route.abort()
                else:
                    await route.continue_()
            await (context or page.context).route("**/*", rota)
            return page

        async with (AsyncWebCrawler(crawler_strategy=st, config=bc) if st else AsyncWebCrawler(config=bc)) as c:
            c.crawler_strategy.set_hook("on_page_context_created", corta_midia)
            r = await c.arun(url, config=cfg)
        meta["midia_bloqueada"] = bloqueados["n"]
        return r

    t0 = time.time()
    try:
        r = asyncio.run(vai())
        doc = r.html or ""
        open(html_out, "w").write(doc)
        meta.update(ok=bool(r.success), status=r.status_code, tamanho=len(doc), erro=(r.error_message or "")[:300])
    except Exception as e:
        meta.update(ok=False, status=None, tamanho=0, erro=f"{type(e).__name__}: {str(e)[:300]}")
    parar.set(); th.join(2)
    meta["segundos"] = round(time.time() - t0, 1)
    meta["mem_pico_mb"] = pico["rss_mb"]
    json.dump(meta, open(meta_out, "w"))


def reddit_bloqueio(doc, status):
    d = (doc or "")[:400000].lower()
    if status in (403, 429):
        return f"HTTP {status}"
    for marca, nome in (("prove your humanity", "captcha (Prove your humanity)"), ("g-recaptcha", "reCAPTCHA"),
                        ("blocked by network security", "bloqueio (network security)"),
                        ("whoa there, pardner", "bloqueio (rate limit)"), ("/login/?dest=", "pede login")):
        if marca in d and "<shreddit-post" not in d:
            return nome
    return None


def a_reddit_crawl4ai(f, forcar=False):
    sub = _sub(f)
    db = _rdb()
    try:
        with REDDIT_LOCK:  # 1 aba por vez e 1 visita por rodada
            vez, motivo = reddit_vez(f, db, forcar=forcar)
            if vez and REDDIT_RODADA["visitas"] >= 1 and not forcar:
                vez, motivo = False, "já houve 1 visita ao Reddit nesta rodada"
            if not vez:
                cache = _reddit_cache(f, db)
                REDDIT_STATUS[sub] = f"sem visita ({motivo}); {len(cache)} do cache"
                print(f"[reddit] r/{sub}: {REDDIT_STATUS[sub]}", flush=True)
                return cache
            REDDIT_RODADA["visitas"] += 1
            agora_iso = agora().isoformat()
            # grava a visita ANTES de abrir: se cair no meio, não tenta de novo antes de 6 h
            db.execute("insert or replace into reddit_visita values (?,?,?,?)", (sub, agora_iso, "visitando", motivo))
            db.commit()
            pasta = os.path.join(os.environ.get("RADAR_CACHE", os.path.dirname(os.environ.get("RADAR_ESTADO") or "/tmp/x")), "reddit")
            os.makedirs(pasta, exist_ok=True)
            h_out, m_out = os.path.join(pasta, f"{sub}.html"), os.path.join(pasta, f"{sub}.json")
            url = reddit_url(f)
            prox = os.environ.get("RADAR_REDDIT_PROXY", "")
            print(f"[reddit] r/{sub}: visitando {url} ({motivo})", flush=True)
            try:
                subprocess.run([sys.executable, os.path.abspath(__file__), "--reddit-visita", url, h_out, m_out, prox],
                               timeout=180, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except subprocess.TimeoutExpired:
                pass
            meta = json.load(open(m_out)) if os.path.exists(m_out) and os.path.getmtime(m_out) > time.time() - 300 else \
                {"ok": False, "erro": "subprocesso sem resposta (timeout 180 s)"}
            doc = open(h_out).read() if meta.get("tamanho") else ""
            bloq = reddit_bloqueio(doc, meta.get("status"))
            posts = reddit_parse(doc) if doc and not bloq else []
            if bloq or not meta.get("ok") or not posts:
                obs = bloq or meta.get("erro") or "página sem posts"
                db.execute("update reddit_visita set status=?, obs=? where sub=?", ("pulado", obs[:300], sub)); db.commit()
                cache = _reddit_cache(f, db)
                REDDIT_STATUS[sub] = (f"PULADO nesta janela: {obs[:160]} (HTTP {meta.get('status')}, {meta.get('segundos')} s, "
                                      f"navegador {meta.get('mem_pico_mb')} MB); {len(cache)} do cache")
                print(f"[reddit] r/{sub}: {REDDIT_STATUS[sub]}", flush=True)
                return cache
            itens, descartes = [], []
            for p in posts:
                it, mot = reddit_aproveitavel(f, p)
                if it:
                    itens.append(it)
                else:
                    descartes.append(f"{p['titulo'][:50]!r}: {mot}")
            for it in itens:
                js = dict(it); js["data"] = it["data"].isoformat() if it["data"] else None
                db.execute("insert or replace into reddit_itens values (?,?,?,?)",
                           (sub, it["url"], json.dumps(js, ensure_ascii=False, default=str), agora_iso))
            db.execute("update reddit_visita set status=?, obs=? where sub=?",
                       ("ok", f"{len(posts)} posts, {len(itens)} aproveitáveis, {meta.get('mem_pico_mb')} MB", sub))
            db.execute("delete from reddit_itens where coletado < ?", ((agora() - timedelta(days=3)).isoformat(),))
            db.commit()
            REDDIT_STATUS[sub] = (f"visitado ({meta.get('modo')}): HTTP {meta.get('status')}, {len(posts)} posts, "
                                  f"{len(itens)} aproveitáveis, {meta.get('segundos')} s, navegador pico {meta.get('mem_pico_mb')} MB, "
                                  f"{meta.get('midia_bloqueada')} imagens/vídeos não baixados")
            print(f"[reddit] r/{sub}: {REDDIT_STATUS[sub]}", flush=True)
            for d in descartes[:30]:
                print(f"[reddit]   descartado {d}", flush=True)
            for it in itens:
                print(f"[reddit]   ok [{it['extra']['tipo_reddit']}] {it['titulo'][:70]!r} -> {it['url'][:90]} "
                      f"({it['extra']['votos']} votos)", flush=True)
            return itens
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


def a_scrapling(f):
    """Página sem feed: lista links com Scrapling (Fetcher HTTP com impersonação) e lê data/og de cada matéria."""
    from scrapling.fetchers import Fetcher
    pg = Fetcher.get(f["url"], proxy=PROXY_SCR, impersonate="chrome", timeout=30,
                     stealthy_headers=True)
    if pg.status != 200:
        raise RuntimeError(f"HTTP {pg.status}")
    links = []
    for a in pg.css(f["seletor"]):
        href = a.attrib.get("href", "")
        if not href:
            continue
        if href.startswith("/"):
            p = urlparse(f["url"])
            href = f"{p.scheme}://{p.netloc}{href}"
        txt = re.sub(r"\s+", " ", a.get_all_text(strip=True) or "").strip()
        if href.rstrip("/") == f["url"].rstrip("/") or len(txt) < 12:
            continue
        if href not in [l[0] for l in links]:
            links.append((href, txt))
    out = []
    for href, txt in links[: f.get("max", 6)]:
        meta = ler_pagina(href, texto=False)
        out.append(item(f, meta.get("titulo") or txt, href, meta.get("descricao", ""), meta.get("data"), meta.get("imagem"),
                        midia=meta.get("midia")))
    if not out:
        raise RuntimeError("nenhum link com o seletor")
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
    "nvidia_driver": a_nvidia_driver, "epic_free": a_epic_free, "github_busca": a_github_busca, "scrapling": a_scrapling,
    "reddit_crawl4ai": a_reddit_crawl4ai,
}


def coletar_fonte(f):
    its = ADAPT[f["tipo"]](f)
    if f.get("filtro") and f["tipo"] != "reddit_crawl4ai":  # no Reddit o filtro já foi aplicado (título+texto+link)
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


def ler_pagina(url: str, texto: bool = True, max_chars: int = 6000) -> dict:
    res = {"url": url}
    try:
        r = cliente().get(url)
        doc = r.text
        if r.status_code >= 400 or len(doc) < 500:
            from scrapling.fetchers import Fetcher
            pg = Fetcher.get(url, proxy=PROXY_SCR, impersonate="chrome", timeout=30,
                             stealthy_headers=True)
            doc = pg.html_content if hasattr(pg, "html_content") else pg.body.decode("utf-8", "ignore")
        res["url_final"] = re.sub(r"[?&]utm_[^&#]*", "", str(r.url)).rstrip("?&")
    except Exception as e:
        res["erro"] = str(e)[:200]
        return res
    res["titulo"] = _meta(doc, "og:title", "twitter:title")
    res["descricao"] = _meta(doc, "og:description", "description", "twitter:description")
    img = _meta(doc, "og:image:secure_url", "og:image", "twitter:image", "twitter:image:src")
    res["imagem"] = img
    pub = _meta(doc, "article:published_time", "datePublished", "pubdate", "og:updated_time")
    if not pub:
        m = re.search(r'"datePublished"\s*:\s*"([^"]+)"', doc)
        pub = m.group(1) if m else None
    if pub:
        try:
            dt = datetime.fromisoformat(pub.replace("Z", "+00:00"))
            res["data"] = dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except Exception:
            pass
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


if __name__ == "__main__" and len(sys.argv) >= 5 and sys.argv[1] == "--reddit-visita":
    _reddit_visita_sub(sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5] if len(sys.argv) > 5 else "")
