"""Testa os heredocs dos apps com PyYAML, sem Docker e sem rede."""

import ast
from contextlib import redirect_stdout
import importlib.util
import io
import os
from pathlib import Path
import re
import stat
import tempfile
import unittest
from unittest.mock import patch

import yaml


ROOT = Path(__file__).resolve().parents[1]


def heredoc(app, nome):
    compose = yaml.safe_load((ROOT / app / 'docker-compose.yml').read_text())
    init = compose['services']['init']['command'][0].replace('$$', '$')
    padrao = rf"^cat > \S*/{re.escape(nome)} <<'(\w+)'\n(.*?)^\1$"
    return re.search(padrao, init, re.MULTILINE | re.DOTALL)[2]


class ReceptorTest(unittest.TestCase):
    def setUp(self):
        self.seg = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.fonte = heredoc('thainan-pr-agent', 'receptor.py')
        script = self.seg / 'receptor.py'
        script.write_text(self.fonte, encoding='utf-8')
        spec = importlib.util.spec_from_file_location('receptor', script)
        self.receptor = importlib.util.module_from_spec(spec)
        with patch.dict(os.environ, {'RECEPTOR_SEG': str(self.seg)}):
            spec.loader.exec_module(self.receptor)

    def test_log_partida_nao_expoe_token(self):
        arquivo = self.seg / 'setup-token'
        token = arquivo.read_text()
        self.assertTrue(token)
        self.assertEqual(stat.S_IMODE(arquivo.stat().st_mode), 0o600)
        saida = io.StringIO()
        with redirect_stdout(saida):
            self.receptor.log_partida()
        mensagem = saida.getvalue()
        self.assertTrue(token not in mensagem, 'token completo presente no log')
        self.assertTrue(all(token[i:i + 5] not in mensagem for i in range(len(token) - 4)),
                        'log revela mais de quatro caracteres do token')
        self.assertIn('data/segredos/setup-token (0600)', mensagem)

    def test_print_e_log_nao_usam_token_completo(self):
        roda = heredoc('thainan-pr-agent', 'roda.py')
        for nome, fonte in [('receptor.py', self.fonte), ('roda.py', roda)]:
            for no in ast.walk(ast.parse(fonte)):
                if not (isinstance(no, ast.Call) and isinstance(no.func, ast.Name)
                        and no.func.id in {'print', 'log'}):
                    continue
                permitidos = {id(expr.value) for expr in ast.walk(no)
                              if isinstance(expr, ast.Subscript) and ast.unparse(expr) == 'TOKEN[:4]'}
                for expr in ast.walk(no):
                    if isinstance(expr, ast.Name) and expr.id == 'TOKEN':
                        self.assertIn(id(expr), permitidos, f'{nome}:{no.lineno}')


if __name__ == '__main__':
    unittest.main()
