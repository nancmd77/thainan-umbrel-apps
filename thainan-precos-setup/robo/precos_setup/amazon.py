import re
from html.parser import HTMLParser
from urllib.parse import urljoin

from . import centavos, leitura, links, rede, validade

BLOCOS = ("apex_desktop", "corePrice_feature_div")
ORIGINAL = re.compile(r'"(?:listPrice|originalPrice)"\s*:\s*\{[^{}]*?"priceAmount"\s*:\s*([\d.]+)')


class Pagina(HTMLParser):
    def __init__(self, asin):
        super().__init__()
        self.asin = asin
        self.tem_asin = False
        self.bloco = None
        self.divs = 0
        self.spans = []
        self.precos = {bloco: ([], []) for bloco in BLOCOS}

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if attrs.get("data-csa-c-asin") == self.asin:
            self.tem_asin = True
        if tag == "div":
            if self.bloco:
                self.divs += 1
            elif attrs.get("id") in BLOCOS:
                self.bloco = attrs["id"]
                self.divs = 1
        if self.bloco and tag == "span":
            classes = set((attrs.get("class") or "").split())
            original = (bool(classes & {"a-text-price", "basisPrice", "a-list-price"})
                        or bool(self.spans and self.spans[-1][0]))
            self.spans.append((original, [] if "a-offscreen" in classes else None))

    def handle_data(self, texto):
        if self.spans and self.spans[-1][1] is not None:
            self.spans[-1][1].append(texto)
        elif self.bloco:
            # O bloco principal também pode trazer o preço original num objeto de preço.
            m = ORIGINAL.search(texto)
            if m:
                self.precos[self.bloco][1].append(m[1])

    def handle_endtag(self, tag):
        if not self.bloco:
            return
        if tag == "span" and self.spans:
            original, texto = self.spans.pop()
            if texto is not None:
                valor = "".join(texto).strip()
                if valor.startswith("R$") and centavos(valor):
                    self.precos[self.bloco][int(original)].append(valor)
        if tag == "div":
            self.divs -= 1
            if not self.divs:
                self.bloco = None
                self.spans.clear()


def pagina_asin(asin, url, cliente):
    for _ in range(4):
        codigo, local, texto = cliente.pedir(url, "amazon")
        if codigo == 200:
            return texto
        if codigo in {404, 410}:
            return None
        if codigo not in rede.REDIRECIONAMENTOS or not local:
            break
        try:
            url = urljoin(url, local)
        except ValueError:
            break
        p = links.partes(url)
        if not (p and p.scheme == "https" and p.hostname in {"www.amazon.com.br", "amazon.com.br"}
                and re.search(rf"/(?:dp|gp/product)/{asin}(?:/|$)", p.path)):
            break
    raise rede.Bloqueio("amazon: redirecionamento sem página do produto")


def ler(asin, cliente):
    if not isinstance(asin, str) or not re.fullmatch(r"[A-Z0-9]{10}", asin):
        raise ValueError("ASIN inválido no cadastro")
    url = f"https://www.amazon.com.br/dp/{asin}"
    texto = pagina_asin(asin, url, cliente)
    if texto is None:
        return None
    pagina = Pagina(asin)
    pagina.feed(texto)
    rede.checar_pagina(texto, "amazon", pagina.tem_asin)
    for ofertas, originais in pagina.precos.values():
        if ofertas:
            preco = ofertas[0]
            original = next((v for v in originais if (centavos(v) or 0) > centavos(preco)), None)
            return leitura("amazon", preco, original, validade.agora(), "amazon", url)
    return None
