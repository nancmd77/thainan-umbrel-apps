"""Canonicaliza somente URLs de posts e limita o texto devolvido pela busca."""

import re
from dataclasses import dataclass
from html import unescape

from . import rede

HOSTS_X = {"x.com", "www.x.com", "twitter.com", "www.twitter.com", "mobile.twitter.com", "xcancel.com", "x.latent.space",
           "teapawt.org", "www.teapawt.org", "xitter.cf", "www.xitter.cf"}
HOSTS_THREADS = {"threads.com", "www.threads.com", "threads.net", "www.threads.net"}
X = re.compile(r"/([a-zA-Z0-9_]{1,15})/status/([1-9][0-9]{0,19})(?:/(?:photo|video)/[0-9]+)?/?")
THREADS = re.compile(r"/@([a-zA-Z0-9_.]{1,30})/post/([a-zA-Z0-9_-]{1,64})(?:/[^/?#]*)?/?")
TAG = re.compile(r"<[^<>]{0,240}>")
EMAIL = re.compile(r"[\w.+%-]+@[\w.-]+\.[a-z]{2,}", re.IGNORECASE)
TELEFONE = re.compile(r"(?<!\w)\+?\d[\d .()\-]{6,}\d(?!\w)")
URL_NO_TEXTO = re.compile(
    r'''(?<![\w@.+%\-])((?:[a-z][a-z\d+.-]*://|www\.(?![^\s/:?#<>"']*@))[^\s<>"']+)''', re.IGNORECASE,
)


ELIPSE = re.compile(r"\.{3}|…")


@dataclass(frozen=True)
class Post:
    rede: str
    post_id: str
    usuario: str
    post_url: str

    @property
    def chave(self):
        return self.rede, self.post_id


def canonicalizar(url):
    if not isinstance(url, str) or len(url) > 4096:
        return None
    try:
        p = rede.url_http(url)
    except ValueError:
        return None
    if p.port is not None:
        return None
    host = p.hostname.rstrip(".")
    if host in HOSTS_X or host.startswith(("nitter.", "www.nitter.")):
        if m := X.fullmatch(p.path):
            usuario, post_id = m.groups()
            if int(post_id) < 2**64:
                return Post("x", post_id, usuario, f"https://x.com/{usuario}/status/{post_id}")
    elif host in HOSTS_THREADS:
        if m := THREADS.fullmatch(p.path):
            usuario, post_id = m.groups()
            return Post("threads", post_id, usuario, f"https://www.threads.com/@{usuario}/post/{post_id}")
    return None


def sem_contatos(texto):
    texto = EMAIL.sub(" ", texto)
    return TELEFONE.sub(lambda m: " " if 8 <= sum(c.isdecimal() for c in m[0]) <= 15 else m[0], texto)


def texto(valor, limite):
    if not isinstance(valor, str):
        return ""
    bruto = valor[:limite * 4]
    if len(valor) > len(bruto):
        bruto = re.sub(r"\S+$", "", bruto)
    partes = URL_NO_TEXTO.split(TAG.sub(" ", unescape(bruto)))
    # Separe as URLs originais antes de remover contatos. Um caminho numérico não é telefone.
    partes[::2] = [sem_contatos(p) for p in partes[::2]]
    partes[1::2] = [p if p.isprintable() else " " for p in partes[1::2]]
    limpo = " ".join("".join(c if c.isprintable() else " " for c in "".join(partes)).split())
    for url in URL_NO_TEXTO.finditer(limpo):
        if url.start() < limite < url.end():
            limite = url.start()  # Não entrega à IA uma URL truncada.
            break
    return limpo[:limite].rstrip()


def primeiro_segmento(parte):
    inicio = 0
    # Só procura separadores entre URLs, nunca corta dentro delas.
    for url in URL_NO_TEXTO.finditer(parte):
        if elipse := ELIPSE.search(parte, inicio, url.start()):
            return parte[:elipse.start()].strip()
        inicio = url.end()
    elipse = ELIPSE.search(parte, inicio)
    return parte[:elipse.start()].strip() if elipse else parte.strip()


def links_https(titulo, trecho, *, preservar_elipse=False):
    links = set()
    for url in URL_NO_TEXTO.finditer(titulo + " " + trecho):
        inteiro = url[0]
        if inteiro.lower().startswith("https://"):
            link = inteiro.rstrip(".,;!?)]}")
            if preservar_elipse and "..." in inteiro[len(link):]:
                link = inteiro.rstrip(",;!?)]}")
            links.add(link)
    return links


def trechos(resultado, rede_post=None, *, com_links=False):
    titulo = texto(resultado.get("title"), 300)
    trecho = next((t for nome in ("content", "snippet", "description") if (t := texto(resultado.get(nome), 1800))), "")
    if com_links:
        links = links_https(titulo, trecho, preservar_elipse=rede_post == "threads")
    if rede_post == "threads":
        titulo, trecho = primeiro_segmento(titulo), primeiro_segmento(trecho)
        if com_links:
            links &= links_https(titulo, trecho, preservar_elipse=True)
    return (titulo, trecho, links) if com_links else (titulo, trecho)
