"""Contrato de entrada de vagas do clube. Só um 200 válido confirma o lote."""

from . import rede

BASE = "http://thainan-clube-teste_backend_1:3001"
CAMINHO = "/api/vagas/entrada"
MAX_LOTE = 50
MAX_BYTES = 256 * 1024


class FalhaEnvio(Exception):
    pass


class LoteRejeitado(FalhaEnvio):
    def __init__(self, indices):
        self.indices = indices
        super().__init__(f"clube: HTTP 400, lote rejeitado ({len(indices)} itens sinalizados)")


class LoteSemIndice(FalhaEnvio):
    pass


class Indeterminado(Exception):
    pass


def _corpo(lote, vagas):
    return rede.json_bytes({"lote": lote, "vagas": vagas})


def lotes(rodada, vagas):
    n = 1
    grupo = []
    for vaga in vagas:
        lote = f"{rodada}:{n}"
        if grupo and (len(grupo) == MAX_LOTE or len(_corpo(lote, grupo + [vaga])) > MAX_BYTES):
            yield lote, grupo
            n += 1
            grupo = []
        grupo.append(vaga)
    if grupo:
        yield f"{rodada}:{n}", grupo


def validar(dados, lote, vagas):
    if not isinstance(dados, dict) or dados.get("ok") is not True or dados.get("lote") != lote:
        raise Indeterminado("resposta do clube sem confirmação deste lote")
    itens = dados.get("itens")
    if not isinstance(itens, list) or len(itens) != len(vagas):
        raise Indeterminado("quantidade de itens não confere")
    novas = 0
    for item, vaga in zip(itens, vagas, strict=True):
        if (not isinstance(item, dict) or item.get("rede") != vaga["rede"] or item.get("post_id") != vaga["post_id"]
                or item.get("estado") not in ("nova", "duplicada")):
            raise Indeterminado("item do clube fora do contrato ou da ordem")
        novas += item["estado"] == "nova"
    duplicadas = len(vagas) - novas
    if (type(dados.get("novas")) is not int or dados["novas"] != novas
            or type(dados.get("duplicadas")) is not int or dados["duplicadas"] != duplicadas):
        raise Indeterminado("contagens do clube não conferem")
    return novas, duplicadas


def _indices_rejeitados(resposta, n):
    try:
        dados = rede.ler_json(rede.ler_bytes(resposta, 32 * 1024))
    except rede.ERROS_HTTP:
        return []
    itens = dados.get("itens") if isinstance(dados, dict) and dados.get("erro") == "lote inválido" else None
    if not isinstance(itens, list) or not 1 <= len(itens) <= 20:
        return []
    indices = set()
    for item in itens:
        indice = item.get("indice") if isinstance(item, dict) else None
        if type(indice) is not int or not 0 <= indice < n:
            return []
        indices.add(indice)
    return sorted(indices)


def enviar(base, token, lote, vagas):
    try:
        url = rede.destino(base, CAMINHO)
        if rede.url_http(base).path not in ("", "/"):
            raise ValueError
        corpo = _corpo(lote, vagas)
        if len(corpo) > MAX_BYTES or len(vagas) > MAX_LOTE or len(token) < 32:
            raise ValueError
        headers = {"x-vagas-token": token, "Content-Type": "application/json"}
        with rede.abrir(url, corpo=corpo, headers=headers, timeout=30) as resposta:
            codigo = resposta.getcode()
            if codigo == 400:
                if indices := _indices_rejeitados(resposta, len(vagas)):
                    raise LoteRejeitado(indices)
                raise LoteSemIndice("clube: HTTP 400, lote recusado sem índice")
            if codigo != 200:
                raise FalhaEnvio(f"clube: HTTP {codigo}")
            try:
                dados = rede.ler_json(rede.ler_bytes(resposta, MAX_BYTES))
            except rede.ERROS_HTTP:
                raise Indeterminado("não foi possível ler o 200 do clube") from None
            return validar(dados, lote, vagas)
    except rede.ERROS_HTTP:
        raise FalhaEnvio("falha de rede ou configuração no envio ao clube") from None
