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
    # Reddit exige login/OAuth desde 2026. Testado de novo em 23/12/2026 com Scrapling 0.5.4 pelo exit node (sem conta):
    # Fetcher .json/api.reddit.com/svc/shreddit = 403 "You've been blocked by network security"; old/sh/i.reddit =
    # redireciona pro login; StealthyFetcher (Chromium headless) em /top/?t=day e /new/ = 200 com página
    # "Prove your humanity" (reCAPTCHA) e, depois de 3 acessos, 403 de bloqueio. Fica desligado.
    raise RuntimeError("reddit bloqueado sem login (reCAPTCHA/403)")


a_reddit_busca = a_reddit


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
