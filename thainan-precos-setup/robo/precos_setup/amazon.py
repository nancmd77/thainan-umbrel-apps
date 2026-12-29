import re
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import urljoin

from . import BRL, Leitura, centavos, links, rede, validade

BLOCOS = ("apex_desktop", "corePrice_feature_div")
VAZIOS = frozenset("area base br col embed hr img input link meta param source track wbr".split())
TAGS_EXCLUIDAS = {"script", "style", "template", "noscript"}
# Marcas de widgets de carrossel, anúncios, comparações e cálculo de parcelas no id ou na classe.
MARCAS_EXCLUIDAS = (
    "carousel", "sponsored", "sp_detail", "adholder", "sp-cc", "ad-feedback",
    "comparison", "hlcx", "similarities", "installmentcalculator",
)
VALOR = re.compile(rf"R\$\s*({BRL.pattern})")
ROTULO_PRECO = re.compile(rf"{VALOR.pattern}(?:\s+com\s+[0-9]+\s+por cento de desconto)?", re.I)


class Elemento:
    def __init__(self, marcas):
        self.marcas = marcas
        self.filhos = []

    def descendentes(self):
        pilha = [iter(self.filhos)]
        while pilha:
            filho = next(pilha[-1], None)
            if filho is None:
                pilha.pop()
            else:
                yield filho
                if isinstance(filho, Elemento):
                    pilha.append(iter(filho.filhos))

    def achar(self, *marcas):
        return (no for no in self.descendentes() if isinstance(no, Elemento) and no.marcas.intersection(marcas))

    def texto(self):
        return "".join(no for no in self.descendentes() if isinstance(no, str)).strip()


def textos_de(elemento, *marcas):
    # A Amazon pode repetir o mesmo preço em mais de um nó; repetição igual não é ambiguidade.
    # Nó vazio conta: vazio ao lado de um valor é conflito, não confirmação.
    return {" ".join(no.texto().split()) for no in elemento.achar(*marcas)}


def texto_de(elemento, *marcas):
    textos = textos_de(elemento, *marcas)
    return textos.pop() if len(textos) == 1 else ""


def preco_a_pagar(bloco):
    candidatos = bloco.achar("priceToPay", "apex-pricetopay-value")
    candidato = next(candidatos, None)
    if next(candidatos, None) is not None:
        return None  # Mais de um preço principal no bloco.
    if candidato:
        if any(len(textos_de(candidato, marca)) > 1 for marca in ("a-offscreen", "a-price-whole", "a-price-fraction")):
            return None  # Valores diferentes no mesmo preço: falha sem preço, nunca com o errado.
        m = VALOR.fullmatch(texto_de(candidato, "a-offscreen"))
        offscreen = centavos(m[1]) if m else None
        inteiro = texto_de(candidato, "a-price-whole").removesuffix(",").strip()
        fracao = texto_de(candidato, "a-price-fraction")
        visual = None
        if re.fullmatch(r"[0-9]{2}", fracao) and BRL.fullmatch(f"{inteiro},{fracao}"):
            visual = centavos(f"{inteiro},{fracao}")
        if offscreen and visual and offscreen != visual:
            return None  # O rótulo não desempata preços válidos que discordam.
        if offscreen or visual:
            return offscreen or visual
    if len(textos_de(bloco, "apex-pricetopay-accessibility-label")) > 1:
        return None
    if m := ROTULO_PRECO.fullmatch(texto_de(bloco, "apex-pricetopay-accessibility-label")):
        return centavos(m[1])
    return None


@dataclass
class Bloco:
    raiz: Elemento
    identificado: bool
    ambiguo: bool = False


@dataclass
class Contexto:
    tag: str
    asin: str | None = None  # Marca data-csa-c-asin não vazia mais próxima.
    excluido: bool = False
    asin_alheio: bool = False
    no: Elemento | None = None
    blocos: tuple[Bloco, ...] = ()


class Pagina(HTMLParser):
    def __init__(self, asin):
        super().__init__()
        self.asin = asin
        self.tem_asin = False
        self.outro_produto = False
        self.pilha = [Contexto("")]
        self.blocos = {bloco: [] for bloco in BLOCOS}

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        pai = self.pilha[-1]
        id_ = attrs.get("id") or ""
        classes = attrs.get("class") or ""
        rotulos = f"{id_} {classes}".lower()
        excluido = (pai.excluido or tag in TAGS_EXCLUIDAS or "data-a-carousel-options" in attrs
                    or any(marca in rotulos for marca in MARCAS_EXCLUIDAS))
        csa = attrs.get("data-csa-c-asin")
        compativeis = (None, "", self.asin)
        # Nem uma marca interna correta anula um ancestral de outro ASIN. data-asin só veta, não prova.
        asin_alheio = pai.asin_alheio or csa not in compativeis or attrs.get("data-asin") not in compativeis
        marca_pedida = not excluido and not asin_alheio and csa == self.asin
        if marca_pedida:
            self.tem_asin = True
        if (tag == "input" and (attrs.get("type") or "").lower() == "hidden"
                and "ASIN" in (id_, attrs.get("name")) and attrs.get("value") != self.asin):
            self.outro_produto = True

        # Uma marca csa conflitante fora das áreas excluídas invalida todo bloco que a contém.
        if not excluido and csa:
            for bloco in pai.blocos:
                if csa != self.asin:
                    bloco.ambiguo = True
                elif marca_pedida:
                    bloco.identificado = True

        if tag in VAZIOS:
            if tag == "br" and not (excluido or asin_alheio):
                self.handle_data(" ")
            return

        # Guarda o contexto de toda a página, mas monta a árvore de texto só para os candidatos.
        no = None
        blocos = pai.blocos
        eh_bloco = tag == "div" and id_ in BLOCOS
        if not (excluido or asin_alheio) and (eh_bloco or pai.no is not None):
            no = Elemento(set(classes.split()) | {id_})
            if eh_bloco:
                bloco = Bloco(no, pai.asin == self.asin)
                self.blocos[id_].append(bloco)
                blocos = (*blocos, bloco)
            else:
                pai.no.filhos.append(no)
        self.pilha.append(Contexto(tag, csa or pai.asin, excluido, asin_alheio, no, blocos))

    def handle_data(self, texto):
        if (no := self.pilha[-1].no) is not None:
            no.filhos.append(texto)

    def handle_endtag(self, tag):
        if tag not in VAZIOS:
            for i in range(len(self.pilha) - 1, 0, -1):
                aberta = self.pilha[i].tag
                if aberta == tag:
                    del self.pilha[i:]
                    break
                if aberta in TAGS_EXCLUIDAS:
                    break  # Um fechamento solto dentro de um template não encerra o HTML de fora.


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
    if pagina.outro_produto:
        return None
    rede.checar_pagina(texto, "amazon", pagina.tem_asin)
    for candidatos in pagina.blocos.values():
        blocos = [b.raiz for b in candidatos if b.identificado and not b.ambiguo]
        if len(blocos) == 1 and (preco := preco_a_pagar(blocos[0])):
            # O "De:" da Amazon (média de 90 dias ou preço sugerido) não vale como preço praticado.
            # O servidor calcula o "de" com o histórico próprio do clube.
            return Leitura("amazon", preco, None, validade.agora(), "amazon", url)
    return None
