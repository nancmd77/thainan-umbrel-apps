"""Segredos em arquivo, estado atômico e aviso externo sem dados das vagas."""

import os
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from secrets import token_hex
from urllib.parse import quote, quote_plus

from . import datas, rede

ARQUIVO = "estado.json"
SEGREDOS = ("freellm-key", "cliproxy-key", "vagas-token", "aviso-url")


@contextmanager
def trava(data, nome=".rodada.sqlite3"):
    # A trava é separada do banco que confirma cotas e lotes.
    with closing(sqlite3.connect(data / nome, timeout=0)) as conexao:
        conexao.execute("BEGIN EXCLUSIVE")
        yield


def ler_segredos(data):
    valores = {}
    for nome in SEGREDOS:
        try:
            with (data / "segredos" / nome).open(encoding="utf-8") as arquivo:
                bruto = arquivo.read(8193)
            valor = bruto.strip() if len(bruto) <= 8192 else ""
            if nome == "aviso-url" and valor:
                p = rede.url_http(valor, esquemas=("https",))
                if rede.host_social(p.hostname) or "#" in valor:
                    valor = ""
            elif nome != "aviso-url" and (not valor.isascii() or not valor.isprintable() or " " in valor):
                valor = ""
            if nome == "vagas-token" and len(valor) < 32:
                valor = ""
        except (OSError, ValueError):
            valor = ""
        valores[nome] = valor
    return valores


def ler(data):
    try:
        with (data / ARQUIVO).open("rb") as arquivo:
            bruto = arquivo.read(8193)
        d = rede.ler_json(bruto) if len(bruto) <= 8192 else None
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def escrever(caminho, bruto, modo=0o600):
    tmp = caminho.with_name(f".{caminho.name}-{token_hex(8)}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, modo)
    try:
        with os.fdopen(fd, "wb") as arquivo:
            arquivo.write(bruto)
            arquivo.flush()
            os.fsync(arquivo.fileno())
        # O umask é privado; só a página de status precisa ser legível pelo outro serviço.
        tmp.chmod(modo)
        tmp.replace(caminho)
    finally:
        tmp.unlink(missing_ok=True)


def redigir(texto, segredos):
    variantes = {v for s in segredos if s for v in (s, quote(s, safe=""), quote_plus(s))}
    for valor in sorted(variantes, key=len, reverse=True):
        texto = texto.replace(valor, "[oculto]")
    return texto


def _avisar(url, codigo, resumo):
    mensagem = f"coletor de vagas: duas falhas seguidas, código {codigo}; {resumo}"
    try:
        with rede.abrir(url, corpo=mensagem.encode(), timeout=30,
                        headers={"Content-Type": "text/plain; charset=utf-8"}) as resposta:
            return 200 <= resposta.getcode() < 300
    except rede.ERROS_HTTP:
        return False


def registrar(data, rodada, codigo, resumo, aviso_url):
    atual = ler(data)
    if atual.get("rodada") == rodada:
        return  # O trabalhador pode ter gravado antes de o agendador encerrar a rodada.
    falhas = atual.get("falhas_seguidas", 0)
    falhas = falhas if type(falhas) is int and falhas >= 0 else 0
    fim = datas.agora()
    atual.update(rodada=rodada, ultimo_codigo=codigo, resumo=resumo,
                 ultima_rodada=datas.iso(fim), falhas_seguidas=falhas + 1 if codigo else 0)
    ultimo = datas.ler_data(atual.get("ultimo_aviso"))
    avisa = aviso_url and atual["falhas_seguidas"] == 2 and (ultimo is None or (fim - ultimo).total_seconds() >= 86400)
    if avisa:
        atual["ultimo_aviso"] = datas.iso(fim)
    escrever(data / ARQUIVO, rede.json_bytes(atual))
    if avisa and _avisar(aviso_url, codigo, resumo):
        atual["ultimo_aviso_enviado"] = datas.iso(datas.agora())
        escrever(data / ARQUIVO, rede.json_bytes(atual))
