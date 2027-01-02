#!/usr/bin/env python3
"""Laço do app thainan-horizon: roda o Horizon (Thysrael/Horizon) uma vez por dia e publica o resultado.

- Horário: HORIZON_HORA (padrão 08:30) no fuso America/Sao_Paulo. Na partida, se já passou do horário e o dia
  ainda não tem hoje.json, roda na hora.
- Rodar fora de hora: criar o arquivo data/rodar-agora (o laço confere a cada minuto e apaga).
- Horizon fixo no commit HORIZON_COMMIT, em /data/horizon, deps por `uv sync --frozen --no-dev`.
- Workspace do Horizon em /data/ws (config, perfil repos-stack, ja_tem.json vêm de /app, baixados da loja no REF).
- Saída pública (só leitura, pelo app_proxy): /data/www/horizon/{hoje.json, hoje.md, index.html, status.json, dias/}.
- Chave do CLIProxy só no ambiente (CLIPROXY_API_KEY, vinda do app thainan-cliproxyapi); nunca gravada em disco nem em log.
"""
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

BRT = ZoneInfo("America/Sao_Paulo")
APP = Path(os.environ.get("HORIZON_APP_DIR", "/app"))
DATA = Path(os.environ.get("HORIZON_DATA", "/data"))
SRC = DATA / "horizon"
WS = DATA / "ws"
WWW = DATA / "www" / "horizon"
LOGS = DATA / "logs"
GATILHO = DATA / "rodar-agora"
COMMIT = os.environ["HORIZON_COMMIT"]
HORA = os.environ.get("HORIZON_HORA", "08:30")
LIMIAR = float(os.environ.get("HORIZON_LIMIAR", "7"))
LIMITE_S = int(os.environ.get("HORIZON_LIMITE_S", "2400"))
MANTER_RUNS_DIAS = 7
DIAS_LOG = 14


def agora():
    return datetime.now(BRT)


def log(msg):
    print(f"[{agora():%Y-%m-%d %H:%M:%S}] {msg}", flush=True)


def status(**kw):
    WWW.mkdir(parents=True, exist_ok=True)
    p = WWW / "status.json"
    try:
        atual = json.loads(p.read_text())
    except Exception:
        atual = {}
    atual.update(kw, atualizado=agora().strftime("%Y-%m-%d %H:%M"), horario_diario=HORA, fuso="America/Sao_Paulo",
                 versao_app=os.environ.get("HORIZON_APP_VERSAO"), horizon_commit=COMMIT)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(atual, ensure_ascii=False, indent=1))
    os.replace(tmp, p)


def sh(args, cwd=None, timeout=None, saida=None):
    env = {k: v for k, v in os.environ.items()}
    r = subprocess.run(args, cwd=cwd, timeout=timeout, env=env, stdout=saida or subprocess.PIPE,
                       stderr=subprocess.STDOUT, text=True)
    return r.returncode, (r.stdout or "") if saida is None else ""


def prepara_horizon():
    """Checkout do Horizon no commit fixo + uv sync. Idempotente; só refaz o que mudou."""
    if not (SRC / ".git").exists():
        if SRC.exists():
            shutil.rmtree(SRC)
        rc, out = sh(["git", "clone", "-q", "https://github.com/Thysrael/Horizon", str(SRC)], timeout=600)
        if rc:
            raise RuntimeError("git clone falhou: " + out[-300:])
    rc, _ = sh(["git", "cat-file", "-e", COMMIT + "^{commit}"], cwd=SRC)
    if rc:
        rc, out = sh(["git", "fetch", "-q", "origin"], cwd=SRC, timeout=600)
        if rc:
            raise RuntimeError("git fetch falhou: " + out[-300:])
    rc, out = sh(["git", "checkout", "-q", "--force", COMMIT], cwd=SRC)
    if rc:
        raise RuntimeError("git checkout falhou: " + out[-300:])
    marca = SRC / ".venv" / ".horizon-commit"
    if not marca.exists() or marca.read_text().strip() != COMMIT:
        rc, out = sh(["uv", "sync", "-q", "--frozen", "--no-dev"], cwd=SRC, timeout=1200)
        if rc:
            raise RuntimeError("uv sync falhou: " + out[-300:])
        marca.write_text(COMMIT)
    log(f"horizon pronto no commit {COMMIT[:12]}")


def prepara_ws():
    """Recopia config/perfil/ja_tem da versão do app (o que veio da loja) pro workspace do Horizon."""
    (WS / "data").mkdir(parents=True, exist_ok=True)
    shutil.copy(APP / "config.json", WS / "data" / "config.json")
    shutil.copy(APP / "ja_tem.json", WS / "ja_tem.json")
    if (WS / "profiles").exists():
        shutil.rmtree(WS / "profiles")
    shutil.copytree(APP / "profiles", WS / "profiles")


def limpa():
    """Apaga runs intermediários do Horizon com mais de MANTER_RUNS_DIAS dias e logs com mais de DIAS_LOG dias."""
    corte = time.time() - MANTER_RUNS_DIAS * 86400
    runs = WS / "data" / "mcp-runs"
    if runs.exists():
        for d in runs.iterdir():
            if d.is_dir() and d.stat().st_mtime < corte:
                shutil.rmtree(d, ignore_errors=True)
    corte_log = time.time() - DIAS_LOG * 86400
    for f in LOGS.glob("horizon-*.log"):
        if f.stat().st_mtime < corte_log:
            f.unlink(missing_ok=True)


def roda():
    ini = agora()
    dia = ini.strftime("%Y-%m-%d")
    LOGS.mkdir(parents=True, exist_ok=True)
    status(estado="rodando", inicio=ini.strftime("%Y-%m-%d %H:%M"))
    log("rodada começou")
    rc, msg = "erro", ""
    try:
        prepara_horizon()
        prepara_ws()
        res = WS / "data" / "resultado.json"
        res.unlink(missing_ok=True)
        env_extra = {"HORIZON_PATH": str(WS), "HORIZON_SRC": str(SRC)}
        os.environ.update(env_extra)
        with open(LOGS / f"horizon-{dia}.log", "a", encoding="utf-8") as lg:
            lg.write(f"\n== rodada {ini.isoformat()}\n")
            lg.flush()
            # sessão própria: no limite, o grupo inteiro (uv + python do Horizon) morre junto
            p = subprocess.Popen(["uv", "run", "--frozen", "--no-dev", "python", str(APP / "rodar.py")], cwd=SRC,
                                 stdout=lg, stderr=subprocess.STDOUT, start_new_session=True)
            try:
                code = p.wait(timeout=LIMITE_S)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                p.wait()
                raise RuntimeError(f"passou do limite de {LIMITE_S} s")
        if code != 0 or not res.exists():
            raise RuntimeError(f"rodar.py saiu com {code} (log data/logs/horizon-{dia}.log)")
        resumo = json.loads(res.read_text()).get("resumo") or {}
        md = next((s.get("published_path") or s.get("summary_path") for s in resumo.get("summaries") or []
                   if (s.get("published_path") or s.get("summary_path"))), "") or ""
        sys.path.insert(0, str(APP))
        import publicar  # noqa: E402
        doc = publicar.publicar(str(res), md, str(WWW), LIMIAR)
        rc = "ok"
        msg = f"{doc['resumo']['uteis']} úteis de {doc['resumo']['itens']}"
    except Exception as e:  # rodada com erro não derruba o laço; o hoje.json do dia anterior fica
        msg = str(e)[:400]
    dur = round((agora() - ini).total_seconds())
    status(estado="parado", ultima={"dia": dia, "inicio": ini.strftime("%Y-%m-%d %H:%M"), "resultado": rc,
                                    "segundos": dur, "detalhe": msg})
    log(f"rodada terminou: {rc} em {dur}s ({msg})")
    try:
        limpa()
    except Exception as e:
        log(f"limpeza falhou: {e}")
    return rc == "ok"


def tem_hoje():
    try:
        return json.loads((WWW / "hoje.json").read_text()).get("dia") == agora().strftime("%Y-%m-%d")
    except Exception:
        return False


def proximo(a):
    h, m = (int(x) for x in HORA.split(":"))
    p = a.replace(hour=h, minute=m, second=0, microsecond=0)
    return p if p > a else p + timedelta(days=1)


def main():
    if not os.environ.get("CLIPROXY_API_KEY"):
        log("sem CLIPROXY_API_KEY (o app thainan-cliproxyapi precisa estar instalado); esperando")
        status(estado="sem-chave")
        while True:
            time.sleep(3600)
    WWW.mkdir(parents=True, exist_ok=True)
    raiz = DATA / "www" / "index.html"
    raiz.write_text('<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" content="0; url=/horizon/">'
                    '<a href="/horizon/">Horizon do dia</a>\n')
    status(estado="iniciando")
    h, m = (int(x) for x in HORA.split(":"))
    a = agora()
    if a >= a.replace(hour=h, minute=m, second=0, microsecond=0) and not tem_hoje():
        log("partida depois do horário e sem resultado de hoje: rodando agora")
        roda()
    status(estado="esperando", proxima=proximo(agora()).strftime("%Y-%m-%d %H:%M"))
    alvo = proximo(agora())
    log(f"próxima rodada {alvo:%Y-%m-%d %H:%M} (Brasília)")
    while True:
        time.sleep(60)
        if GATILHO.exists():
            GATILHO.unlink(missing_ok=True)
            log("data/rodar-agora encontrado: rodando fora de hora")
            roda()
            status(estado="esperando", proxima=alvo.strftime("%Y-%m-%d %H:%M"))
        if agora() >= alvo:
            roda()
            alvo = proximo(agora())
            status(estado="esperando", proxima=alvo.strftime("%Y-%m-%d %H:%M"))
            log(f"próxima rodada {alvo:%Y-%m-%d %H:%M} (Brasília)")


if __name__ == "__main__":
    main()
