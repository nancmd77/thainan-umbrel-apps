"""Leituras do setup, sem dependências além da biblioteca padrão."""

import re
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

BRL = re.compile(r"(?:\d{1,3}(?:\.\d{3})+|\d+),\d{1,2}")
NUMERO = re.compile(r"\d+(?:\.\d+)?")


def centavos(valor):
    texto = str(valor).strip().removeprefix("R$").strip()
    if len(texto) > 32:
        return None
    if BRL.fullmatch(texto):
        texto = texto.replace(".", "").replace(",", ".")
    if not NUMERO.fullmatch(texto):
        return None
    valor = Decimal(texto)
    if not 0 < valor <= 100_000:  # Limite do contrato do clube em reais.
        return None
    return int((valor * 100).to_integral_value(rounding=ROUND_HALF_UP)) or None


@dataclass(frozen=True)
class Leitura:
    loja: str
    preco_centavos: int
    preco_de_centavos: int | None
    quando: datetime
    fonte: str
    url: str | None = None
    oid: str | None = None


def leitura(loja, preco, original, quando, fonte, url=None, *, oid=None):
    preco = centavos(preco)
    if preco is None:
        return None
    original = centavos(original)
    return Leitura(loja, preco, original if original and original > preco else None, quando, fonte, url, oid)
