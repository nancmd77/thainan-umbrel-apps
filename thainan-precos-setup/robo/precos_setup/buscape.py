import json
import re
from decimal import Decimal
from urllib.parse import urlencode, urlsplit, urlunsplit

from . import centavos, lead, links, leitura, rede, validade

NEXT_DATA = re.compile(r'<script\b[^>]*\sid=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script\s*>', re.S | re.I)


def dados(cliente, url):
    texto, _ = lead.abrir(cliente, url)
    if texto is None:
        return None
    m = NEXT_DATA.search(texto)
    rede.checar_pagina(texto, "buscape", bool(m))
    try:
        estado = json.loads(m[1], parse_float=Decimal)["props"]["initialReduxState"]
        if isinstance(estado, dict):
            return estado
    except (ValueError, KeyError, TypeError):
        pass
    raise rede.Bloqueio("buscape: página sem dados de produto")


def ofertas(cliente, url):
    estado = dados(cliente, url)
    if estado is not None:
        dados_ofertas = estado.get("offers")
        if isinstance(dados_ofertas, dict):
            lista = dados_ofertas.get("offerList") or dados_ofertas.get("displayOffers")
            if isinstance(lista, list):
                return lista
            if dados_ofertas.get("offerList") == []:
                return []
        raise rede.Bloqueio("buscape: página sem dados de ofertas")
    return []


def hits(cliente, q, ordenar):
    query = {"q": q}
    if ordenar:
        query["sortBy"] = "price_asc"
    estado = dados(cliente, "/search?" + urlencode(query))
    if estado is not None:
        indice = estado.get("hits")
        if not isinstance(indice, dict) or not isinstance(indice.get("hits"), list):
            raise rede.Bloqueio("buscape: página sem dados de busca")
        return indice["hits"]
    return []


def coletar(config, cliente):
    if not config or config.get("pular"):
        return []
    casar = re.compile(config["casar"], re.I)
    fora = re.compile(config.get("fora") or r"(?!)", re.I)
    piso = centavos(config.get("min")) or 0
    por_oid = {}
    visitadas = set()

    def serve(nome):
        return isinstance(nome, str) and casar.search(nome) and not fora.search(nome)

    def anotar(oferta, oid, vendedor):
        if type(oid) not in (str, int) or not oid or oferta.get("stock") in (False, 0):
            return
        loja = links.nome_loja(vendedor)
        if not 1 <= len(loja) <= 40:
            return
        # O Buscapé não tem "de" da loja: totalParceledValue é o total a prazo,
        # priceHistory é o menor do dia entre lojas e priceTip é a mediana do produto.
        # O "de" vem do histórico do servidor (fase 2).
        lido = leitura(loja, oferta.get("price"), None, validade.agora(), "buscape", oid=str(oid))
        if lido and lido.preco_centavos >= piso:
            chave = (loja, lido.oid)
            antigo = por_oid.get(chave)
            if antigo is None or lido.preco_centavos < antigo.preco_centavos:
                por_oid[chave] = lido

    def produto(url):
        if not isinstance(url, str) or not url or not (url := lead.endereco(url)):
            return
        p = urlsplit(url)
        url = urlunsplit((p.scheme, p.netloc, p.path, "", ""))
        if url in visitadas:
            return
        visitadas.add(url)
        for oferta in ofertas(cliente, url):
            if isinstance(oferta, dict) and serve(oferta.get("name")):
                anotar(oferta, oferta.get("id"), oferta.get("sellerName"))

    for q in config["q"]:
        for ordenar in (False, True):
            for hit in hits(cliente, q, ordenar):
                if not isinstance(hit, dict) or not serve(hit.get("name")):
                    continue
                if hit.get("type") == "offer":
                    anotar(hit, hit.get("sourceId"), hit.get("merchantName"))
                else:
                    produto(hit.get("url"))
    for url in config.get("urls", []):
        produto(url)

    return list(por_oid.values())
