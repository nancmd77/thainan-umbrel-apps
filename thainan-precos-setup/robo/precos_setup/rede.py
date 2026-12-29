"""Acesso direto, limitado e sem redirecionamentos automáticos."""

import random
import re
import time
from http.client import HTTPException
from http.cookiejar import CookieJar
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, HTTPRedirectHandler, ProxyHandler, Request, build_opener

TIMEOUT = 30
MAX_PAGINA = 8 * 1024 * 1024
REDIRECIONAMENTOS = {301, 302, 303, 307, 308}
SINAIS = re.compile(r"Just a moment|cf-chl|challenge-platform|captcha|Access denied|Attention Required|Robot Check", re.I)


class Bloqueio(Exception):
    pass


class Limite(Exception):
    pass


class ErroFonte(Exception):
    pass


class SemRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def abridor(*handlers):
    return build_opener(ProxyHandler({}), SemRedirect(), *handlers)


_direto = abridor()


def urlopen(req, *, timeout=TIMEOUT, opener=None):
    return (opener or _direto).open(req, timeout=timeout)


def checar_pagina(texto, fonte, tem_dados):
    if not tem_dados:
        motivo = "desafio de acesso" if SINAIS.search(texto[:20_000]) else "página sem dados"
        raise Bloqueio(f"{fonte}: {motivo}")


class Cliente:
    def __init__(self):
        self.ultimo_pedido = None
        self.buscape = abridor(HTTPCookieProcessor(CookieJar()))
        self.limitadas = set()
        self.tentadas = set()

    def limitar(self, fonte, motivo):
        self.limitadas.add(fonte)
        raise Limite(f"{fonte}: {motivo}")

    def pedir(self, url, fonte, *, dados=None, headers=None):
        if fonte in self.limitadas:
            raise Limite(f"{fonte}: limite de chamadas nesta rodada")
        if self.ultimo_pedido is not None:
            espera = random.uniform(4, 9) - (time.monotonic() - self.ultimo_pedido)
            if espera > 0:
                time.sleep(espera)
        self.ultimo_pedido = time.monotonic()
        req = Request(url, data=dados, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131 Safari/537.36",
            "Accept-Language": "pt-BR,pt;q=0.9",
            **(headers or {}),
        })
        self.tentadas.add(fonte)
        try:
            with urlopen(req, opener=self.buscape if fonte == "buscape" else None) as resposta:
                codigo = resposta.getcode()
                local = resposta.headers.get("Location")
                bruto = resposta.read(MAX_PAGINA + 1) if codigo == 200 else b""
        except HTTPError as exc:
            with exc:
                codigo = exc.code
                local = exc.headers.get("Location") if exc.headers else None
                bruto = b""
        except (OSError, HTTPException, ValueError):
            raise ErroFonte(f"{fonte}: falha de rede") from None
        if codigo == 429:
            self.limitar(fonte, "HTTP 429")
        if codigo in {403, 503}:
            raise Bloqueio(f"{fonte}: HTTP {codigo}")
        if codigo not in {200, 404, 410} | REDIRECIONAMENTOS:
            raise ErroFonte(f"{fonte}: HTTP {codigo}")
        if len(bruto) > MAX_PAGINA:
            raise ErroFonte(f"{fonte}: resposta grande demais")
        return codigo, local, bruto.decode("utf-8", errors="replace")
