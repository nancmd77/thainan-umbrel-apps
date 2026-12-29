"""Agenda do app Umbrel e cache atômico do código, sempre por SHA fixado."""

import argparse
import logging
import os
import re
import sqlite3
import subprocess
import sys
import time
from datetime import timedelta
from io import BytesIO
from logging.handlers import RotatingFileHandler
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile
from zlib import error as ZlibError

from vagas_coletor import busca, datas, estado, pagina, rede

LOJA = "https://raw.githubusercontent.com/nancmd77/thainan-umbrel-apps/"
APP = "thainan-vagas-clube"
SHA = re.compile(r"[0-9a-f]{40}", re.IGNORECASE)
ARQUIVOS = ("consultas.json", *(f"vagas_coletor/{n}.py" for n in (
    "__init__", "rede", "busca", "limpeza", "datas", "filtro", "ia", "dedupe", "envio", "estado", "rodar", "pagina",
)))
HORAS = (1, 4, 7, 10, 13, 16, 19, 22)
MINUTO = 35
LIMITE = 40 * 60
RESERVA = 60
MAX_ARQUIVO = 256 * 1024
FALHAS = {
    "pacote": "código fixado indisponível ou inválido",
    "prazo": "a rodada excedeu o prazo de 40 minutos",
    "rodada": "não foi possível concluir a rodada",
}
LOG = logging.getLogger("coletor")


def validar(arquivos):
    busca.validar_consultas(arquivos["consultas.json"])
    for nome, conteudo in arquivos.items():
        if nome.endswith(".py"):
            compile(conteudo, nome, "exec")  # Não executa os arquivos na validação.


def ler_cache(pacote):
    with ZipFile(pacote) as zipado:
        nomes = zipado.namelist()
        if len(nomes) != len(ARQUIVOS) or set(nomes) != set(ARQUIVOS):
            raise ValueError("arquivos incompletos no cache")
        arquivos = {}
        for nome in ARQUIVOS:
            if zipado.getinfo(nome).file_size > MAX_ARQUIVO:
                raise ValueError("arquivo de cache grande demais")
            arquivos[nome] = zipado.read(nome)
    validar(arquivos)
    return arquivos


def baixar(sha):
    base = f"{LOJA}{sha}/{APP}/robo/"
    arquivos = {}
    for nome in ARQUIVOS:
        with rede.abrir(base + nome, timeout=30) as resposta:
            if resposta.getcode() != 200:
                raise ValueError("arquivo da loja indisponível")
            arquivos[nome] = rede.ler_bytes(resposta, MAX_ARQUIVO)
    validar(arquivos)
    return arquivos


def preparar(data, pasta, ref):
    if not SHA.fullmatch(ref):
        raise ValueError("configure o sha fixo")
    sha = ref.lower()
    cache = data / "cache"
    cache.mkdir(exist_ok=True)
    pacote = cache / f"{sha}.zip"
    try:
        arquivos = ler_cache(pacote)
    except (OSError, BadZipFile, EOFError, ValueError, SyntaxError, RuntimeError, ZlibError):
        arquivos = baixar(sha)
        # Monta o ZIP em memória e troca o arquivo do cache de forma atômica e durável.
        buffer = BytesIO()
        with ZipFile(buffer, "w", ZIP_DEFLATED) as zipado:
            for nome, conteudo in arquivos.items():
                zipado.writestr(nome, conteudo)
        estado.escrever(pacote, buffer.getvalue())  # temporário + fsync + replace
    for nome, conteudo in arquivos.items():
        arquivo = pasta / nome
        arquivo.parent.mkdir(exist_ok=True)
        arquivo.write_bytes(conteudo)
    estado.escrever(cache / "VERSAO", f"{sha}\n".encode("ascii"))


def proxima(instante, horas, minuto):
    for hora in horas:
        alvo = instante.replace(hour=hora, minute=minuto, second=0, microsecond=0)
        if alvo > instante:
            return alvo
    return (instante + timedelta(days=1)).replace(hour=horas[0], minute=minuto, second=0, microsecond=0)


def painel(data, alvo, *, rodando=False):
    segredos = estado.ler_segredos(data)
    est = estado.ler(data)
    est["resumo"] = estado.redigir(str(est.get("resumo") or ""), segredos.values())
    try:
        with (data / "cache" / "VERSAO").open(encoding="ascii") as arquivo:
            sha = arquivo.read(42).strip()
    except (OSError, ValueError):
        sha = ""
    html = pagina.renderizar(est, [n for n, valor in segredos.items() if not valor],
                             proxima=alvo, rodando=rodando, sha=sha)
    estado.escrever(data / "www" / "index.html", html.encode(), modo=0o644)


def processo(args, data, prazo, *, cwd=None, capturar=False):
    restante = prazo - time.monotonic()
    if restante <= 0:
        raise subprocess.TimeoutExpired("rodada", 0)
    comando = [sys.executable, "-E", "-s", "-B", "-u", "-X", "utf8", *args]
    return subprocess.run(comando, cwd=cwd, env=dict(os.environ, DATA_DIR=str(data)), timeout=restante,
                          stdout=subprocess.PIPE if capturar else subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def executar(data, *, simular=False):
    try:
        with estado.trava(data, ".agendador.sqlite3"):
            codigo = _executar(data, simular)
    except (OSError, sqlite3.Error):
        LOG.warning("outra rodada em andamento ou trava indisponível")
        codigo = 1
    LOG.info("código de saída %d", codigo)
    print(f"código de saída {codigo}", flush=True)
    return codigo


def _executar(data, simular):
    rid = uuid4().hex
    laco = str(Path(__file__).resolve())
    prazo = time.monotonic() + LIMITE
    prazo_trabalho = prazo - RESERVA
    motivo = "pacote"
    try:
        with TemporaryDirectory(dir=data, prefix=".rodada-") as pasta:
            preparado = processo([laco, "--preparar", pasta], data, prazo_trabalho)
            if preparado.returncode == 0:
                motivo = "rodada"
                args = ["-m", "vagas_coletor.rodar", "--agora", "--rodada-id", rid]
                if simular:
                    args.append("--sem-enviar")
                proc = processo(args, data, prazo_trabalho, cwd=pasta, capturar=True)
                linha = estado.redigir(proc.stdout.decode("utf-8", errors="replace"), estado.ler_segredos(data).values())
                if linha.strip():
                    LOG.info("%s", linha.strip()[:640])
                    if simular:
                        print(linha.strip()[:640], flush=True)
                # 0-7 = códigos do rodar.py (7 = LOTE_SEM_INDICE), já gravados por ele em estado.json.
                if proc.returncode in range(8) and (simular or estado.ler(data).get("rodada") == rid):
                    return proc.returncode
    except subprocess.TimeoutExpired:
        motivo = "prazo"
    except OSError:
        pass
    if not simular:
        est = estado.ler(data)
        if est.get("rodada") == rid and type(est.get("ultimo_codigo")) is int:
            # Pode ter excedido o prazo só durante a tentativa de aviso.
            return est["ultimo_codigo"]
        try:
            reporte = processo([laco, "--falha", motivo, "--rodada-id", rid], data, prazo)
            if reporte.returncode:
                LOG.warning("não consegui salvar a falha local")
        except (OSError, subprocess.TimeoutExpired):
            LOG.warning("não consegui concluir o reporte no prazo")
    LOG.warning("%s", FALHAS[motivo])
    return 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agora", action="store_true")
    parser.add_argument("--sem-enviar", action="store_true")
    parser.add_argument("--preparar", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--falha", choices=FALHAS, help=argparse.SUPPRESS)
    parser.add_argument("--rodada-id", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    os.umask(0o077)
    data = Path(os.environ.get("DATA_DIR", "/data")).resolve()
    try:
        if args.preparar:
            pasta = args.preparar.resolve()
            if pasta.parent != data or not pasta.name.startswith(".rodada-") or not pasta.is_dir():
                return 1
            preparar(data, pasta, os.environ.get("REF", ""))
            return 0
        if args.falha:
            if not re.fullmatch(r"[0-9a-f]{32}", args.rodada_id or ""):
                return 1
            with estado.trava(data):
                estado.registrar(data, args.rodada_id, 1, FALHAS[args.falha], estado.ler_segredos(data)["aviso-url"])
            return 0
        if args.sem_enviar and not args.agora:
            return 1
        horas = sorted({int(h) for h in os.environ.get("HORAS", ",".join(map(str, HORAS))).split(",")})
        minuto = int(os.environ.get("MINUTO", str(MINUTO)))
        if any(h not in range(24) for h in horas) or minuto not in range(60):
            return 1
        for nome in ("www", "logs", "segredos", "cache"):
            (data / nome).mkdir(parents=True, exist_ok=True)
        (data / "www").chmod(0o755)
        LOG.setLevel(logging.INFO)
        handler = RotatingFileHandler(data / "logs" / "robo.log", maxBytes=1_000_000,
                                      backupCount=1, encoding="utf-8", delay=True)
        handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
        LOG.addHandler(handler)
        if args.agora:
            return executar(data, simular=args.sem_enviar)
        alvo = proxima(datas.agora(), horas, minuto)
        while True:
            if datas.agora() >= alvo:
                painel(data, alvo, rodando=True)
                executar(data)
                alvo = proxima(datas.agora(), horas, minuto)
            painel(data, alvo)
            time.sleep(max(1, min(30, (alvo - datas.agora()).total_seconds())))
    except (OSError, ValueError, SyntaxError, sqlite3.Error):
        print("não foi possível iniciar ou atualizar o coletor", flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
