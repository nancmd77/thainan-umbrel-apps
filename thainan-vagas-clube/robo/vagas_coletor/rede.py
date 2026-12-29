"""HTTP direto e limitado. URLs de resultados nunca são destinos do transporte."""

import json
import re
from contextlib import contextmanager
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from . import __version__

USER_AGENT = f"thainan-vagas-clube/{__version__} (+https://clube.thainancaldeira.com.br)"
ERROS_HTTP = (OSError, HTTPException, ValueError)
DOMINIOS_SOCIAIS = ("x.com", "twitter.com", "threads.com", "threads.net", "xcancel.com", "x.latent.space",
                    "teapawt.org", "xitter.cf")


class SemRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def abridor():
    return build_opener(ProxyHandler({}), SemRedirect())


_direto = abridor()


def url_http(url, *, esquemas=("http", "https")):
    if (not isinstance(url, str) or not url or not url.isprintable()
            or any(c.isspace() or c in "\\<>" for c in url)):
        raise ValueError("url inválida")
    p = urlsplit(url)
    if (p.scheme not in esquemas or not p.hostname or not p.hostname.isascii()
            or not re.fullmatch(r"[a-zA-Z0-9_.:\-]+", p.hostname)
            or p.username is not None or p.port == 0):
        raise ValueError("url inválida")
    return p


def host_social(host):
    host = host.lower().rstrip(".")
    return host.startswith(("nitter.", "www.nitter.")) or any(
        host == dominio or host.endswith("." + dominio) for dominio in DOMINIOS_SOCIAIS
    )


def destino(base, rota, *, esquemas=("http", "https")):
    p = url_http(base, esquemas=esquemas)
    if host_social(p.hostname) or "?" in base or "#" in base:
        raise ValueError("destino inválido")
    return base.rstrip("/") + rota


def urlopen(req, *, timeout):
    return _direto.open(req, timeout=timeout)


@contextmanager
def abrir(url, *, timeout, corpo=None, headers=None):
    p = url_http(url)
    if p.fragment or host_social(p.hostname):
        raise ValueError("destino inválido")
    req = Request(url, data=corpo, headers=headers or {})
    req.add_header("User-Agent", USER_AGENT)  # urllib normaliza o nome, inclusive se já veio no pedido.
    try:
        resposta = urlopen(req, timeout=timeout)
    except HTTPError as exc:
        resposta = exc
    with resposta:
        yield resposta


def ler_bytes(resposta, limite):
    tamanho = resposta.headers.get("Content-Length")
    bruto = resposta.read(limite + 1)
    if len(bruto) > limite or (tamanho is not None and len(bruto) != int(tamanho)):
        raise ValueError("tamanho de resposta inválido")
    return bruto


def json_bytes(objeto):
    return json.dumps(objeto, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")


def ler_json(bruto):
    def invalido(_):
        raise ValueError("constante JSON inválida")

    def objeto(pares):
        resultado = dict(pares)
        if len(resultado) != len(pares):
            raise ValueError("chave JSON repetida")
        return resultado

    try:
        return json.loads(bruto, parse_constant=invalido, object_pairs_hook=objeto)
    except (ValueError, RecursionError):
        raise ValueError("resposta JSON inválida") from None
