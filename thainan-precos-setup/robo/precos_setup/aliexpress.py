import hmac
import json
import re
import time
from decimal import Decimal
from urllib.parse import urlencode

from . import leitura, rede, validade

URL = "https://api-sg.aliexpress.com/sync"


def assinar(params, segredo):
    base = "".join(k + str(params[k]) for k in sorted(params))
    return hmac.digest(segredo.encode(), base.encode(), "sha256").hex().upper()


def ler(pid, cliente, appkey, segredo):
    if not isinstance(pid, str) or not re.fullmatch(r"\d{1,20}", pid):
        raise ValueError("id do AliExpress inválido no cadastro")
    params = {
        "app_key": appkey, "method": "aliexpress.affiliate.productdetail.get", "sign_method": "sha256",
        "timestamp": str(time.time_ns() // 1_000_000), "format": "json", "v": "2.0",
        "product_ids": pid, "target_currency": "BRL", "target_language": "PT", "country": "BR",
        "tracking_id": "default",
    }
    params["sign"] = assinar(params, segredo)
    codigo, _, texto = cliente.pedir(URL, "aliexpress", dados=urlencode(params).encode(),
                                    headers={"Content-Type": "application/x-www-form-urlencoded;charset=utf-8"})
    if codigo != 200:
        raise rede.ErroFonte("aliexpress: resposta inesperada da API")
    if texto.lstrip().startswith("<"):
        rede.checar_pagina(texto, "aliexpress", False)
    resposta = json.loads(texto, parse_float=Decimal)
    erro = resposta.get("error_response")
    if erro:
        if erro.get("code") == "ApiCallLimit":
            raise rede.Bloqueio("aliexpress: limite de chamadas da API")
        raise rede.ErroFonte("aliexpress: a API recusou a consulta")
    detalhe = resposta.get("aliexpress_affiliate_productdetail_get_response") or {}
    resultado = detalhe.get("resp_result") or {}
    if not resultado or str(resultado.get("resp_code", 200)) != "200":
        raise rede.ErroFonte("aliexpress: resultado inesperado da API")
    produtos = ((resultado.get("result") or {}).get("products") or {}).get("product") or []
    for p in produtos:
        if str(p.get("product_id")) != pid or p.get("target_sale_price_currency", "BRL") != "BRL":
            continue
        original = p.get("target_original_price") if p.get("target_original_price_currency", "BRL") == "BRL" else None
        return leitura("aliexpress", p.get("target_sale_price"), original, validade.agora(), "aliexpress",
                       p.get("promotion_link") or f"https://www.aliexpress.com/item/{pid}.html")
    return None
