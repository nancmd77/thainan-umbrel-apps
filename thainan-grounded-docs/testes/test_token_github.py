import importlib.util
import io
import json
import os
import tempfile
import threading
import unittest
from contextlib import chdir
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.response import addinfourl


SCRIPT = Path(__file__).resolve().parents[1] / "preparar.py"
FINE = "github_pat_" + "a" * 40
CLASSICO = "ghp_" + "b" * 36
CAMINHO = "/_github/" + "c" * 64
REPO = "https://api.github.com/repos/teste/repositorio"
BRANCH = "docs/versao+atual&teste"
CONTEUDO = REPO + "/contents/?ref=docs%2Fversao%2Batual%26teste"
REFS = REPO + "/git/refs"
LEITURAS = (("GET", REPO), ("GET", CONTEUDO))
SEM_ESCRITA = "Resource not accessible by personal access token"
ARQUIVO_FICTICIO = "arquivo-ficticio.md"


def resposta_gh(url, status, dados=None, headers=None):
    corpo = io.BytesIO(dados if isinstance(dados, bytes) else json.dumps(dados).encode())
    if status >= 400:
        return HTTPError(url, status, "erro HTTP fictício", headers or {}, corpo)
    return addinfourl(corpo, headers or {}, url, status)


def leitura_gh():
    return (resposta_gh(REPO, 200, {"default_branch": BRANCH}),
            resposta_gh(CONTEUDO, 200, [{"name": ARQUIVO_FICTICIO}]))


class TokenGitHubTest(unittest.TestCase):
    def setUp(self):
        raiz = Path(self.enterContext(tempfile.TemporaryDirectory()))
        spec = importlib.util.spec_from_file_location("preparar", SCRIPT)
        self.app = importlib.util.module_from_spec(spec)
        with chdir(raiz), patch.dict(os.environ, {"GITHUB_REPO": "teste/repositorio"}, clear=True):
            spec.loader.exec_module(self.app)
        self.app.WEB = str(raiz / "web")
        self.app.GATE = str(raiz / "gate")
        Path(self.app.WEB).mkdir()
        Path(self.app.GATE).mkdir()
        self.token = Path(self.app.WEB) / "github.token"
        self.marcador = Path(self.app.GATE) / "github.recebido"
        self.app.K_GH = str(self.token)
        self.app.GH_RECEBIDO = str(self.marcador)
        self.log = self.enterContext(patch.object(self.app, "log"))
        self.abrir = self.enterContext(patch.object(self.app, "_ABRIR", side_effect=AssertionError("sem rede")))

    def postar(self, tokens, *respostas_gh):
        respostas = []
        self.abrir.reset_mock()
        self.log.reset_mock()
        self.abrir.side_effect = respostas_gh

        def servidor(_endereco, handler):
            for token in tokens:
                corpo = urlencode({"token": token}).encode()
                pedido = handler.__new__(handler)
                pedido.path = CAMINHO
                pedido.headers = {"Content-Length": str(len(corpo))}
                pedido.rfile = io.BytesIO(corpo)
                pedido.responder = Mock()
                pedido.do_POST()
                respostas.append(pedido.responder.call_args.args)
            return Mock()

        with (patch.object(self.app.secrets, "token_hex", side_effect=lambda n: "c" * (2 * n)),
              patch.object(self.app.socketserver, "ThreadingTCPServer", side_effect=servidor),
              patch.object(self.app.threading, "Thread"),
              patch.object(threading.Event, "wait"),
              patch.object(self.app.time, "sleep"),
              patch.object(self.app.os, "chown")):
            self.app.receber()
        return respostas

    def assert_consultas_gh(self, *pedidos):
        self.assertEqual([(c.args[0].get_method(), c.args[0].full_url) for c in self.abrir.call_args_list],
                         list(pedidos))

    def assert_nada_gravado(self):
        self.assertFalse(self.token.exists())
        self.assertFalse(self.marcador.exists())

    def test_recusa_token_classico_sem_consultar_github(self):
        [(status, texto)] = self.postar([CLASSICO])
        self.assertEqual(status, 400)
        self.assertIn("fine-grained (github_pat_) só leitura", texto)
        self.abrir.assert_not_called()
        self.assert_nada_gravado()

    def test_grava_token_fine_grained_com_conteudo_200_e_post_403_de_permissao(self):
        [(status, texto)] = self.postar([FINE], *leitura_gh(), resposta_gh(REFS, 403, {"message": SEM_ESCRITA}))
        self.assertEqual(status, 200)
        self.assertIn("leitura de conteúdo ok e sonda de escrita bloqueada", texto)
        self.assert_consultas_gh(*LEITURAS, ("POST", REFS))
        exibido = texto + str(self.log.call_args_list)
        for material in (FINE, ARQUIVO_FICTICIO, SEM_ESCRITA):
            self.assertFalse(material in exibido)
        self.assertTrue(self.token.read_text() == FINE)
        self.assertTrue(self.marcador.exists())

    def test_recusa_sonda_com_escrita(self):
        for st in (201, 422):
            with self.subTest(st=st):
                [(status, texto)] = self.postar([FINE], *leitura_gh(), resposta_gh(REFS, st))
                self.assertEqual(status, 422)
                self.assertIn("tem escrita em Contents", texto)
                self.log.assert_any_call(f"token recusado: tem escrita em Contents (HTTP {st}); nada gravado; tentativa 1 de 5")
                self.assert_consultas_gh(*LEITURAS, ("POST", REFS))
                self.assert_nada_gravado()

    def test_recusa_rate_limit_e_403_desconhecido(self):
        casos = (
            ("primário", 403, {"X-RateLimit-Remaining": "0"}, {"message": "API rate limit exceeded ..."}),
            ("secundário", 403, {"Retry-After": "60"}, {"message": "You have exceeded a secondary rate limit..."}),
            ("429", 429, {}, {"message": SEM_ESCRITA}),
            ("desconhecido", 403, {}, {"message": "Forbidden"}),
            ("HTML", 403, {}, b"<html>erro</html>"),
            ("vazio", 403, {}, b""),
            ("restantes zero", 403, {"X-RateLimit-Remaining": "0"}, {"message": SEM_ESCRITA}),
            ("retry-after presente", 403, {"Retry-After": "60"}, {"message": SEM_ESCRITA}),
            ("mensagem de rate limit", 403, {}, {"message": SEM_ESCRITA + "; RATE LIMIT"}),
        )
        for caso, st, headers, dados in casos:
            with self.subTest(caso=caso):
                [(status, texto)] = self.postar([FINE], *leitura_gh(), resposta_gh(REFS, st, dados, headers))
                self.assertEqual(status, 422)
                self.assertIn(f"inconclusivo (rate limit ou resposta desconhecida) (HTTP {st}), tente depois", texto)
                self.log.assert_any_call(f"sonda de escrita inconclusiva (rate limit ou resposta desconhecida) (HTTP {st}); nada gravado; tentativa 1 de 5")
                self.assert_consultas_gh(*LEITURAS, ("POST", REFS))
                self.assert_nada_gravado()

    def test_recusa_get_404_sem_sondar_escrita(self):
        [(status, texto)] = self.postar([FINE], resposta_gh(REPO, 404))
        self.assertEqual(status, 422)
        self.assertIn("HTTP 404", texto)
        self.assert_consultas_gh(("GET", REPO))
        self.assert_nada_gravado()

    def test_recusa_metadados_sem_branch_padrao(self):
        for dados in ({}, {"default_branch": ""}, {"default_branch": []}, b"nao-json"):
            [(status, texto)] = self.postar([FINE], resposta_gh(REPO, 200, dados))
            self.assertEqual(status, 422)
            self.assertIn("token sem leitura de conteúdo", texto)
            self.assert_consultas_gh(("GET", REPO))
            self.assert_nada_gravado()

    def test_recusa_conteudo_sem_200_com_lista_nao_vazia(self):
        itens = [{"name": ARQUIVO_FICTICIO}]
        for caso, st, dados in (("403", 403, itens), ("404", 404, itens), ("vazio", 200, []),
                                ("objeto", 200, {"items": itens}), ("não JSON", 200, b"nao-json")):
            with self.subTest(caso=caso):
                [(status, texto)] = self.postar([FINE], resposta_gh(REPO, 200, {"default_branch": BRANCH}),
                                                resposta_gh(CONTEUDO, st, dados))
                self.assertEqual(status, 422)
                self.assertIn("token sem leitura de conteúdo", texto)
                self.assert_consultas_gh(*LEITURAS)
                self.assert_nada_gravado()

    def test_recusa_leitura_inconclusiva_sem_sondar_escrita(self):
        casos = (
            ("rede", 0, URLError(FINE)),
            ("429", 429, resposta_gh(CONTEUDO, 429, {"message": ARQUIVO_FICTICIO})),
            ("restantes zero", 403, resposta_gh(CONTEUDO, 403, {"message": ARQUIVO_FICTICIO},
                                                {"X-RateLimit-Remaining": "0"})),
            ("retry-after presente", 403, resposta_gh(CONTEUDO, 403, {"message": ARQUIVO_FICTICIO},
                                                      {"Retry-After": "60"})),
            ("mensagem de rate limit", 403, resposta_gh(CONTEUDO, 403, {"message": "RATE LIMIT: " + ARQUIVO_FICTICIO})),
        )
        for caso, st, conteudo in casos:
            with self.subTest(caso=caso):
                [(status, texto)] = self.postar([FINE], resposta_gh(REPO, 200, {"default_branch": BRANCH}), conteudo)
                self.assertEqual(status, 422)
                self.assertIn(f"teste de leitura inconclusivo (rede ou rate limit) (HTTP {st}), tente depois", texto)
                self.log.assert_any_call(f"leitura de conteúdo inconclusiva (HTTP {st}); nada gravado; tentativa 1 de 5")
                exibido = texto + str(self.log.call_args_list)
                self.assertFalse(FINE in exibido or ARQUIVO_FICTICIO in exibido)
                self.assert_consultas_gh(*LEITURAS)
                self.assert_nada_gravado()

    def test_falhas_da_sonda_contam_no_limite_de_cinco_tentativas(self):
        github = [r for _ in range(5) for r in (*leitura_gh(), resposta_gh(REFS, 429))]
        respostas = self.postar([FINE] * 6, *github)
        self.assertEqual([status for status, _ in respostas], [422] * 5 + [404])
        self.assert_consultas_gh(*(*LEITURAS, ("POST", REFS)) * 5)
        self.assert_nada_gravado()

    def test_sonda_envia_post_bem_formado_e_reconhece_frase_sem_distinguir_caixa(self):
        self.abrir.side_effect = [resposta_gh(REFS, 403, {"message": SEM_ESCRITA.upper() + "."}) for _ in range(2)]
        for _ in range(2):
            self.assertEqual(self.app.gh_escreve(FINE), ("sem_escrita", 403))
        self.assert_consultas_gh(("POST", REFS), ("POST", REFS))
        refs = []
        for (req,), kwargs in self.abrir.call_args_list:
            self.assertEqual(kwargs, {"timeout": 20})
            corpo = json.loads(req.data)
            self.assertEqual(set(corpo), {"ref", "sha"})
            self.assertRegex(corpo["ref"], r"^refs/heads/hark-sonda-sem-efeito-[0-9a-f]{16}$")
            self.assertEqual(corpo["sha"], "0" * 40)
            refs.append(corpo["ref"])
            headers = {k.lower(): v for k, v in req.header_items()}
            self.assertTrue(headers.pop("authorization", None) == "Bearer " + FINE)
            self.assertEqual(headers, {
                "accept": "application/vnd.github+json",
                "x-github-api-version": "2022-11-28",
                "user-agent": "thainan-grounded-docs",
                "content-type": "application/json",
            })
        self.assertNotEqual(*refs)
        self.log.assert_not_called()

    def test_erro_de_rede_na_sonda_recusa_e_so_loga_tipo_do_erro(self):
        [(status, texto)] = self.postar([FINE], *leitura_gh(), URLError(FINE))
        self.assertEqual(status, 422)
        self.assertIn("inconclusivo (HTTP 0), tente depois", texto)
        self.log.assert_any_call("teste no GitHub falhou na rede:", "URLError")
        self.assertFalse(FINE in texto or FINE in str(self.log.call_args_list))
        self.assert_nada_gravado()
