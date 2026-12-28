import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

ALIASES = (
    ("magalu", ("magazine luiza", "magalu")), ("amazon", ("amazon",)),
    ("kabum", ("kabum",)), ("terabyte", ("terabyte",)), ("pichau", ("pichau",)),
    ("aliexpress", ("aliexpress", "ali express")), ("mercado livre", ("mercado livre", "mercadolivre")),
    ("tiktok shop", ("tiktok",)), ("maxxi tech", ("maxxi tech", "maxxitech")),
    ("foto centro", ("foto centro", "fotocentro")),
)
# Hosts e lojas canônicas do contrato da PR A (#156). O robô não visita os destinos dos leads.
LOJAS_POR_HOST = {
    "magazineluiza.com.br": "magalu",
    "amazon.com.br": "amazon",
    "link.amazon": "amazon",
    "amzn.to": "amazon",
    "kabum.com.br": "kabum",
    "terabyteshop.com.br": "terabyte",
    "pichau.com.br": "pichau",
    "aliexpress.com": "aliexpress",
    "pt.aliexpress.com": "aliexpress",
    "s.click.aliexpress.com": "aliexpress",
    "tiktok.com": "tiktok shop",
    "vt.tiktok.com": "tiktok shop",
    "shop.tiktok.com": "tiktok shop",
    "mercadolivre.com.br": "mercado livre",
    "mercadolivre.com": "mercado livre",
    "fotocentro.com.br": "foto centro",
    "maxxitech.com.br": "maxxi tech",
}
BUSCAPE = frozenset({"www.buscape.com.br", "buscape.com.br"})
RASTREIO = re.compile(
    r"^(linkCode|ascsubtag|th|psc|content|utm_.*|partner_id|seller_id|gclid|fbclid|gad.*|"
    r"zanpid|ref_?|tag|aff.*|channel|campaign.*|origem|source|cm_.*|_?ga.*|srsltid|mkt_.*|sid)$", re.I,
)


def nome_loja(nome):
    if not isinstance(nome, str):
        return ""
    nome = " ".join(nome.split(",", 1)[0].lower().split())
    if not nome.isprintable():
        return ""
    return next((curto for curto, nomes in ALIASES if any(n in nome for n in nomes)), nome)


def partes(url):
    if not isinstance(url, str) or not url or "\\" in url or not url.isprintable() or any(c.isspace() for c in url):
        return None
    try:
        p = urlsplit(url)
        if not p.hostname or p.username is not None or p.password is not None:
            return None
        if p.scheme in {"http", "https"} and p.port in {None, 443 if p.scheme == "https" else 80}:
            return p
    except ValueError:
        pass
    return None


def loja_do_host(host):
    return LOJAS_POR_HOST.get(re.sub(r"^(?:www|m)\.", "", host.lower()))


def destino_loja(url):
    p = partes(url)
    if p is None or len(url) > 2000 or not loja_do_host(p.hostname):
        return None
    return urlunsplit(("https", p.hostname, p.path, p.query, ""))


def limpa(url):
    url = destino_loja(url)
    if not url:
        return None
    p = urlsplit(url)
    loja = loja_do_host(p.hostname)
    q = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if not RASTREIO.fullmatch(k)]
    if loja == "terabyte":
        q = [(k, v) for k, v in q if k.lower() not in {"p", "pl"}] + [("p", "96267")]
    path = re.sub(r"/in/mnpc/?$", "/", p.path) if loja == "magalu" else p.path
    return destino_loja(urlunsplit(("https", p.netloc, path, urlencode(q), "")))


def conhecidas(item):
    lojas = {}
    for entrada in item.get("lojas_conhecidas", []):
        url = destino_loja(entrada["url"])
        if url:
            lojas.setdefault(loja_do_host(urlsplit(url).hostname), url)
    return lojas
