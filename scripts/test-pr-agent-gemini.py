"""Testa os heredocs dos apps com PyYAML, sem Docker e sem rede."""

import ast
from contextlib import redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import yaml


ROOT = Path(__file__).resolve().parents[1]
GEMINI = 'thainan-gemini-proxy'


def servicos(app):
    return yaml.safe_load((ROOT / app / 'docker-compose.yml').read_text())['services']


def heredoc(app, nome):
    init = servicos(app)['init']['command'][0].replace('$$', '$')
    padrao = rf"^cat > \S*/{re.escape(nome)}(?:\.tmp)? <<'(\w+)'\n(.*?)^\1$"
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

    def test_state_de_uso_unico(self):
        estados = self.receptor.Estados(600)
        st = estados.novo(0)
        self.assertFalse(estados.consumir('desconhecido', 1))
        self.assertTrue(estados.consumir(st, 1))
        self.assertFalse(estados.consumir(st, 1))

    def test_consumo_remove_vencidos(self):
        estados = self.receptor.Estados(600)
        vencido = estados.novo(0)
        outro = estados.novo(0)
        valido = estados.novo(2)
        self.assertFalse(estados.consumir(vencido, 601))
        self.assertNotIn(vencido, estados.pendentes)
        self.assertNotIn(outro, estados.pendentes)
        self.assertTrue(estados.consumir(valido, 601))

    def test_criacao_limpa_vencidos_e_limita_pendencias(self):
        estados = self.receptor.Estados(600)
        vencido = estados.novo(0)
        primeiro = estados.novo(600)
        self.assertNotIn(vencido, estados.pendentes)
        outros = [estados.novo(601 + i) for i in range(20)]
        self.assertEqual(list(estados.pendentes), outros)
        self.assertFalse(estados.consumir(primeiro, 621))

    def test_ttl_configuravel_e_limitado(self):
        for valor, esperado in [('inválido', 600), ('7.5', 600), ('-1', 60), ('3601', 3600), ('120', 120)]:
            with self.subTest(valor=valor), patch.dict(os.environ, {
                'RECEPTOR_SEG': str(self.seg), 'SETUP_STATE_TTL': valor,
            }):
                self.receptor.__spec__.loader.exec_module(self.receptor)
                self.assertEqual(self.receptor.estados.ttl, esperado)
        self.assertEqual(self.receptor.ttl_state(None), 600)

    def test_compara_todos_os_states_mesmo_apos_acerto(self):
        estados = self.receptor.Estados(600)
        pendentes = [estados.novo(i) for i in range(3)]
        hmac = self.receptor.hmac
        with patch.object(hmac, 'compare_digest', wraps=hmac.compare_digest) as comparar:
            self.assertTrue(estados.consumir(pendentes[0], 3))
        self.assertEqual([chamada.args for chamada in comparar.call_args_list],
                         [(pendentes[0].encode(), st.encode()) for st in pendentes])

    def test_callback_reutilizado_retorna_400_sem_eco(self):
        receptor = self.receptor
        st = receptor.estados.novo(0)
        self.assertTrue(receptor.estados.consumir(st, 1))
        handler = receptor.H.__new__(receptor.H)
        handler.path = f'/setup/callback?state={st}&code=codigo-ficticio'
        handler.manda = Mock()
        with patch.object(receptor, 'app_publico', return_value={'id': 1}):
            handler.do_GET()
        codigo, corpo = handler.manda.call_args.args
        self.assertEqual(codigo, 400)
        self.assertTrue(st.encode() not in corpo and b'codigo-ficticio' not in corpo,
                        'resposta ecoa parâmetros do callback')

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


class GeminiTest(unittest.TestCase):
    CHAVE = 'chave-ficticia-do-pacote'
    VERSAO = servicos(GEMINI)['web']['environment']['VERSAO_PACOTE']

    def setUp(self):
        pasta = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.script = pasta / 'mescla_config.py'
        self.script.write_text(heredoc(GEMINI, self.script.name), encoding='utf-8')
        self.padrao = pasta / 'padrao.json'
        self.padrao.write_text(heredoc(GEMINI, self.padrao.name), encoding='utf-8')
        self.chave = pasta / 'api-key'
        self.chave.write_text(self.CHAVE, encoding='utf-8')
        self.config = pasta / 'config.json'
        self.versao = pasta / '.versao-pacote'
        self.registro = pasta / '.padrao-aplicado.json'

    def mescla(self, versao=VERSAO, codigo=0):
        r = subprocess.run(['python3', self.script, self.config, self.padrao, self.chave],
                           text=True, capture_output=True, timeout=10,
                           env={**os.environ, 'VERSAO_PACOTE': versao})
        self.assertTrue(self.CHAVE not in r.stdout + r.stderr, 'saída expõe a chave do pacote')
        self.assertEqual(r.returncode, codigo)
        return r

    def ler(self, arquivo=None):
        return json.loads((arquivo or self.config).read_bytes())

    def escrever(self, dados, arquivo=None):
        (arquivo or self.config).write_text(json.dumps(dados), encoding='utf-8')

    def test_cria_config_e_metadados_privados(self):
        self.mescla()
        padrao = self.ler(self.padrao)
        self.assertNotIn('api_keys', padrao)
        self.assertEqual(self.ler(), {**padrao, 'api_keys': [self.CHAVE]})
        self.assertEqual(self.ler(self.registro), padrao)
        self.assertEqual(self.versao.read_text().strip(), self.VERSAO)
        for arquivo in (self.config, self.registro, self.versao):
            self.assertEqual(stat.S_IMODE(arquivo.stat().st_mode), 0o600)
        manifesto = yaml.safe_load((ROOT / GEMINI / 'umbrel-app.yml').read_text())
        self.assertEqual(manifesto['version'], self.VERSAO)

    def test_mesma_versao_nao_regrava_config(self):
        self.mescla()
        self.escrever({**self.ler(), 'max_concurrent_generations': 5})
        antes = self.config.read_bytes()
        inode = self.config.stat().st_ino
        self.mescla()
        self.assertEqual(self.config.read_bytes(), antes)
        self.assertEqual(self.config.stat().st_ino, inode)

    def test_nova_versao_atualiza_padroes_preservando_edicoes(self):
        self.mescla()
        self.escrever({**self.ler(), 'max_concurrent_generations': 5, 'extra_do_usuario': 'preservar'})
        novo = {**self.ler(self.padrao), 'max_concurrent_generations': 3, 'request_timeout': 300, 'nova': True}
        self.escrever(novo, self.padrao)
        self.mescla('versao-nova')
        esperado = {**novo, 'max_concurrent_generations': 5, 'extra_do_usuario': 'preservar',
                    'api_keys': [self.CHAVE]}
        self.assertEqual(self.ler(), esperado)
        self.assertEqual(self.ler(self.registro), novo)

    def test_instalacao_antiga_sem_registro_so_completa(self):
        atual = {'max_concurrent_generations': 6, 'default_model': 'modelo-local', 'extra': 123,
                 'api_keys': [self.CHAVE, 'outra-chave-ficticia']}
        self.escrever(atual)
        self.mescla()
        self.assertEqual(self.ler(), {**self.ler(self.padrao), **atual})

    def test_inclui_chave_do_pacote_sem_remover_as_do_usuario(self):
        self.mescla()
        chaves = ['chave-ficticia-local-1', 'chave-ficticia-local-2']
        self.escrever({**self.ler(), 'api_keys': chaves})
        self.mescla('versao-nova')
        self.assertEqual(self.ler()['api_keys'], [*chaves, self.CHAVE])

    def test_config_corrompida_nao_e_sobrescrita(self):
        self.mescla()
        corrompida = ('{"api_keys": ["' + self.CHAVE + '"').encode()
        self.config.write_bytes(corrompida)
        antes = self.versao.read_bytes(), self.registro.read_bytes()
        r = self.mescla('versao-nova')
        self.assertIn('JSONDecodeError', r.stderr)
        self.assertEqual(self.config.read_bytes(), corrompida)
        self.assertEqual((self.versao.read_bytes(), self.registro.read_bytes()), antes)

    def test_falha_sem_config_impede_partida(self):
        self.padrao.unlink()
        r = self.mescla(codigo=1)
        self.assertIn('config.json indisponível', r.stderr)
        self.assertFalse(self.config.exists())

    def test_falha_ao_publicar_config_restaura_metadados(self):
        self.mescla()
        self.escrever({**self.ler(self.padrao), 'nova': True}, self.padrao)
        arquivos = (self.config, self.versao, self.registro)
        antes = [arquivo.read_bytes() for arquivo in arquivos]
        spec = importlib.util.spec_from_file_location('mescla_config', self.script)
        mescla = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mescla)
        replace = os.replace

        def falhar_config(origem, destino):
            if destino == self.config:
                raise PermissionError
            return replace(origem, destino)

        with patch('os.replace', side_effect=falhar_config), self.assertRaises(PermissionError):
            mescla.mesclar(self.config, self.padrao, self.chave, b'versao-nova\n')
        self.assertEqual([arquivo.read_bytes() for arquivo in arquivos], antes)


if __name__ == '__main__':
    unittest.main()
