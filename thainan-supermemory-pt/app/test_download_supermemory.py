#!/usr/bin/env python3
"""
Testes unitários para download_supermemory.py (patch do binário e suporte a cache).
"""

import io
import os
import stat
import tempfile
import unittest
from unittest.mock import patch

# Servidores de teste em 127.0.0.1 não podem passar por proxy do ambiente.
for _k in ("NO_PROXY", "no_proxy"):
    os.environ[_k] = ",".join(x for x in (os.environ.get(_k, ""), "127.0.0.1", "localhost") if x)

from download_supermemory import (
    DUMP_ORIGINAL_TARGET,
    DUMP_PATCHED_TARGET,
    DUMP_SEQ_ORIGINAL,
    DUMP_SEQ_PATCHED,
    DumpPatchError,
    ORIGINAL_TARGET,
    PATCHED_TARGET,
    ORIGINAL_CALLER_TARGET,
    PATCHED_CALLER_TARGET,
    check_cache_and_patch,
    patch_binary,
)


class TestSupermemoryPatch(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.fake_bin = os.path.join(self.temp_dir.name, "supermemory-server")

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_patch_fake_file_target_to_patched_same_size(self):
        initial_data = b"HEAD_" + ORIGINAL_TARGET + b"_MID_" + ORIGINAL_CALLER_TARGET + b"_D_" + DUMP_ORIGINAL_TARGET + b"_TAIL"
        with open(self.fake_bin, "wb") as f:
            f.write(initial_data)

        size_before = os.path.getsize(self.fake_bin)
        res = patch_binary(self.fake_bin)

        self.assertTrue(res)
        self.assertTrue(os.path.exists(self.fake_bin))

        with open(self.fake_bin, "rb") as f:
            patched_data = f.read()

        size_after = os.path.getsize(self.fake_bin)
        self.assertEqual(size_before, size_after, "O tamanho do binário deve ser rigorosamente igual após o patch")
        self.assertNotIn(ORIGINAL_TARGET, patched_data)
        self.assertIn(PATCHED_TARGET, patched_data)
        self.assertNotIn(ORIGINAL_CALLER_TARGET, patched_data)
        self.assertIn(PATCHED_CALLER_TARGET, patched_data)

        mode = stat.S_IMODE(os.stat(self.fake_bin).st_mode)
        self.assertEqual(mode, 0o755, "Permissão do arquivo deve ser mantida como 0755")

    def test_patch_idempotent(self):
        initial_data = b"HEAD_" + ORIGINAL_TARGET + b"_MID_" + ORIGINAL_CALLER_TARGET + b"_D_" + DUMP_ORIGINAL_TARGET + b"_TAIL"
        with open(self.fake_bin, "wb") as f:
            f.write(initial_data)

        # Primeiro patch
        res1 = patch_binary(self.fake_bin)
        self.assertTrue(res1)
        with open(self.fake_bin, "rb") as f:
            data_after_first = f.read()

        # Segundo patch no arquivo já patchado
        res2 = patch_binary(self.fake_bin)
        self.assertTrue(res2)
        with open(self.fake_bin, "rb") as f:
            data_after_second = f.read()

        self.assertEqual(data_after_first, data_after_second, "Patch subsequente deve ser idempotente")
        self.assertIn(PATCHED_TARGET, data_after_second)
        self.assertIn(PATCHED_CALLER_TARGET, data_after_second)

    def test_patch_missing_all_targets_aborts_and_keeps_file(self):
        # Sem o alvo do despejo: aborta (DumpPatchError) e não toca no arquivo.
        initial_data = b"BINARY_WITHOUT_TARGETS\x00\x01\x02"
        with open(self.fake_bin, "wb") as f:
            f.write(initial_data)

        with self.assertRaises(DumpPatchError):
            patch_binary(self.fake_bin)
        with open(self.fake_bin, "rb") as f:
            data_after = f.read()
        self.assertEqual(initial_data, data_after, "Arquivo não deve ser modificado se o alvo não existir")

    def test_patch_missing_nosleep_logs_warning_and_returns_false(self):
        initial_data = b"SEM_NOSLEEP_" + DUMP_ORIGINAL_TARGET + b"\x00\x01"
        with open(self.fake_bin, "wb") as f:
            f.write(initial_data)

        stderr_buf = io.StringIO()
        with patch("sys.stderr", stderr_buf):
            res = patch_binary(self.fake_bin)

        self.assertFalse(res)
        self.assertIn("AVISO", stderr_buf.getvalue())

    def test_patch_nonexistent_file(self):
        nonexistent = os.path.join(self.temp_dir.name, "does_not_exist")
        stderr_buf = io.StringIO()
        with patch("sys.stderr", stderr_buf):
            res = patch_binary(nonexistent)
        self.assertFalse(res)

    def test_check_cache_and_patch_with_existing_unpatched_and_patched(self):
        import hashlib
        import download_supermemory as d
        # 1. Arquivo não existente -> False
        self.assertFalse(check_cache_and_patch(self.fake_bin))

        # 2. Arquivo vazio -> False
        with open(self.fake_bin, "wb") as f:
            pass
        self.assertFalse(check_cache_and_patch(self.fake_bin))

        oficial = b"ABC_" + ORIGINAL_TARGET + b"_MID_" + ORIGINAL_CALLER_TARGET + b"_D_" + DUMP_ORIGINAL_TARGET + b"_XYZ"
        final = oficial.replace(ORIGINAL_TARGET, PATCHED_TARGET).replace(ORIGINAL_CALLER_TARGET, PATCHED_CALLER_TARGET).replace(DUMP_ORIGINAL_TARGET, DUMP_PATCHED_TARGET)

        # 3. sha256 desconhecido (mesmo com os alvos) -> False, sem reescrever o arquivo
        with open(self.fake_bin, "wb") as f:
            f.write(oficial)
        self.assertFalse(check_cache_and_patch(self.fake_bin))
        with open(self.fake_bin, "rb") as f:
            self.assertEqual(f.read(), oficial)

        # 4. sha256 do oficial -> aplica patch, confere o final e retorna True; 5. final em cache -> True
        h = lambda b: hashlib.sha256(b).hexdigest()
        with patch.object(d, "EXPECTED_SHA256", h(oficial)), patch.object(d, "PATCHED_SHA256", h(final)):
            self.assertTrue(check_cache_and_patch(self.fake_bin))
            with open(self.fake_bin, "rb") as f:
                self.assertEqual(f.read(), final)
            self.assertTrue(check_cache_and_patch(self.fake_bin))

        # 6. oficial cujo resultado não bate com o sha final esperado -> False, nada gravado
        with open(self.fake_bin, "wb") as f:
            f.write(oficial)
        with patch.object(d, "EXPECTED_SHA256", h(oficial)), patch.object(d, "PATCHED_SHA256", "0" * 64):
            self.assertFalse(check_cache_and_patch(self.fake_bin))
        with open(self.fake_bin, "rb") as f:
            self.assertEqual(f.read(), oficial)

    def test_patch_partially_patched_v1_0_3_state(self):
        # Estado parcial antigo (sha desconhecido): descartado (o main baixa de novo), sem reescrever.
        data = b"ABC_" + PATCHED_TARGET + b"_MID_" + ORIGINAL_CALLER_TARGET + b"_D_" + DUMP_ORIGINAL_TARGET + b"_XYZ"
        with open(self.fake_bin, "wb") as f:
            f.write(data)
        self.assertFalse(check_cache_and_patch(self.fake_bin))
        with open(self.fake_bin, "rb") as f:
            self.assertEqual(f.read(), data)


class TestDumpIntervalPatch(unittest.TestCase):
    """Patch do intervalo de despejo do banco (oq5=1e4 -> oq5=6e5, 1.0.13). Falha se o patch não aplicar."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.fake_bin = os.path.join(self.temp_dir.name, "supermemory-server")

    def tearDown(self):
        self.temp_dir.cleanup()

    def _write(self, data: bytes):
        with open(self.fake_bin, "wb") as f:
            f.write(data)

    def _read(self) -> bytes:
        with open(self.fake_bin, "rb") as f:
            return f.read()

    def _full_fake(self, dump=DUMP_ORIGINAL_TARGET):
        return b"A_" + ORIGINAL_TARGET + b"_B_" + ORIGINAL_CALLER_TARGET + b"_C_" + dump + b"function Hq5(z){}_Z"

    def test_same_size_and_exactly_once(self):
        self.assertEqual(len(DUMP_SEQ_ORIGINAL), len(DUMP_SEQ_PATCHED))
        self.assertEqual(len(DUMP_ORIGINAL_TARGET), len(DUMP_PATCHED_TARGET))
        self._write(self._full_fake())
        before = os.path.getsize(self.fake_bin)
        self.assertTrue(patch_binary(self.fake_bin))
        data = self._read()
        self.assertEqual(before, len(data))
        self.assertEqual(data.count(DUMP_SEQ_PATCHED), 1)
        self.assertEqual(data.count(DUMP_SEQ_ORIGINAL), 0)
        self.assertIn(b'oq5=6e5;function Hq5', data)

    def test_idempotent(self):
        self._write(self._full_fake())
        self.assertTrue(patch_binary(self.fake_bin))
        first = self._read()
        self.assertTrue(patch_binary(self.fake_bin))
        self.assertEqual(first, self._read())

    def test_legacy_nosleep_only_gets_dump_patch(self):
        # Estado do binário em cache até a 1.0.12: noSleep patchado, despejo ainda 10 s.
        import hashlib
        import download_supermemory as d
        legado = b"A_" + PATCHED_TARGET + b"_B_" + PATCHED_CALLER_TARGET + b"_C_" + DUMP_ORIGINAL_TARGET
        final = legado.replace(DUMP_ORIGINAL_TARGET, DUMP_PATCHED_TARGET)
        self._write(legado)
        with patch.object(d, "LEGACY_PATCHED_SHA256", hashlib.sha256(legado).hexdigest()), \
                patch.object(d, "PATCHED_SHA256", hashlib.sha256(final).hexdigest()):
            self.assertTrue(check_cache_and_patch(self.fake_bin))
        data = self._read()
        self.assertIn(DUMP_PATCHED_TARGET, data)
        self.assertNotIn(DUMP_SEQ_ORIGINAL, data)

    def test_target_missing_aborts_without_writing(self):
        data = b"A_" + ORIGINAL_TARGET + b"_B_" + ORIGINAL_CALLER_TARGET + b"_C_oq5=2e4;_Z"
        self._write(data)
        with self.assertRaises(DumpPatchError):
            patch_binary(self.fake_bin)
        self.assertEqual(data, self._read())

    def test_target_twice_aborts_without_writing(self):
        data = self._full_fake() + b"_" + DUMP_ORIGINAL_TARGET
        self._write(data)
        with self.assertRaises(DumpPatchError):
            patch_binary(self.fake_bin)
        self.assertEqual(data, self._read())

    def test_bare_sequence_elsewhere_aborts(self):
        # Contexto 1 vez, mas oq5=1e4 solto em outro lugar = 2 ocorrências da sequência.
        data = self._full_fake() + b"_x=oq5=1e4_"
        self._write(data)
        with self.assertRaises(DumpPatchError):
            patch_binary(self.fake_bin)
        self.assertEqual(data, self._read())

    def test_mixed_original_and_patched_aborts(self):
        data = self._full_fake() + b"_" + DUMP_PATCHED_TARGET
        self._write(data)
        with self.assertRaises(DumpPatchError):
            patch_binary(self.fake_bin)
        self.assertEqual(data, self._read())

    def test_script_exits_nonzero_when_patch_cannot_apply(self):
        # Ponto de entrada real (cli): cache corrompido, download de um "oficial" com o sha aceito mas sem
        # o alvo do despejo -> código 3 e o servidor não sobe (o entrypoint roda com set -e).
        import hashlib, subprocess, sys as _sys
        srv = os.path.join(self.temp_dir.name, "srv")
        os.makedirs(srv)
        ruim = b"A_" + ORIGINAL_TARGET + b"_B_" + ORIGINAL_CALLER_TARGET + b"_C_oq5=2e4;"
        with open(os.path.join(srv, "bin"), "wb") as f:
            f.write(ruim)
        self._write(b"corrompido")
        code = (
            "import sys, download_supermemory as d\n"
            "d.EXPECTED_SHA256 = sys.argv[1]\n"
            "d.DOWNLOAD_URL = sys.argv[2]\n"
            "raise SystemExit(d.cli())\n"
        )
        env = dict(os.environ, SUPERMEMORY_BIN_PATH=self.fake_bin)
        with _Srv(srv) as s:
            r = subprocess.run([_sys.executable, "-c", code, hashlib.sha256(ruim).hexdigest(), s.url + "bin"],
                               cwd=os.path.dirname(os.path.abspath(__file__)), env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertIn("ERRO", r.stderr)


@unittest.skipUnless(os.environ.get("SM_BIN_REAL"), "defina SM_BIN_REAL=<binário oficial v0.0.9> pra rodar no binário real")
class TestRealBinary(unittest.TestCase):
    """Roda os patches no binário oficial (311.702.570 bytes) e confere o sha256 final."""

    def test_real_binary_reaches_patched_sha(self):
        import hashlib, shutil
        from download_supermemory import EXPECTED_SHA256, PATCHED_SHA256, LEGACY_PATCHED_SHA256, verify_final
        src = os.environ["SM_BIN_REAL"]
        with tempfile.TemporaryDirectory() as td:
            dst = os.path.join(td, "supermemory-server")
            shutil.copyfile(src, dst)
            h = hashlib.sha256(open(dst, "rb").read()).hexdigest()
            self.assertIn(h, (EXPECTED_SHA256, LEGACY_PATCHED_SHA256))
            self.assertTrue(check_cache_and_patch(dst))
            data = open(dst, "rb").read()
            self.assertEqual(data.count(DUMP_SEQ_PATCHED), 1)
            self.assertEqual(data.count(DUMP_SEQ_ORIGINAL), 0)
            self.assertEqual(hashlib.sha256(data).hexdigest(), PATCHED_SHA256)
            verify_final(dst)



class _Srv:
    """Serve uma pasta por HTTP numa thread (download falso do binário)."""

    def __init__(self, pasta):
        import functools, http.server, threading
        h = functools.partial(http.server.SimpleHTTPRequestHandler, directory=pasta)
        h.log_message = lambda *a, **k: None
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), h)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/"
        self.t = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.t.start()
        return self

    def __exit__(self, *a):
        self.httpd.shutdown()
        self.httpd.server_close()


def _url_morta():
    import socket
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close()
    return f"http://127.0.0.1:{p}/bin"


class TestMainFake(unittest.TestCase):
    """main() de ponta a ponta com binários falsos e os sha256 trocados pelos dos falsos."""

    def setUp(self):
        import hashlib
        import download_supermemory as d
        self.d = d
        self.td = tempfile.TemporaryDirectory()
        self.bin = os.path.join(self.td.name, "bin", "supermemory-server")
        self.oficial = b"OFICIAL_" + ORIGINAL_TARGET + b"_" + ORIGINAL_CALLER_TARGET + b"_" + DUMP_ORIGINAL_TARGET + b"_FIM"
        legado = self.oficial.replace(ORIGINAL_TARGET, PATCHED_TARGET).replace(ORIGINAL_CALLER_TARGET, PATCHED_CALLER_TARGET)
        self.final = legado.replace(DUMP_ORIGINAL_TARGET, DUMP_PATCHED_TARGET)
        self.legado = legado
        h = lambda b: hashlib.sha256(b).hexdigest()
        self.patches = [
            patch.object(d, "EXPECTED_SHA256", h(self.oficial)),
            patch.object(d, "LEGACY_PATCHED_SHA256", h(legado)),
            patch.object(d, "PATCHED_SHA256", h(self.final)),
        ]
        for p in self.patches:
            p.start()
        self.srv_dir = os.path.join(self.td.name, "srv")
        os.makedirs(self.srv_dir)
        with open(os.path.join(self.srv_dir, "bin"), "wb") as f:
            f.write(self.oficial)

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.td.cleanup()

    def _cache(self, data):
        os.makedirs(os.path.dirname(self.bin), exist_ok=True)
        with open(self.bin, "wb") as f:
            f.write(data)

    def _main(self, url):
        with patch.object(self.d, "DOWNLOAD_URL", url), patch.dict(os.environ, {"SUPERMEMORY_BIN_PATH": self.bin}):
            self.d.main()
        with open(self.bin, "rb") as f:
            return f.read()

    def test_cache_antigo_sem_rede(self):
        self._cache(self.legado)
        self.assertEqual(self._main(_url_morta()), self.final)

    def test_cache_final_sem_rede(self):
        self._cache(self.final)
        self.assertEqual(self._main(_url_morta()), self.final)

    def test_cache_oficial_sem_rede(self):
        self._cache(self.oficial)
        self.assertEqual(self._main(_url_morta()), self.final)

    def test_cache_corrompido_baixa_de_novo(self):
        self._cache(self.final[:-3] + b"XXX")
        with _Srv(self.srv_dir) as s:
            self.assertEqual(self._main(s.url + "bin"), self.final)

    def test_cache_corrompido_sem_rede_falha(self):
        self._cache(b"lixo")
        with self.assertRaises(Exception):
            self._main(_url_morta())

    def test_download_sem_alvo_do_despejo_aborta(self):
        # Oficial (sha conferido) sem a sequência: verify_final/patch abortam, nunca sobe com 10 s.
        import hashlib
        ruim = self.oficial.replace(DUMP_ORIGINAL_TARGET, b"X" * len(DUMP_ORIGINAL_TARGET))
        with open(os.path.join(self.srv_dir, "bin"), "wb") as f:
            f.write(ruim)
        with patch.object(self.d, "EXPECTED_SHA256", hashlib.sha256(ruim).hexdigest()):
            with _Srv(self.srv_dir) as s, self.assertRaises(DumpPatchError):
                self._main(s.url + "bin")


@unittest.skipUnless(os.environ.get("SM_BIN_REAL"), "defina SM_BIN_REAL=<binário oficial v0.0.9>")
class TestMainRealBinary(unittest.TestCase):
    """main() no binário real: cache antigo (1.0.12) e final sem rede; cache corrompido baixa de novo."""

    @classmethod
    def setUpClass(cls):
        import hashlib
        import download_supermemory as d
        cls.d = d
        with open(os.environ["SM_BIN_REAL"], "rb") as f:
            cls.oficial = f.read()
        assert hashlib.sha256(cls.oficial).hexdigest() == d.EXPECTED_SHA256
        b = cls.oficial.replace(ORIGINAL_TARGET, PATCHED_TARGET, 1).replace(ORIGINAL_CALLER_TARGET, PATCHED_CALLER_TARGET, 1)
        assert hashlib.sha256(b).hexdigest() == d.LEGACY_PATCHED_SHA256
        cls.legado = b

    def _rodar(self, cache, url):
        import hashlib
        with tempfile.TemporaryDirectory() as td:
            binp = os.path.join(td, "bin", "supermemory-server")
            os.makedirs(os.path.dirname(binp))
            with open(binp, "wb") as f:
                f.write(cache)
            with patch.object(self.d, "DOWNLOAD_URL", url), patch.dict(os.environ, {"SUPERMEMORY_BIN_PATH": binp}):
                self.d.main()
            with open(binp, "rb") as f:
                return hashlib.sha256(f.read()).hexdigest()

    def test_antigo_sem_rede(self):
        self.assertEqual(self._rodar(self.legado, _url_morta()), self.d.PATCHED_SHA256)

    def test_final_sem_rede(self):
        final = self.legado.replace(DUMP_ORIGINAL_TARGET, DUMP_PATCHED_TARGET, 1)
        self.assertEqual(self._rodar(final, _url_morta()), self.d.PATCHED_SHA256)

    def test_corrompido_baixa_de_novo(self):
        with tempfile.TemporaryDirectory() as srv:
            with open(os.path.join(srv, "bin"), "wb") as f:
                f.write(self.oficial)
            with _Srv(srv) as s:
                self.assertEqual(self._rodar(self.legado[:-4] + b"ZZZZ", s.url + "bin"), self.d.PATCHED_SHA256)


if __name__ == "__main__":
    unittest.main()
