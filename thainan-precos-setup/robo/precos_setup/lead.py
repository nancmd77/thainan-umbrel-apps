"""Do oid do Buscapé ao primeiro destino de loja conhecido, sem visitar a loja."""

import html
import re
from urllib.parse import urlencode, urljoin, urlsplit, urlunsplit

from . import links, rede
from .estado import gravar_json, ler_json

BASE = "https://www.buscape.com.br"
MAX_OID = 200
SEGUNDO_LEAD = re.compile(r"(?:https://www\.buscape\.com\.br)?/lead\?[^\s\"'<>]*logAndRedirect=1[^\s\"'<>]*")


def endereco(url):
    try:
        p = links.partes(urljoin(BASE, url))
    except ValueError:
        return None
    if p and p.scheme == "https" and p.hostname in links.BUSCAPE:
        return urlunsplit(("https", p.hostname, p.path, p.query, ""))
    return None


def abrir(cliente, url, *, lead=False):
    url = endereco(url)
    visitados = set()
    for _ in range(10):
        if not url:
            return None, None
        if url in visitados:
            break
        visitados.add(url)
        codigo, local, texto = cliente.pedir(url, "buscape")
        if codigo == 200:
            return texto, None
        if codigo not in rede.REDIRECIONAMENTOS or not local:
            return None, None
        try:
            alvo = urljoin(url, local)
        except ValueError:
            return None, None
        url = endereco(alvo)
        if not url:
            return None, links.destino_loja(alvo) if lead else None
    raise rede.Bloqueio("buscape: redirecionamento sem destino")


class Resolver:
    def __init__(self, cliente, caminho, gravar=True):
        self.cliente = cliente
        self.caminho = caminho
        self.gravar = gravar
        try:
            cache = ler_json(caminho)
        except (OSError, ValueError):
            cache = {}
        self.cache = cache if isinstance(cache, dict) else {}

    def resolver(self, oid):
        oid = str(oid)
        if not oid or len(oid) > MAX_OID:
            return None
        if url := links.destino_loja(self.cache.get(oid)):
            return url
        texto, url = abrir(self.cliente, "/lead?" + urlencode({"oid": oid, "channel": 86}), lead=True)
        if texto is not None:
            m = SEGUNDO_LEAD.search(html.unescape(texto).replace(r"\u0026", "&").replace(r"\/", "/"))
            rede.checar_pagina(texto, "buscape", bool(m))
            segundo = endereco(m[0])
            if segundo and urlsplit(segundo).path == "/lead":
                texto, url = abrir(self.cliente, segundo, lead=True)
                if texto is not None:
                    raise rede.Bloqueio("buscape: lead sem destino")
        if url:
            # Evita que o cache de oids históricos cresça indefinidamente.
            if len(self.cache) >= 2048:
                self.cache.pop(next(iter(self.cache)))
            self.cache[oid] = url
            if self.gravar:
                gravar_json(self.caminho, self.cache)
        return url
