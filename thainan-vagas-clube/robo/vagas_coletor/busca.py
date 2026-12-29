"""FreeLLM: dois motores por consulta quando há saldo, sem baixar resultados."""

import re
import socket
import time
from dataclasses import dataclass, field
from datetime import timedelta, timezone
from email.utils import parsedate_to_datetime
from math import isfinite
from pathlib import Path
from sys import float_info

from . import datas, rede

BASE = "http://thainan-freellmapi_web_1:3001/v1"
CONSULTAS = Path(__file__).resolve().parents[1] / "consultas.json"
COTAS = {"parallel-search": 24, "firecrawl-search": 6, "exa-search": 16, "brave-search": 12, "keenable-search": 12}
FIRECRAWL = "firecrawl-search"
PARALLEL = "parallel-search"
PAUSA_MINIMA_429 = 30
ESPERA_MAXIMA_RETRY = 60
RESERVAS = ("exa-search", "brave-search", "keenable-search")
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


def ler_firecrawl_por_rodada(valor):
    if valor is None:
        return 1
    if not re.fullmatch(r"[0-9]|10", valor):
        raise ValueError("FIRECRAWL_POR_RODADA inválido")
    return int(valor)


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
            CREATE TABLE IF NOT EXISTS limites_429 (
                motor TEXT PRIMARY KEY, recebido_em TEXT NOT NULL, pausa REAL NOT NULL
            );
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

    def prazos_429(self, instante):
        ativos, remover = {}, []
        for motor, texto, pausa in self.banco.execute("SELECT motor, recebido_em, pausa FROM limites_429"):
            recebido_em = datas.ler_data(texto)
            if (motor in self.limites and recebido_em is not None and isinstance(pausa, (int, float))
                    and isfinite(pausa) and pausa >= 0 and _segue_limitado(instante, recebido_em, pausa)):
                ativos[motor] = recebido_em, float(pausa)
            else:
                remover.append((motor,))
        if remover:
            with self.banco:
                self.banco.executemany("DELETE FROM limites_429 WHERE motor IS ?", remover)
        return ativos

    def gravar_prazo(self, motor, recebido_em, pausa):
        # Retry-After inteiro pode exceder a faixa do SQLite REAL sem mudar a liberação na virada do dia.
        if isinstance(pausa, int):
            pausa = float(min(pausa, float_info.max))
        with self.banco:
            self.banco.execute("""
                INSERT INTO limites_429 (motor, recebido_em, pausa) VALUES (?, ?, ?)
                ON CONFLICT (motor) DO UPDATE SET recebido_em = excluded.recebido_em, pausa = excluded.pausa
            """, (motor, datas.iso(recebido_em), pausa))

    def liberar_prazo(self, motor):
        with self.banco:
            self.banco.execute("DELETE FROM limites_429 WHERE motor = ?", (motor,))


def nao_enviada(exc):
    # Só o que comprovadamente não saiu do Nonve: conexão recusada ou nome não resolvido.
    # Timeout e erro depois do 200 podem ter sido cobrados no motor e continuam contando.
    motivo = getattr(exc, "reason", exc)
    return isinstance(motivo, (ConnectionRefusedError, socket.gaierror))


def _dia(instante):
    return instante.astimezone(datas.SAO_PAULO).date().isoformat()


def _segue_limitado(agora, recebido_em, pausa):
    return _dia(agora) == _dia(recebido_em) and (agora - recebido_em).total_seconds() < pausa


def consulta_motor(consulta, motor, instante):
    consulta = AFTER.sub("", consulta).strip()
    if motor in (FIRECRAWL, PARALLEL):
        ontem = instante.astimezone(datas.SAO_PAULO).date() - timedelta(days=1)
        return f"{consulta} after:{ontem.isoformat()}"
    return consulta


def retry_after(valor, instante):
    if not valor:
        return 1
    try:
        if valor.isascii() and valor.isdecimal():
            return int(valor.lstrip("0") or "0")
        alvo = parsedate_to_datetime(valor)
        if alvo.tzinfo is None:
            alvo = alvo.replace(tzinfo=timezone.utc)
        return max(0, (alvo - instante).total_seconds())
    except (ValueError, TypeError, OverflowError):
        return 1


def _429_local(resposta):
    try:
        corpo = rede.ler_json(rede.ler_bytes(resposta, 64 * 1024))
    except rede.ERROS_HTTP:
        return False
    erro = corpo.get("error") if isinstance(corpo, dict) else None
    return isinstance(erro, dict) and erro.get("code") == "search_keys_cooling_down"


@dataclass
class Coleta:
    resultados: list = field(default_factory=list)
    respostas: int = 0
    erros: int = 0
    sem_cota: int = 0


def coletar(consultas, cotas, base, chave, *, firecrawl_por_rodada=1):
    url = rede.destino(base, "/search")
    headers = {"Authorization": "Bearer " + chave, "Content-Type": "application/json"}
    indice = cotas.iniciar(datas.agora()) % len(consultas)
    # O prazo fica no banco para valer entre rodadas.
    limitados = cotas.prazos_429(datas.agora())
    fila = consultas[indice:] + consultas[:indice]
    coleta = Coleta()
    saldo_firecrawl = firecrawl_por_rodada

    def tem_saldo_na_rodada(motor):
        return motor != FIRECRAWL or saldo_firecrawl > 0

    def buscar(consulta, motor):
        nonlocal saldo_firecrawl
        if motor in limitados:
            recebido_em, pausa = limitados[motor]
            if _segue_limitado(datas.agora(), recebido_em, pausa):
                return False
            del limitados[motor]
            cotas.liberar_prazo(motor)
        if not tem_saldo_na_rodada(motor):
            return False

        def devolver(instante):
            nonlocal saldo_firecrawl
            cotas.devolver(motor, instante)
            if motor == FIRECRAWL:
                saldo_firecrawl += 1

        for tentativa in range(2):
            instante = datas.agora()
            if not cotas.reservar(motor, instante):
                coleta.sem_cota += 1
                return False
            if motor == FIRECRAWL:
                saldo_firecrawl -= 1
            dados = {"query": consulta_motor(consulta, motor, instante), "max_results": 10, "engine": motor}
            recebeu_resposta = False
            try:
                with rede.abrir(url, corpo=rede.json_bytes(dados), headers=headers, timeout=30) as resposta:
                    recebeu_resposta = True
                    codigo = resposta.getcode()
                    if codigo == 200:
                        d = rede.ler_json(rede.ler_bytes(resposta, 1024 * 1024))
                        if not isinstance(d, dict) or not isinstance(d.get("results"), list):
                            raise ValueError("resultados inválidos")
                        coleta.resultados.extend(d["results"][:10])
                        coleta.respostas += 1
                        return True
                    if codigo == 429:
                        recebido_em = datas.agora()
                        espera = retry_after(resposta.headers.get("Retry-After"), recebido_em)
                        local = _429_local(resposta)
            except rede.ERROS_HTTP as exc:
                if not recebeu_resposta and nao_enviada(exc):
                    devolver(instante)
                break
            if codigo == 429:
                # Decide a repetição antes de devolver: com a cota esgotada nesta reserva, não espera nem repete.
                repete = (tentativa == 0 and espera <= ESPERA_MAXIMA_RETRY
                          and tem_saldo_na_rodada(motor) and cotas.saldo(motor, datas.agora()))
                # Só o 429 local comprovado não tentou nenhum provedor; o agregado pode ter sido cobrado.
                if local:
                    devolver(instante)
                if repete:
                    time.sleep(espera)
                    continue
                pausa = max(espera, PAUSA_MINIMA_429)
                limitados[motor] = recebido_em, pausa
                cotas.gravar_prazo(motor, recebido_em, pausa)
            break
        coleta.erros += 1
        return False

    # Só a fila do Firecrawl prioriza Threads; nos demais motores vale o rodízio original.
    indices_firecrawl = sorted(range(len(fila)), key=lambda i: not THREADS.search(fila[i]))
    frescas = {i for i in indices_firecrawl if buscar(fila[i], FIRECRAWL)}
    for i, consulta in enumerate(fila):
        sucessos = int(i in frescas)
        for motor in (PARALLEL, *RESERVAS):
            sucessos += buscar(consulta, motor)
            if sucessos == 2:
                break
    return coleta
