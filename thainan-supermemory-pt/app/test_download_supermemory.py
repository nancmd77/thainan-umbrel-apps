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
        # 1. Arquivo não existente -> False
        self.assertFalse(check_cache_and_patch(self.fake_bin))

        # 2. Arquivo vazio -> False
        with open(self.fake_bin, "wb") as f:
            pass
        self.assertFalse(check_cache_and_patch(self.fake_bin))

        # 3. Arquivo com o alvo não patchado -> aplica patch e retorna True
        with open(self.fake_bin, "wb") as f:
            f.write(b"ABC_" + ORIGINAL_TARGET + b"_MID_" + ORIGINAL_CALLER_TARGET + b"_D_" + DUMP_ORIGINAL_TARGET + b"_XYZ")
        self.assertTrue(check_cache_and_patch(self.fake_bin))
        with open(self.fake_bin, "rb") as f:
            content = f.read()
        self.assertIn(PATCHED_TARGET, content)

        # 4. Arquivo já patchado em cache -> retorna True
        self.assertTrue(check_cache_and_patch(self.fake_bin))

    def test_patch_partially_patched_v1_0_3_state(self):
        # Conteúdo já com PATCHED_TARGET mas com ORIGINAL_CALLER_TARGET ainda presente
        with open(self.fake_bin, "wb") as f:
            f.write(b"ABC_" + PATCHED_TARGET + b"_MID_" + ORIGINAL_CALLER_TARGET + b"_D_" + DUMP_ORIGINAL_TARGET + b"_XYZ")
        self.assertTrue(check_cache_and_patch(self.fake_bin))
        with open(self.fake_bin, "rb") as f:
            content = f.read()
        self.assertIn(PATCHED_TARGET, content)
        self.assertIn(PATCHED_CALLER_TARGET, content)
        self.assertNotIn(ORIGINAL_CALLER_TARGET, content)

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
        self._write(b"A_" + PATCHED_TARGET + b"_B_" + PATCHED_CALLER_TARGET + b"_C_" + DUMP_ORIGINAL_TARGET)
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
        # O entrypoint roda com set -e: saída != 0 aqui impede o servidor de subir com 10 s.
        import subprocess, sys as _sys
        self._write(b"A_" + PATCHED_TARGET + b"_B_" + PATCHED_CALLER_TARGET + b"_C_oq5=2e4;")
        code = (
            "import download_supermemory as d, sys\n"
            "try:\n"
            "    d.patch_binary(sys.argv[1])\n"
            "except d.DumpPatchError:\n"
            "    sys.exit(3)\n"
        )
        r = subprocess.run([_sys.executable, "-c", code, self.fake_bin], cwd=os.path.dirname(os.path.abspath(__file__)))
        self.assertEqual(r.returncode, 3)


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


if __name__ == "__main__":
    unittest.main()
