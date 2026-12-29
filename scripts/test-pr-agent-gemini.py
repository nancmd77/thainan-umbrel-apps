"""Testa os heredocs dos apps com PyYAML, sem Docker e sem rede."""

import ast
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import runpy
import stat
import subprocess
import tempfile
import threading
import time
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
        self.script = self.seg / 'receptor.py'
        self.script.write_text(self.fonte, encoding='utf-8')
        spec = importlib.util.spec_from_file_location('receptor', self.script)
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
        self.assertFalse(vencido in estados.pendentes)
        self.assertFalse(outro in estados.pendentes)
        self.assertTrue(estados.consumir(valido, 601))

    def test_criacao_limpa_vencidos_e_limita_pendencias(self):
        estados = self.receptor.Estados(600)
        vencido = estados.novo(0)
        primeiro = estados.novo(600)
        self.assertFalse(vencido in estados.pendentes)
        outros = [estados.novo(601 + i) for i in range(20)]
        self.assertTrue(list(estados.pendentes) == outros)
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
        self.assertTrue([chamada.args for chamada in comparar.call_args_list] ==
                        [(pendentes[0].encode(), st.encode()) for st in pendentes])

    def test_callback_reutilizado_retorna_400_sem_eco(self):
        receptor = self.receptor
        st = receptor.estados.novo(0)
        self.assertTrue(receptor.estados.consumir(st, 1))
        handler = receptor.H.__new__(receptor.H)
        handler.path = f'/setup/callback?state={st}&code=codigo-ficticio'
        handler.manda = Mock()
        Path(receptor.APPJ).write_text('{"id":1}', encoding='utf-8')
        handler.do_GET()
        codigo, corpo = handler.manda.call_args.args
        self.assertEqual(codigo, 400)
        self.assertTrue(st.encode() not in corpo and b'codigo-ficticio' not in corpo,
                        'resposta ecoa parâmetros do callback')

    def test_callbacks_concorrentes_publicam_um_unico_app(self):
        receptor = self.receptor
        app = Path(receptor.APPJ)
        antes = set(self.seg.iterdir())
        states = [receptor.estados.novo(0), receptor.estados.novo(0)]
        barreira = threading.Barrier(2, timeout=5)
        conversoes = []

        def converter(code):
            registro = {'id': int(code), 'pem': 'pem-ficticio', 'webhook_secret': 'segredo-ficticio'}
            conversoes.append(registro)
            time.sleep(0.3)
            return registro

        def callback(indice):
            barreira.wait()
            status, titulo, _ = receptor.processar_callback(states[indice], str(indice + 1), 1, converter)
            return status, titulo

        with redirect_stdout(io.StringIO()), ThreadPoolExecutor(max_workers=2) as executor:
            respostas = list(executor.map(callback, range(2)))
        self.assertCountEqual(respostas, [(200, 'GitHub App criado'), (200, 'GitHub App já criado')])
        self.assertEqual(len(conversoes), 1)
        registro = json.loads(app.read_bytes())
        self.assertTrue(all(registro.get(k) == v for k, v in conversoes[0].items()), 'registro diferente da conversão')
        self.assertEqual(stat.S_IMODE(app.stat().st_mode), 0o600)
        self.assertEqual(set(self.seg.iterdir()), antes | {app})

    def test_callback_nao_sobrescreve_app_criado_por_fora(self):
        receptor = self.receptor
        app = Path(receptor.APPJ)
        antes = set(self.seg.iterdir())
        original = b'{ "id": 42 }\n'

        def converter(_):
            app.write_bytes(original)
            return {'id': 1, 'pem': 'pem-ficticio', 'webhook_secret': 'segredo-ficticio'}

        st = receptor.estados.novo(0)
        status, titulo, _ = receptor.processar_callback(st, 'codigo-ficticio', 1, converter)
        self.assertEqual((status, titulo), (200, 'GitHub App já criado'))
        self.assertTrue(app.read_bytes() == original)
        self.assertEqual(set(self.seg.iterdir()), antes | {app})

    def test_callback_rejeita_parametros_malformados_antes_de_consumir_state(self):
        receptor = self.receptor
        st = receptor.estados.novo(0)
        converter = Mock()
        casos = [(st, 'x' * 65), (st, ''), (st, 'codigo!invalido'), (st, 'códigoinválido'),
                 ('x' * 65, 'codigo-ficticio'), ('', 'codigo-ficticio')]
        with patch.object(receptor.estados, 'consumir') as consumir:
            for indice, (state, code) in enumerate(casos):
                with self.subTest(caso=indice):
                    status, titulo, corpo = receptor.processar_callback(state, code, 1, converter)
                    self.assertEqual(status, 400)
                    self.assertTrue(all(valor not in titulo + corpo for valor in (state, code) if valor),
                                    'resposta ecoa parâmetros do callback')
            consumir.assert_not_called()
        converter.assert_not_called()

    def test_callback_rejeita_state_invalido_sem_converter(self):
        receptor = self.receptor
        converter = Mock()
        state, code = 'state-ficticio', 'codigo-ficticio'
        status, titulo, corpo = receptor.processar_callback(state, code, 1, converter)
        self.assertEqual(status, 400)
        self.assertTrue(all(valor not in titulo + corpo for valor in (state, code)),
                        'resposta ecoa parâmetros do callback')
        converter.assert_not_called()

    def carregar_sem_expor_token(self):
        saida = io.StringIO()
        with redirect_stdout(saida):
            token = self.receptor.carregar_token(self.receptor.TOKF)
        self.assertTrue(token not in saida.getvalue(), 'regeneração expõe o token')
        return token

    def status_setup(self, sufixo):
        handler = self.receptor.H.__new__(self.receptor.H)
        handler.path = '/setup' + sufixo
        handler.manda = Mock()
        handler.do_GET()
        return handler.manda.call_args.args[0]

    def test_regenera_token_vazio_espacos_truncado_ou_invalido(self):
        arquivo = Path(self.receptor.TOKF)
        for indice, conteudo in enumerate(('', ' \n\t', 'curto', '!' * 32)):
            with self.subTest(caso=indice):
                arquivo.write_text(conteudo, encoding='utf-8')
                token = self.carregar_sem_expor_token()
                self.assertTrue(self.receptor.token_valido(token))
                self.assertEqual(stat.S_IMODE(arquivo.stat().st_mode), 0o600)
                self.receptor.TOKEN = token
                self.assertEqual(self.status_setup(''), 403)
                self.assertEqual(self.status_setup('?t='), 403)

    def test_token_ignora_temporario_interrompido(self):
        arquivo = Path(self.receptor.TOKF)
        resto = self.seg / '.setup-token.interrompido'
        resto.write_text('parcial', encoding='utf-8')
        for destino_vazio in (False, True):
            with self.subTest(destino_vazio=destino_vazio):
                if destino_vazio:
                    arquivo.write_bytes(b'')
                token = self.carregar_sem_expor_token()
                self.assertTrue(self.receptor.token_valido(token))
                self.assertEqual(stat.S_IMODE(arquivo.stat().st_mode), 0o600)
                self.assertEqual(list(self.seg.glob('.setup-token.*')), [resto])

    def test_token_valido_existente_preservado_byte_a_byte(self):
        arquivo = Path(self.receptor.TOKF)
        token = 'A_-1' * 8
        conteudo = f' {token}\n'.encode()
        arquivo.write_bytes(conteudo)
        self.assertTrue(self.carregar_sem_expor_token() == token)
        self.assertTrue(arquivo.read_bytes() == conteudo)

    def test_token_confere_rejeita_vazios_e_usa_compare_digest(self):
        receptor = self.receptor
        token = 'A_-1' * 8
        for recebido, esperado in (('', ''), ('', token), (token, ''), (None, token),
                                   (token, None), (token, 'curto')):
            self.assertFalse(receptor.token_confere(recebido, esperado))
        with patch.object(receptor.hmac, 'compare_digest', wraps=receptor.hmac.compare_digest) as comparar:
            self.assertTrue(receptor.token_confere(token, token))
            self.assertFalse(receptor.token_confere(token[:-1], token))
        self.assertTrue([chamada.args for chamada in comparar.call_args_list] ==
                        [(token.encode(), token.encode()), (token[:-1].encode(), token.encode())])

    def test_setup_recusa_token_ausente_ou_vazio_mesmo_com_app(self):
        for existe in (False, True):
            with self.subTest(existe=existe):
                if existe:
                    Path(self.receptor.APPJ).write_text('{"id":1}', encoding='utf-8')
                for token in ('', 'A_-1' * 8):
                    self.receptor.TOKEN = token
                    self.assertEqual(self.status_setup(''), 403)
                    self.assertEqual(self.status_setup('?t='), 403)

    def test_token_invalido_apos_publicacao_impede_servidor(self):
        with (patch.dict(os.environ, {'RECEPTOR_SEG': str(self.seg)}),
              patch('os.replace'), patch('http.server.ThreadingHTTPServer') as servidor,
              self.assertRaises(SystemExit) as erro):
            runpy.run_path(str(self.script), run_name='__main__')
        self.assertTrue(erro.exception.code)
        servidor.assert_not_called()

    def test_log_partida_nao_expoe_token(self):
        arquivo = self.seg / 'setup-token'
        token = self.carregar_sem_expor_token()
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
    CHAVE_NOVA = 'chave-ficticia-nova-do-pacote'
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
        self.assertTrue(all(chave not in r.stdout + r.stderr for chave in (self.CHAVE, self.CHAVE_NOVA)),
                        'saída expõe a chave do pacote')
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
        self.assertTrue(self.ler() == {**padrao, 'api_keys': [self.CHAVE]})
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
        self.assertTrue(self.config.read_bytes() == antes)
        self.assertEqual(self.config.stat().st_ino, inode)

    def test_mesma_versao_acrescenta_chave_nova_sem_alterar_metadados(self):
        self.mescla()
        chaves = ['chave-ficticia-do-usuario', self.CHAVE]
        atual = {**self.ler(), 'max_concurrent_generations': 5, 'extra_do_usuario': 'preservar', 'api_keys': chaves}
        self.escrever(atual)
        metadados = (self.versao, self.registro)
        antes = [(arquivo.read_bytes(), arquivo.stat().st_ino) for arquivo in metadados]
        self.chave.write_text(self.CHAVE_NOVA, encoding='utf-8')
        self.mescla()
        self.assertTrue(self.ler() == {**atual, 'api_keys': [*chaves, self.CHAVE_NOVA]})
        self.assertEqual(stat.S_IMODE(self.config.stat().st_mode), 0o600)
        self.assertTrue([(arquivo.read_bytes(), arquivo.stat().st_ino) for arquivo in metadados] == antes)

    def test_mesma_versao_cria_api_keys_ausente_sem_alterar_metadados(self):
        self.mescla()
        atual = {**self.ler(), 'max_concurrent_generations': 5, 'extra_do_usuario': 'preservar'}
        del atual['api_keys']
        self.escrever(atual)
        metadados = (self.versao, self.registro)
        antes = [(arquivo.read_bytes(), arquivo.stat().st_ino) for arquivo in metadados]
        inode_config = self.config.stat().st_ino
        self.mescla()  # Também verifica que a saída não contém a chave.
        self.assertTrue(self.ler() == {**atual, 'api_keys': [self.CHAVE]})
        self.assertNotEqual(self.config.stat().st_ino, inode_config)
        self.assertEqual(stat.S_IMODE(self.config.stat().st_mode), 0o600)
        self.assertTrue([(arquivo.read_bytes(), arquivo.stat().st_ino) for arquivo in metadados] == antes)

    def test_mesma_versao_mantem_config_corrompida_ou_com_api_keys_invalidas(self):
        self.mescla()
        casos = [(f'{{"api_keys": ["{self.CHAVE}"'.encode(), 'JSONDecodeError'),
                 (b'{"api_keys": null}', 'ValueError'), (b'{"api_keys": [123]}', 'ValueError'),
                 (json.dumps({'api_keys': self.CHAVE}).encode(), 'ValueError')]
        arquivos = (self.config, self.versao, self.registro)
        for indice, (conteudo, erro) in enumerate(casos):
            with self.subTest(caso=indice):
                self.config.write_bytes(conteudo)
                antes = [arquivo.read_bytes() for arquivo in arquivos]
                self.assertIn(erro, self.mescla().stderr)
                self.assertTrue([arquivo.read_bytes() for arquivo in arquivos] == antes)

    def test_nova_versao_atualiza_padroes_preservando_edicoes(self):
        self.mescla()
        self.escrever({**self.ler(), 'max_concurrent_generations': 5, 'extra_do_usuario': 'preservar'})
        novo = {**self.ler(self.padrao), 'max_concurrent_generations': 3, 'request_timeout': 300, 'nova': True}
        self.escrever(novo, self.padrao)
        self.mescla('versao-nova')
        esperado = {**novo, 'max_concurrent_generations': 5, 'extra_do_usuario': 'preservar',
                    'api_keys': [self.CHAVE]}
        self.assertTrue(self.ler() == esperado)
        self.assertEqual(self.ler(self.registro), novo)

    def test_instalacao_antiga_sem_registro_so_completa(self):
        atual = {'max_concurrent_generations': 6, 'default_model': 'modelo-local', 'extra': 123,
                 'api_keys': [self.CHAVE, 'outra-chave-ficticia']}
        self.escrever(atual)
        self.mescla()
        self.assertTrue(self.ler() == {**self.ler(self.padrao), **atual})

    def test_inclui_chave_do_pacote_sem_remover_as_do_usuario(self):
        self.mescla()
        chaves = ['chave-ficticia-local-1', 'chave-ficticia-local-2']
        self.escrever({**self.ler(), 'api_keys': chaves})
        self.mescla('versao-nova')
        self.assertTrue(self.ler()['api_keys'] == [*chaves, self.CHAVE])

    def test_config_corrompida_nao_e_sobrescrita(self):
        self.mescla()
        corrompida = ('{"api_keys": ["' + self.CHAVE + '"').encode()
        self.config.write_bytes(corrompida)
        antes = self.versao.read_bytes(), self.registro.read_bytes()
        r = self.mescla('versao-nova')
        self.assertIn('JSONDecodeError', r.stderr)
        self.assertTrue(self.config.read_bytes() == corrompida)
        self.assertEqual((self.versao.read_bytes(), self.registro.read_bytes()), antes)

    def test_falha_sem_config_impede_partida(self):
        self.padrao.unlink()
        r = self.mescla(codigo=1)
        self.assertIn('config.json indisponível', r.stderr)
        self.assertFalse(self.config.exists())

    def test_mescla_retomavel_apos_interrupcao_em_cada_publicacao(self):
        class Morte(BaseException):
            pass

        self.mescla('versao-antiga')
        atual = {**self.ler(), 'max_concurrent_generations': 5, 'extra_do_usuario': 'preservar'}
        self.escrever(atual)
        novo = {**self.ler(self.padrao), 'max_concurrent_generations': 3, 'request_timeout': 300, 'nova': True}
        self.escrever(novo, self.padrao)
        self.chave.write_text(self.CHAVE_NOVA, encoding='utf-8')
        arquivos = (self.config, self.registro, self.versao)
        antes = [arquivo.read_bytes() for arquivo in arquivos]
        spec = importlib.util.spec_from_file_location('mescla_config', self.script)
        mescla = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mescla)
        args = (self.config, self.padrao, self.chave, b'versao-nova\n')
        mescla.mesclar(*args)
        limpo = [arquivo.read_bytes() for arquivo in arquivos]
        self.assertTrue(self.ler() == {**novo, 'max_concurrent_generations': 5, 'extra_do_usuario': 'preservar',
                                       'api_keys': [self.CHAVE, self.CHAVE_NOVA]})
        replace = os.replace

        for etapa in (1, 2, 3):
            with self.subTest(publicacao=etapa):
                for arquivo, conteudo in zip(arquivos, antes):
                    arquivo.write_bytes(conteudo)
                destinos = []

                def interromper(origem, destino):
                    destinos.append(destino)
                    if len(destinos) == etapa:
                        raise Morte
                    return replace(origem, destino)

                with patch('os.replace', side_effect=interromper), self.assertRaises(Morte):
                    mescla.mesclar(*args)
                self.assertEqual(destinos, list(arquivos[:etapa]))
                self.assertEqual(self.versao.read_bytes(), b'versao-antiga\n')
                self.assertTrue([arquivo.read_bytes() for arquivo in arquivos] == limpo[:etapa - 1] + antes[etapa - 1:])
                self.assertFalse(list(self.config.parent.glob('.mescla.*.tmp')))
                resto = self.config.with_name('.mescla.interrompido.tmp')
                resto.write_bytes(b'{incompleto')  # sobra que um kill real poderia deixar
                mescla.mesclar(*args)
                self.assertTrue([arquivo.read_bytes() for arquivo in arquivos] == limpo)
                self.assertEqual(list(self.config.parent.glob('.mescla.*.tmp')), [resto])
                resto.unlink()


if __name__ == '__main__':
    unittest.main()
