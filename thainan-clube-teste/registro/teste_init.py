#!/usr/bin/env python3
"""Exercise the compose's real init command on disposable files, never Umbrel."""
import hashlib
import io
import json
from pathlib import Path
import subprocess
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parent.parent
compose = (ROOT / "docker-compose.yml").read_text()
script = compose.split("        set -e\n", 1)[1].split("\n\n  db:", 1)[0]
script = "set -e\n" + "\n".join(line[8:] for line in script.splitlines())
# Compose interpola o comando antes do shell: "$nome"/"${nome}" sozinhos viram vazio e "$$" vira "$".
# Sem isto o teste roda um script diferente do que o container recebe.
import re
assert not re.search(r"\$[A-Za-z_{]", script.replace("$$", "")), "init com $ sem escape: Compose interpolaria"
script = script.replace("$$", "$")
required = [
    "default.conf", "00-registro.conf", "registro/funcoes.sh",
    "registro/inicio.sh", "registro/vigia.sh", "registro/preserva.sh",
    "registro/ler.sh", "registro/operador.sh", "registro/acesso.inc",
    "nginx-proxy/default.conf",
]

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def run_case(case):
    with tempfile.TemporaryDirectory(prefix="neo-cfg-") as name:
        root = Path(name)
        incoming = root / "incoming"
        incoming.mkdir()
        old = root / "cfg/nginx-portao/default.conf"
        old.parent.mkdir(parents=True)
        old.write_text("before\n")
        archive = incoming / "cfg-registro-ficticio.tgz"
        with tarfile.open(archive, "w:gz") as tar:
            for path in required:
                if case == "incomplete" and path == "registro/vigia.sh":
                    continue
                if case == "no-proxy" and path.startswith("nginx-proxy/"):
                    continue
                if case == "proxy-only" and not path.startswith("nginx-proxy/"):
                    continue
                payload = b"after\n"
                if case == "near-name" and path == "registro/vigia.sh":
                    path = "registro/vigiaXsh"
                entry = tarfile.TarInfo(("" if path.startswith("nginx-proxy/") else "nginx-portao/") + path)
                entry.size = len(payload)
                tar.addfile(entry, io.BytesIO(payload))
        sidecar = archive.with_name(archive.name + ".sha256")
        if case in ("valid", "incomplete", "near-name", "extract-failure", "no-proxy"):
            sidecar.write_text(f"{digest(archive)}  {archive.name}\n")
        elif case == "wrong-artifact":
            reference = incoming / "unrelated.txt"
            reference.write_text("reference\n")
            sidecar.write_text(f"{digest(reference)}  {reference.name}\n")
        elif case == "wrong-hash":
            sidecar.write_text(f"{'0'*64}  {archive.name}\n")
        elif case == "corrupt":
            archive.write_text("not a tar\n")
            sidecar.write_text(f"{digest(archive)}  {archive.name}\n")

        # This uses the shell, tar, sha256sum and filesystem but does not chown
        # or touch the live installation. The absolute /data path is replaced.
        sh = "chown() { :; }\n" + script.replace("$$", "$").replace("/data", str(root))
        if case == "extract-failure":
            sh = 'tar() { if [ "$1" = xzf ]; then return 1; else command tar "$@"; fi; }\n' + sh
        result = subprocess.run(["sh", "-c", sh], text=True, capture_output=True)
        if case == "extract-failure":
            assert result.returncode != 0, (case, result.stdout, result.stderr)
            assert "aplicado" not in result.stdout, (case, result.stdout)
            assert archive.exists(), (case, result.stdout)
            print(case, "OK")
            return
        if result.returncode:
            raise AssertionError((case, result.returncode, result.stdout, result.stderr))
        assert old.read_text() == ("after\n" if case == "valid" else "before\n"), (case, result.stdout, result.stderr)
        proxy = root / "cfg/nginx-proxy/default.conf"
        assert proxy.exists() == (case == "valid"), (case, "proxy", result.stdout)
        assert archive.exists() == (case != "valid"), (case, result.stdout, result.stderr)
        print(case, "OK")

for case in ("valid", "wrong-artifact", "wrong-hash", "missing-hash", "incomplete", "near-name", "corrupt", "extract-failure", "no-proxy", "proxy-only"):
    run_case(case)


def testar_borda_backend():
    """O entrypoint final deve usar os dois endereços mesmo com env antigo."""
    backend = compose.split("\n  backend:\n", 1)[1].split("\n  backup:", 1)[0]
    line = next(line for line in backend.splitlines() if line.lstrip().startswith("entrypoint:"))
    entrypoint = json.loads(line.split("entrypoint:", 1)[1])
    for conteudo in ("NODE_ENV=production\n", "NODE_ENV=production\nTRUST_PROXY_IPS=10.250.21.11\n"):
        with tempfile.TemporaryDirectory(prefix="neo-env-") as name:
            env = Path(name) / "backend.env"
            env.write_text(conteudo)
            sh = entrypoint[2].replace("$$", "$").replace("/backend-env/backend.env", str(env)).replace("/cfg/env/backend.env", str(env))
            assert "exec node dist/index.js" in sh
            sh = sh.replace("exec node dist/index.js", 'printf "%s\\n%s\\n" "${TRUST_PROXY_IPS:-}" "${CLUBE_LOG_DIR:-}"')
            result = subprocess.run(["sh", "-c", sh], text=True, capture_output=True, check=True)
            assert result.stdout == "10.250.21.11,10.250.21.10\n/logs\n", result.stdout
    print("borda backend OK (sem env e env antigo)")


testar_borda_backend()


def testar_logs_backend():
    """Pasta do log do backend: criada pelo init com 750, montada em /logs e fora de data/registros."""
    with tempfile.TemporaryDirectory(prefix="neo-logs-") as name:
        root = Path(name)
        (root / "incoming").mkdir()
        sh = "chown() { :; }\n" + script.replace("/data", str(root))
        result = subprocess.run(["sh", "-c", sh], text=True, capture_output=True)
        assert result.returncode == 0, (result.stdout, result.stderr)
        pasta = root / "logs-backend"
        assert pasta.is_dir(), result.stdout
        assert oct(pasta.stat().st_mode & 0o777) == "0o750", oct(pasta.stat().st_mode)
    assert "chown 1000:1000 /data/logs-backend" in script
    backend = compose.split("\n  backend:\n", 1)[1].split("\n  backup:", 1)[0]
    assert "      - ${APP_DATA_DIR}/data/logs-backend:/logs\n" in backend
    assert "registros" not in backend
    print("logs do backend OK (init 750, volume /logs)")


testar_logs_backend()


def testar_env_privado():
    """Migração da config fictícia: sem cópia compartilhada, idempotente e falha fechada."""
    for caso in ('migra', 'reinicia', 'falha-chmod', 'falha-chown', 'dois-arquivos'):
        with tempfile.TemporaryDirectory(prefix='neo-env-isolado-') as name:
            root = Path(name)
            (root / 'incoming').mkdir()
            antigo = root / 'cfg/env/backend.env'
            novo = root / 'backend-env/backend.env'
            antigo.parent.mkdir(parents=True)
            if caso in ('reinicia', 'dois-arquivos'):
                novo.parent.mkdir()
                novo.write_text('FIXTURE=novo\n')
                novo.chmod(0o644)
            if caso != 'reinicia':
                antigo.write_text('FIXTURE=antigo\n')
                antigo.chmod(0o644)
            stub = 'chown() { :; }\n'
            if caso == 'falha-chmod':
                stub += 'chmod() { case "$2" in */backend.env) return 1;; esac; command chmod "$@"; }\n'
            if caso == 'falha-chown':
                stub = 'chown() { case "$2" in */backend.env) return 1;; esac; }\n'
            result = subprocess.run(['sh','-c',stub+script.replace('/data',str(root))],text=True,capture_output=True)
            if caso in ('falha-chmod','falha-chown','dois-arquivos'):
                assert result.returncode != 0 and 'init: ok' not in result.stdout, caso
            else:
                assert result.returncode == 0, (caso,result.stdout,result.stderr)
                assert not antigo.exists() and novo.is_file(), caso
                assert novo.stat().st_mode & 0o777 == 0o600, caso
                assert novo.parent.stat().st_mode & 0o777 == 0o700, caso
                assert novo.read_text() == ('FIXTURE=novo\n' if caso=='reinicia' else 'FIXTURE=antigo\n')
            print('env privado',caso,'OK')
    # Só os dois consumidores recebem o volume privado, e ambos leem o novo caminho.
    for service in ('backend','backup'):
        section=re.split(r'\n  [\w-]+:\n',compose.split(f'\n  {service}:\n',1)[1],1)[0]
        assert '/data/backend-env:/backend-env:ro' in section
        assert '/backend-env/backend.env' in section
        assert '/data/cfg:/cfg:ro' not in section
    assert compose.count('/data/backend-env:/backend-env:ro') == 2
    print('montagens privadas OK')

testar_env_privado()


def testar_backup_env_privado():
    backup_compose = (ROOT.parent / 'thainan-backup-clube/docker-compose.yml').read_text()
    assert '        copiar_backend_env() {' in backup_compose, 'backup não preserva config isolada'
    texto = backup_compose.split('        copiar_backend_env() {',1)[1].split('\n        }',1)[0]
    funcao = 'copiar_backend_env() {' + texto.replace('$$','$')+'\n}\n'
    for caso in ('antigo','novo','ambos','nenhum'):
        with tempfile.TemporaryDirectory(prefix='neo-backup-env-') as name:
            root = Path(name)
            legado = root/'legado'; privado = root/'privado'; destino = root/'pacote/env/backend.env'
            destino.parent.mkdir(parents=True)
            if caso in ('antigo','ambos'): legado.write_text('FIXTURE=antigo\n')
            if caso in ('novo','ambos'): privado.write_text('FIXTURE=novo\n')
            resultado = subprocess.run(['sh','-c',funcao+'copiar_backend_env "$1" "$2" "$3"','sh',str(legado),str(privado),str(destino)],text=True,capture_output=True)
            if caso in ('ambos','nenhum'):
                assert resultado.returncode != 0 and not destino.exists(), caso
            else:
                assert resultado.returncode == 0, caso
                assert destino.read_text() == f'FIXTURE={caso}\n' and destino.stat().st_mode & 0o777 == 0o600
            print('backup privado',caso,'OK')
    assert 'copiar_backend_env /clube/data/cfg/env/backend.env /clube/data/backend-env/backend.env' in backup_compose

# Executado depois dos casos reais de init.
testar_backup_env_privado()


def testar_config_legada_em_pacote():
    for existe in (False, True):
        with tempfile.TemporaryDirectory(prefix='neo-pacote-env-') as name:
            root = Path(name)
            incoming=root/'incoming'; incoming.mkdir()
            novo=root/'backend-env/backend.env'
            if existe:
                novo.parent.mkdir(); novo.write_text('FIXTURE=existente\n')
            pacote=incoming/'cfg-ficticio.tgz'
            with tarfile.open(pacote,'w:gz') as tar:
                dado=b'FIXTURE=restaurado\n'; info=tarfile.TarInfo('env/backend.env'); info.size=len(dado); tar.addfile(info,io.BytesIO(dado))
            result=subprocess.run(['sh','-c','chown() { :; }\n'+script.replace('/data',str(root))],text=True,capture_output=True)
            assert (result.returncode != 0)==existe,(existe,result.stdout,result.stderr)
            assert not (root/'cfg/env/backend.env').exists()
            assert novo.read_text()==('FIXTURE=existente\n' if existe else 'FIXTURE=restaurado\n')
            assert pacote.exists()==existe
            print('pacote cfg legado', 'recusado' if existe else 'migrado','OK')

testar_config_legada_em_pacote()
