"""FreeLLM: dois motores por consulta quando há saldo, sem baixar resultados."""

import re
import socket
import time
from dataclasses import dataclass, field
from datetime import timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

from . import datas, rede

BASE = "http://thainan-freellmapi_web_1:3001/v1"
CONSULTAS = Path(__file__).resolve().parents[1] / "consultas.json"
COTAS = {"parallel-search": 24, "firecrawl-search": 6, "exa-search": 16, "brave-search": 12, "keenable-search": 12}
FRESCOS = ("parallel-search", "firecrawl-search")
COBERTURA = ("exa-search", "brave-search")
AFTER = re.compile(r"(?<!\S)after:\S+", re.IGNORECASE)
THREADS = re.compile(r"(?<!\S)site:(?:www\.)?threads\.(?:com|net)(?!\S)", re.IGNORECASE)


def ler_consultas(caminho):
    with caminho.open("rb") as arquivo:
        return validar_consultas(arquivo.read(32769))


def validar_consultas(bruto):
    if len(bruto) > 32768:
        raise ValueError("consultas.json grande demais")
    consultas = rede.ler_json(bruto)
    if (not isinstance(consultas, list) or not 1 <= len(consultas) <= 32
            or any(not isinstance(q, str) or not 1 <= len(q.strip()) <= 500 or not q.isprintable()
                   or not AFTER.sub("", q).strip() for q in consultas)):
        raise ValueError("consultas.json inválido")
    return [q.strip() for q in consultas]


def ler_cotas(valor):
    ajustes = rede.ler_json(valor) if valor is not None else {}
    if (not isinstance(ajustes, dict) or ajustes.keys() - COTAS.keys()
            or any(type(n) is not int or not 0 <= n <= 10000 for n in ajustes.values())):
        raise ValueError("COTAS inválidas")
    return {**COTAS, **ajustes}


class Cotas:
    def __init__(self, banco, limites):
        self.banco, self.limites = banco, limites
        banco.executescript("""
            CREATE TABLE IF NOT EXISTS cotas (
                dia TEXT NOT NULL, motor TEXT NOT NULL, usadas INTEGER NOT NULL,
                PRIMARY KEY (dia, motor)
            );
            CREATE TABLE IF NOT EXISTS rodizio (id INTEGER PRIMARY KEY, rodadas INTEGER NOT NULL);
            INSERT OR IGNORE INTO rodizio VALUES (1, 0);
        """)

    def iniciar(self, instante):
        with self.banco:
            self.banco.execute("DELETE FROM cotas WHERE dia < ?", (_dia(instante),))
            numero, = self.banco.execute("UPDATE rodizio SET rodadas = rodadas + 1 RETURNING rodadas").fetchone()
        return numero - 1

    def saldo(self, motor, instante):
        linha = self.banco.execute("SELECT usadas FROM cotas WHERE dia = ? AND motor = ?",
                                  (_dia(instante), motor)).fetchone()
        return self.limites[motor] > (linha[0] if linha else 0)

    def reservar(self, motor, instante):
        limite = self.limites[motor]
        if not limite:
            return False
        with self.banco:
            cursor = self.banco.execute("""
                INSERT INTO cotas VALUES (?, ?, 1)
                ON CONFLICT (dia, motor) DO UPDATE SET usadas = usadas + 1 WHERE usadas < ?
            """, (_dia(instante), motor, limite))
        return cursor.rowcount == 1

    def devolver(self, motor, instante):
        # Usar o mesmo instante da reserva: perto da meia-noite o dia não muda no meio.
        with self.banco:
            self.banco.execute("UPDATE cotas SET usadas = usadas - 1 WHERE dia = ? AND motor = ? AND usadas > 0",
                               (_dia(instante), motor))


def nao_enviada(exc):
    # Só o que comprovadamente não saiu do Nonve: conexão recusada ou nome não resolvido.
    # Timeout e erro depois do 200 podem ter sido cobrados no motor e continuam contando.
    motivo = getattr(exc, "reason", exc)
    return isinstance(motivo, (ConnectionRefusedError, socket.gaierror))


def _dia(instante):
    return instante.astimezone(datas.SAO_PAULO).date().isoformat()


def consulta_motor(consulta, motor, instante):
    consulta = AFTER.sub("", consulta).strip()
    if motor in FRESCOS:
        ontem = instante.astimezone(datas.SAO_PAULO).date() - timedelta(days=1)
        return f"{consulta} after:{ontem.isoformat()}"
    return consulta


def motores(consulta, rodizio):
    f, c = FRESCOS[rodizio % 2], COBERTURA[rodizio % 2]
    restantes = (FRESCOS[1 - rodizio % 2], COBERTURA[1 - rodizio % 2], "keenable-search")
    if THREADS.search(consulta):
        return c, f, restantes[1], restantes[0], restantes[2]
    return f, c, *restantes


def retry_after(valor, instante):
    if not valor:
        return 1
    try:
        if valor.isascii() and valor.isdecimal():
            return min(60, int(valor.lstrip("0")[:3] or "0"))
        alvo = parsedate_to_datetime(valor)
        if alvo.tzinfo is None:
            alvo = alvo.replace(tzinfo=timezone.utc)
        return max(0, min(60, (alvo - instante).total_seconds()))
    except (ValueError, TypeError, OverflowError):
        return 1


@dataclass
class Coleta:
    resultados: list = field(default_factory=list)
    respostas: int = 0
    erros: int = 0
    sem_cota: int = 0


def coletar(consultas, cotas, base, chave):
    url = rede.destino(base, "/search")
    headers = {"Authorization": "Bearer " + chave, "Content-Type": "application/json"}
    rodada = cotas.iniciar(datas.agora())
    indice = rodada % len(consultas)
    coleta = Coleta()
    limitados = set()
    for i, consulta in enumerate(consultas[indice:] + consultas[:indice]):
        sucessos = 0
        for motor in motores(consulta, rodada + (indice + i) % len(consultas)):
            if motor in limitados:
                continue
            for tentativa in range(2):
                instante = datas.agora()
                if not cotas.reservar(motor, instante):
                    coleta.sem_cota += 1
                    break
                dados = {"query": consulta_motor(consulta, motor, instante), "max_results": 10, "engine": motor}
                try:
                    with rede.abrir(url, corpo=rede.json_bytes(dados), headers=headers, timeout=30) as resposta:
                        codigo = resposta.getcode()
                        if codigo == 200:
                            d = rede.ler_json(rede.ler_bytes(resposta, 1024 * 1024))
                            if not isinstance(d, dict) or not isinstance(d.get("results"), list):
                                raise ValueError("resultados inválidos")
                            coleta.resultados.extend(d["results"][:10])
                            coleta.respostas += 1
                            sucessos += 1
                            break
                        espera = retry_after(resposta.headers.get("Retry-After"), datas.agora()) if codigo == 429 else None
                except rede.ERROS_HTTP as exc:
                    if nao_enviada(exc):
                        cotas.devolver(motor, instante)
                    coleta.erros += 1
                    break
                if espera is not None:
                    # 429: devolve a reserva. Suposição (não confirmada em doc dos motores): pedido recusado por
                    # limite não é cobrado pelo motor, padrão comum dos provedores. Se um motor cobrar 429,
                    # o teto local passa a subestimar o uso dele; tirar esta linha resolve.
                    # Decide a repetição antes de devolver: com a cota esgotada nesta reserva, 429 não espera
                    # nem repete (mesmo comportamento de antes da devolução).
                    repete = tentativa == 0 and cotas.saldo(motor, datas.agora())
                    cotas.devolver(motor, instante)
                    if repete:
                        time.sleep(espera)
                        continue
                    limitados.add(motor)
                coleta.erros += 1
                break
            if sucessos == 2:
                break
    return coleta
