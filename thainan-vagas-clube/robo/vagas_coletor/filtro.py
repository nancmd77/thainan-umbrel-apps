"""Exige edição e intenção de contratar, antes de pedir classificação à IA."""

import re
import unicodedata
from dataclasses import dataclass

from .limpeza import sem_contatos

URL = re.compile(r"(?:https?://|www\.)\S+|\b(?:[\w-]+\.)+[a-z]{2,}(?:[/:?#]\S*)?", re.IGNORECASE)
MENCAO = re.compile(r"(?<!\w)@[\w.]+")
EDICAO = re.compile(r"\b(?:editor(?:a)?|edicao de videos?|video editing|videomaker|motion|cortes|reels|shorts|"
                    r"clipper|capcut|premiere|after effects|davinci|thumbnail)\b")
CONTRATACAO = re.compile(r"\b(?:procuro|procura se|contratando|contrato|vagas?|freelas?|preciso de|busco|hiring|looking for)\b")
OFERECIMENTO = re.compile(r"\b(?:for hire|faco edicao|edito seus videos|portfolio aberto|estou disponivel|aceito freelas|"
                          r"tenho interesse|me interessa|sou (?:(?:o|a|um|uma) )?(?:[^\W_]+ )?editora?|"
                          r"sou (?:videomaker|webdesigner|designer)|procurando (?:uma )?vaga|"
                          r"procurando (?:um )?(?:trabalho|emprego)|meu (?:portfolio|portifolio)|mi portafolio|"
                          r"eu desenvolvo|trabalho com edicao|open for work|dm for edits|"
                          r"looking for a (?:(?:video )?editing )?(?:role|job|position)|if you re hiring|hire me)\b")
GOLPE = re.compile(r"\b(?:taxa|pague|pix pra comecar|pix para comecar|teste gratis|curso obrigatorio|deposito)\b")


def normalizar(texto):
    texto = MENCAO.sub(" ", URL.sub(" ", sem_contatos(texto)))
    texto = unicodedata.normalize("NFKD", texto.casefold())
    sem_acento = "".join(c for c in texto if not unicodedata.category(c).startswith("M"))
    return " ".join(re.findall(r"[^\W_]+", sem_acento))


@dataclass(frozen=True)
class Sinais:
    alerta_golpe: bool
    trecho_minimo: str


def avaliar(titulo, trecho):
    texto = normalizar(f"{titulo} {trecho}")
    if not EDICAO.search(texto) or not CONTRATACAO.search(texto) or OFERECIMENTO.search(texto):
        return None
    # O diagnóstico local guarda os termos usados, não a frase com nomes/contatos.
    termos = dict.fromkeys(m[0] for padrao in (EDICAO, CONTRATACAO, GOLPE) for m in padrao.finditer(texto))
    return Sinais(bool(GOLPE.search(texto)), ", ".join(termos))
