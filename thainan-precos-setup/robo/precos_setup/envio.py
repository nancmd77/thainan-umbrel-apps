import json
import os
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import quote, quote_plus, urlsplit
from urllib.request import Request

from . import rede
from .estado import caminho_token, ler_segredo

MAX_LOTE = 300
MAX_RESPOSTA = 256 * 1024
CAMINHO = "/api/admin/setup-precos"


class ErroGravacao(Exception):
    pass


class RespostaIndeterminada(Exception):
    def __init__(self, motivo):
        super().__init__(f"resultado indeterminado: {motivo}")


def lotes(precos):
    return [precos[i:i + MAX_LOTE] for i in range(0, len(precos), MAX_LOTE)] or [[]]


def redigir(texto, segredos):
    variantes = {v for s in segredos if s for v in (s, quote(s, safe=""), quote_plus(s))}
    for valor in sorted(variantes, key=len, reverse=True):
        texto = texto.replace(valor, "[oculto]")
    return " ".join("".join(c for c in texto if c.isprintable() or c.isspace()).split())


def erro_http(codigo, resposta, segredos):
    try:
        d = json.loads(resposta.read(8192))
        erro = d.get("erro") if isinstance(d, dict) else None
        if isinstance(erro, str):
            erro = redigir(erro, segredos)[:180]
            if erro:
                return ErroGravacao(f"HTTP {codigo}: {erro}")
    except (ValueError, OSError, HTTPException):
        pass
    return ErroGravacao(f"HTTP {codigo}")


def ler_aplicados(bruto, lote):
    def constante_invalida(_):
        raise ValueError

    if len(bruto) > MAX_RESPOSTA:
        raise RespostaIndeterminada("corpo acima de 256 KB")
    try:
        dados = json.loads(bruto, parse_constant=constante_invalida)
    except (ValueError, RecursionError):
        raise RespostaIndeterminada("JSON inválido") from None
    if not isinstance(dados, dict):
        raise RespostaIndeterminada("JSON não é um objeto")
    if dados.get("ok") is not True:
        raise RespostaIndeterminada("ok não é true")
    gravados, ignorados = dados.get("gravados"), dados.get("ignorados")
    if any(type(n) is not int or n < 0 for n in (gravados, ignorados)):
        raise RespostaIndeterminada("contagens inválidas")
    if not isinstance(dados.get("aviso"), bool):
        raise RespostaIndeterminada("aviso não é booleano")
    aplicados = dados.get("aplicados")
    if not isinstance(aplicados, list):
        raise RespostaIndeterminada("aplicados não é uma lista")
    enviados = {(preco["item_id"], preco["loja"]) for preco in lote}
    pares = set()
    for aplicado in aplicados:
        if (not isinstance(aplicado, dict) or not isinstance(aplicado.get("item_id"), str)
                or not isinstance(aplicado.get("loja"), str)):
            raise RespostaIndeterminada("par inválido em aplicados")
        par = aplicado["item_id"], aplicado["loja"]
        if par in pares:
            raise RespostaIndeterminada("par repetido em aplicados")
        if par not in enviados:
            raise RespostaIndeterminada("par fora do lote em aplicados")
        pares.add(par)
    if gravados != len(aplicados) or gravados + ignorados != len(lote):
        raise RespostaIndeterminada("contagens inconsistentes")
    return pares


class Clube:
    def __init__(self, data, segredos=()):
        self.token = ler_segredo(caminho_token(data))
        self.segredos = (self.token, *segredos)
        self.base = os.environ.get("CLUBE_URL", "")

    def enviar(self, rodada, precos):
        """Retorna os pares aplicados; lança ErroGravacao no envio ou RespostaIndeterminada num 200 inválido."""
        if len(self.token) < 32 or not self.token.isascii() or not self.token.isprintable():
            raise ErroGravacao("token do robô ausente ou inválido")
        try:
            p = urlsplit(self.base)
            if (p.scheme not in {"http", "https"} or not p.hostname or p.username is not None
                    or p.path not in {"", "/"} or "?" in self.base or "#" in self.base
                    or "\\" in self.base or not self.base.isprintable() or any(c.isspace() for c in self.base)):
                raise ValueError
            if p.port == 0:
                raise ValueError
            url = self.base.rstrip("/") + CAMINHO
        except ValueError:
            raise ErroGravacao("CLUBE_URL ausente ou inválida") from None
        try:
            req = Request(url, data=json.dumps({"rodada": rodada, "precos": precos}).encode(),
                          headers={"Content-Type": "application/json", "x-setup-precos-token": self.token})
            with rede.urlopen(req, timeout=30) as resposta:
                codigo = resposta.getcode()
                if codigo != 200:
                    raise erro_http(codigo, resposta, self.segredos)
                try:
                    bruto = resposta.read(MAX_RESPOSTA + 1)
                except (OSError, HTTPException, ValueError):
                    raise RespostaIndeterminada("não foi possível ler o corpo") from None
                return ler_aplicados(bruto, precos)
        except HTTPError as exc:
            with exc:
                raise erro_http(exc.code, exc, self.segredos) from None
        except (OSError, HTTPException, ValueError):
            raise ErroGravacao("falha de rede ao gravar no clube") from None


def avisar(url, mensagem):
    try:
        p = urlsplit(url)
        if (p.scheme != "https" or not p.hostname or p.username is not None or p.fragment
                or "\\" in url or not url.isprintable() or any(c.isspace() for c in url)):
            return False
        req = Request(url, data=mensagem.encode(), headers={"Content-Type": "text/plain; charset=utf-8"})
        with rede.urlopen(req, timeout=30) as resposta:
            return 200 <= resposta.getcode() < 300
    except HTTPError as exc:
        exc.close()
    except (OSError, HTTPException, ValueError):
        pass
    return False
