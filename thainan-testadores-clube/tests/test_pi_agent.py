import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
import pi_agent as A


class Summary(unittest.TestCase):
    def test_sem_resposta_nem_falha(self):
        comando = {"type": "tool_execution_start"}
        for eventos, erros, esperado in (
            ([], [], "Pi terminou sem comando e sem resposta"),
            ([comando], [], ""),
            ([], ["x" * 2000 + "\n", "fim"], "x" * 1996 + "\nfim"),
            ([comando], ["x" * 2000 + "\n", "fim"], "x" * 1996 + "\nfim"),
        ):
            with self.subTest(comando=bool(eventos), stderr=bool(erros)):
                self.assertEqual(A.summary(eventos, "m/x", False, 0, erros, 1)["result"], esperado)
