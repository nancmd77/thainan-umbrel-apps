import fcntl
import json
import os
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile


@contextmanager
def trava(data):
    data.mkdir(parents=True, exist_ok=True)
    with (data / ".rodada.lock").open("a") as arquivo:
        fcntl.flock(arquivo, fcntl.LOCK_EX)
        yield


def ler_json(caminho):
    try:
        with caminho.open(encoding="utf-8") as arquivo:
            return json.load(arquivo)
    except FileNotFoundError:
        return {}


def gravar_json(caminho, dados):
    caminho.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=caminho.parent, delete=False) as arquivo:
        tmp = Path(arquivo.name)
        try:
            json.dump(dados, arquivo, ensure_ascii=False)
            arquivo.flush()
            os.fsync(arquivo.fileno())
            tmp.replace(caminho)
        finally:
            tmp.unlink(missing_ok=True)


def carregar(data):
    estado = {
        "ultima_rodada": None, "ultimo_codigo": None, "falhas_seguidas": 0,
        "pausa_ate": None, "ultimo_aviso": None, "itens_lidos": [], "confirmacoes_pendentes": {},
    }
    anterior = ler_json(data / "estado.json")
    if not isinstance(anterior, dict):
        raise ValueError("estado inválido")
    anterior.setdefault("referencias", anterior.pop("ultimos_precos", {}))
    estado.update(anterior)
    if (type(estado["falhas_seguidas"]) is not int or estado["falhas_seguidas"] < 0
            or not isinstance(estado["referencias"], dict) or not isinstance(estado["itens_lidos"], list)):
        raise ValueError("estado inválido")
    return estado


def ler_confirmacoes(caminho):
    dados = ler_json(caminho)
    if not isinstance(dados, dict):
        raise ValueError("confirmações inválidas")
    for item, lojas in dados.items():
        if isinstance(lojas, list):
            validas = all(isinstance(loja, str) and loja for loja in lojas)
        elif isinstance(lojas, dict):
            validas = all(loja and type(valor) is int and valor > 0 for loja, valor in lojas.items())
        else:
            validas = False
        if not item or not validas:
            raise ValueError("confirmações inválidas")
    return dados


def consumir_confirmacoes(caminho, usadas):
    # Relê e compara o valor para preservar confirmações acrescentadas ou alteradas.
    dados = ler_confirmacoes(caminho)
    restantes = dados.copy()
    for item, lojas in usadas.items():
        atuais = dados.get(item)
        if not isinstance(atuais, dict) or not atuais:
            continue
        sobram = {loja: valor for loja, valor in atuais.items() if lojas.get(loja) != valor}
        if sobram:
            restantes[item] = sobram
        else:
            del restantes[item]
    if restantes != dados:
        gravar_json(caminho, restantes)
    return restantes


def ler_segredo(caminho):
    try:
        with caminho.open(encoding="utf-8") as arquivo:
            valor = arquivo.read(8193).strip()
    except (OSError, UnicodeError):
        return ""
    return valor if 0 < len(valor) <= 8192 and not any(c in valor for c in "\n\r\0") else ""


def caminho_token(data):
    return Path(os.environ.get("TOKEN_FILE", data / "segredos/setup-precos-token"))
