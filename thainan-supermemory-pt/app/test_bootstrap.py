#!/usr/bin/env python3
"""
Testes do bootstrap do docker-compose.yml (1.0.13): só roda arquivo de app/ que bata com APP_SHA256.

O bloco `python -c "..."` é lido do próprio docker-compose.yml (com $$ -> $), então o teste roda
exatamente o que o container roda. Cenários: tag nova, cache 1.0.13 sem rede, cache 1.0.12 sem rede,
REF servindo arquivo antigo (rollback/tag errada), reserva /app conferida e não conferida, manifesto
coerente com os arquivos de app/.

`python3 test_bootstrap.py --manifesto` imprime o valor de APP_SHA256 para os arquivos atuais.
"""

import hashlib
import http.server
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest

# Servidores de teste em 127.0.0.1 não podem passar por proxy do ambiente.
for _k in ("NO_PROXY", "no_proxy"):
    os.environ[_k] = ",".join(x for x in (os.environ.get(_k, ""), "127.0.0.1", "localhost") if x)

AQUI = os.path.dirname(os.path.abspath(__file__))
COMPOSE = os.path.join(AQUI, "..", "docker-compose.yml")
FILES = ["llmproxy.py", "filter_stream.py", "download_supermemory.py", "read_key.sh", "entrypoint.sh"]


def sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def manifesto_atual():
    return " ".join(f"{f}={sha(os.path.join(AQUI, f))}" for f in FILES)


def ler_compose():
    with open(COMPOSE, encoding="utf-8") as f:
        return f.read()


def manifesto_compose(texto):
    linhas = texto.split("\n")
    i = next(n for n, l in enumerate(linhas) if l.strip() == "APP_SHA256: >-")
    partes = []
    for l in linhas[i + 1:]:
        if not l.startswith("        ") or ":" in l.split("=")[0]:
            break
        partes.append(l.strip())
    return " ".join(partes)


def bootstrap_py(texto):
    linhas = texto.split("\n")
    ini = next(n for n, l in enumerate(linhas) if l.strip() == 'python -c "')
    fim = next(n for n in range(ini + 1, len(linhas)) if linhas[n].strip() == '"')
    corpo = linhas[ini + 1:fim]
    recuo = min(len(l) - len(l.lstrip()) for l in corpo if l.strip())
    codigo = "\n".join(l[recuo:] for l in corpo).replace("$$", "$")
    assert '"' not in codigo, "o bloco do bootstrap não pode ter aspas duplas (fecharia o python -c)"
    return codigo


def porta_fechada():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class Servidor:
    """http.server numa pasta, numa thread."""

    def __init__(self, pasta):
        class H(http.server.SimpleHTTPRequestHandler):
            def __init__(s, *a, **k):
                super().__init__(*a, directory=pasta, **k)

            def log_message(s, *a):
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/"
        self.t = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.t.start()
        return self

    def __exit__(self, *a):
        self.httpd.shutdown()
        self.httpd.server_close()


class TestBootstrap(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = self.td.name
        self.app = os.path.join(self.root, "data-app")
        self.fb = os.path.join(self.root, "fallback")
        os.makedirs(self.fb)
        self.texto = ler_compose()
        self.codigo = bootstrap_py(self.texto)
        self.manifesto = manifesto_compose(self.texto)

    def tearDown(self):
        self.td.cleanup()

    def rodar(self, base_url, manifesto=None):
        env = dict(os.environ)
        env.update({
            "REF": "teste",
            "APP_RAW_BASE": base_url,
            "APP_BOOT_DIR": self.app,
            "APP_FALLBACK_DIR": self.fb,
            "APP_BOOT_TRIES": "1",
            "APP_SHA256": self.manifesto if manifesto is None else manifesto,
        })
        return subprocess.run([sys.executable, "-c", self.codigo], env=env, capture_output=True, text=True, timeout=60)

    def copiar_atuais(self, destino):
        os.makedirs(destino, exist_ok=True)
        for f in FILES:
            shutil.copyfile(os.path.join(AQUI, f), os.path.join(destino, f))

    def antigo(self, destino):
        """Estado 1.0.12: download_supermemory.py antigo (sem o patch do despejo)."""
        self.copiar_atuais(destino)
        with open(os.path.join(destino, "download_supermemory.py"), "ab") as f:
            f.write(b"\n# versao antiga\n")

    def conferir_app(self):
        for f in FILES:
            self.assertEqual(sha(os.path.join(self.app, f)), sha(os.path.join(AQUI, f)), f)

    def test_manifesto_do_compose_bate_com_app(self):
        self.assertEqual(self.manifesto, manifesto_atual(),
                         "APP_SHA256 do docker-compose.yml desatualizado: rode python3 test_bootstrap.py --manifesto")

    def test_tag_nova_baixa_e_confere(self):
        srv_dir = os.path.join(self.root, "srv")
        self.copiar_atuais(srv_dir)
        self.antigo(self.app)  # cache 1.0.12 no disco
        with Servidor(srv_dir) as s:
            r = self.rodar(s.url)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.conferir_app()
        self.assertIn("download_supermemory.py: baixado", r.stdout)

    def test_cache_1013_sem_rede_sobe(self):
        self.copiar_atuais(self.app)
        r = self.rodar(f"http://127.0.0.1:{porta_fechada()}/")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.conferir_app()
        self.assertEqual(r.stdout.count("cache conferido"), len(FILES))

    def test_cache_1012_sem_rede_falha_fechado(self):
        self.antigo(self.app)
        antes = sha(os.path.join(self.app, "download_supermemory.py"))
        r = self.rodar(f"http://127.0.0.1:{porta_fechada()}/")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("download_supermemory.py", r.stderr)
        self.assertIn("Nao vou subir com script antigo", r.stderr)
        # não apaga nem troca o arquivo antigo: só se recusa a usá-lo
        self.assertEqual(antes, sha(os.path.join(self.app, "download_supermemory.py")))

    def test_ref_servindo_arquivo_antigo_falha(self):
        # Tag errada ou rollback parcial: o REF responde, mas com o script antigo.
        srv_dir = os.path.join(self.root, "srv")
        self.antigo(srv_dir)
        with Servidor(srv_dir) as s:
            r = self.rodar(s.url)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("sha256 diferente", r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.app, "download_supermemory.py")))

    def test_reserva_app_conferida_sem_rede(self):
        self.copiar_atuais(self.fb)
        r = self.rodar(f"http://127.0.0.1:{porta_fechada()}/")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.conferir_app()

    def test_reserva_app_antiga_sem_rede_falha(self):
        self.antigo(self.fb)
        r = self.rodar(f"http://127.0.0.1:{porta_fechada()}/")
        self.assertNotEqual(r.returncode, 0)

    def test_sem_manifesto_falha(self):
        self.copiar_atuais(self.app)
        r = self.rodar(f"http://127.0.0.1:{porta_fechada()}/", manifesto="")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("APP_SHA256", r.stderr)

    def test_compose_sem_or_true_e_exec_conferido(self):
        self.assertNotIn('" || true', self.texto)
        self.assertIn('exec bash "$$D/entrypoint.sh"', self.texto)
        self.assertNotIn('exec bash "/app/entrypoint.sh"', self.texto)
        # O diretório conferido pelo bootstrap é o mesmo do exec (APP_BOOT_DIR exportado de D).
        self.assertIn('D="$${APP_BOOT_DIR:-/data/app}"', self.texto)
        self.assertIn('export APP_BOOT_DIR="$$D"', self.texto)
        self.assertIn("app_dir = os.environ['APP_BOOT_DIR']", self.codigo)

    def test_shell_do_compose_confere_e_executa_no_mesmo_lugar(self):
        # Roda o shell inteiro do compose trocando só o exec final por um eco do caminho executado.
        import re
        linhas = self.texto.split("\n")
        ini = next(n for n, l in enumerate(linhas) if l.strip() == "set -e")
        fim = next(n for n, l in enumerate(linhas) if l.strip() == 'exec bash "$$D/entrypoint.sh"')
        corpo = linhas[ini:fim + 1]
        recuo = len(corpo[0]) - len(corpo[0].lstrip())
        sh = "\n".join(l[recuo:] for l in corpo).replace("$$", "$")
        sh = re.sub(r"\( for i in .*\) &\n", "", sh)
        sh = sh.replace('exec bash "$D/entrypoint.sh"', 'echo "EXEC=$D/entrypoint.sh"; sha256sum "$D/entrypoint.sh"')
        self.copiar_atuais(self.app)
        env = dict(os.environ, REF="teste", APP_RAW_BASE=f"http://127.0.0.1:{porta_fechada()}/", APP_BOOT_DIR=self.app,
                   APP_FALLBACK_DIR=self.fb, APP_BOOT_TRIES="1", APP_SHA256=self.manifesto)
        r = subprocess.run(["sh", "-c", sh], env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"EXEC={self.app}/entrypoint.sh", r.stdout)
        self.assertIn(sha(os.path.join(AQUI, "entrypoint.sh")), r.stdout)
        # cache antigo: o shell para antes do exec
        self.antigo(self.app)
        r = subprocess.run(["sh", "-c", sh], env=env, capture_output=True, text=True, timeout=60)
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("EXEC=", r.stdout)


@unittest.skipUnless(os.environ.get("SM_BIN_REAL"), "defina SM_BIN_REAL=<binário oficial v0.0.9>")
class TestBootstrapMaisBinarioReal(unittest.TestCase):
    """Bootstrap (scripts conferidos) e depois o download_supermemory.py que ele deixou, no binário real:
    cache antigo (1.0.12) e final sem rede; cache corrompido baixa o oficial (SM_E2E_REDE=1)."""

    @classmethod
    def setUpClass(cls):
        cls.td = tempfile.TemporaryDirectory()
        root = cls.td.name
        cls.app = os.path.join(root, "data-app")
        srv = os.path.join(root, "srv")
        os.makedirs(srv)
        for f in FILES:
            shutil.copyfile(os.path.join(AQUI, f), os.path.join(srv, f))
        texto = ler_compose()
        env = dict(os.environ, REF="teste", APP_BOOT_DIR=cls.app, APP_FALLBACK_DIR=os.path.join(root, "nada"),
                   APP_BOOT_TRIES="1", APP_SHA256=manifesto_compose(texto))
        with Servidor(srv) as s:
            env["APP_RAW_BASE"] = s.url
            r = subprocess.run([sys.executable, "-c", bootstrap_py(texto)], env=env, capture_output=True, text=True, timeout=60)
        assert r.returncode == 0, r.stderr
        with open(os.environ["SM_BIN_REAL"], "rb") as f:
            cls.oficial = f.read()
        import download_supermemory as d
        cls.d = d
        cls.legado = cls.oficial.replace(d.ORIGINAL_TARGET, d.PATCHED_TARGET, 1).replace(d.ORIGINAL_CALLER_TARGET, d.PATCHED_CALLER_TARGET, 1)

    @classmethod
    def tearDownClass(cls):
        cls.td.cleanup()

    def _rodar(self, cache, rede):
        with tempfile.TemporaryDirectory() as td:
            binp = os.path.join(td, "bin", "supermemory-server")
            os.makedirs(os.path.dirname(binp))
            with open(binp, "wb") as f:
                f.write(cache)
            env = dict(os.environ, SUPERMEMORY_BIN_PATH=binp)
            if not rede:
                for k in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
                    env[k] = "http://127.0.0.1:9"
                env["NO_PROXY"] = env["no_proxy"] = ""
            r = subprocess.run([sys.executable, os.path.join(self.app, "download_supermemory.py")], env=env,
                               capture_output=True, text=True, timeout=600)
            return r, (sha(binp) if os.path.exists(binp) else None)

    def test_antigo_sem_rede(self):
        r, h = self._rodar(self.legado, rede=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(h, self.d.PATCHED_SHA256)
        self.assertNotIn("Baixando", r.stdout)

    def test_final_sem_rede(self):
        final = self.legado.replace(self.d.DUMP_ORIGINAL_TARGET, self.d.DUMP_PATCHED_TARGET, 1)
        r, h = self._rodar(final, rede=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(h, self.d.PATCHED_SHA256)

    def test_corrompido_sem_rede_nao_sobe(self):
        r, h = self._rodar(self.legado[:-4] + b"ZZZZ", rede=False)
        self.assertNotEqual(r.returncode, 0)

    @unittest.skipUnless(os.environ.get("SM_E2E_REDE") == "1", "SM_E2E_REDE=1 baixa o oficial de verdade (311 MB)")
    def test_corrompido_com_rede_baixa_de_novo(self):
        r, h = self._rodar(self.legado[:-4] + b"ZZZZ", rede=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(h, self.d.PATCHED_SHA256)
        self.assertIn("Baixando", r.stdout)


if __name__ == "__main__":
    if sys.argv[1:] == ["--manifesto"]:
        print(manifesto_atual())
        sys.exit(0)
    unittest.main()
