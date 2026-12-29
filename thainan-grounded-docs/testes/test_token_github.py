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


SCRIPT = Path(__file__).resolve().parents[1] / "preparar.py"
FINE = "github_pat_" + "a" * 40
CLASSICO = "ghp_" + "b" * 36
CAMINHO = "/_github/" + "c" * 64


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

    def postar(self, tokens, st_get, st_post):
        respostas = []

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

        with (patch.object(self.app, "gh_testar", return_value=st_get) as consulta,
              patch.object(self.app, "gh_escreve", return_value=st_post) as sonda,
              patch.object(self.app.secrets, "token_hex", return_value="c" * 64),
              patch.object(self.app.socketserver, "ThreadingTCPServer", side_effect=servidor),
              patch.object(self.app.threading, "Thread"),
              patch.object(threading.Event, "wait"),
              patch.object(self.app.time, "sleep"),
              patch.object(self.app.os, "chown")):
            self.app.receber()
        self.abrir.assert_not_called()
        return respostas, consulta, sonda

    def assert_nada_gravado(self):
        self.assertFalse(self.token.exists())
        self.assertFalse(self.marcador.exists())

    def test_recusa_token_classico_sem_consultar_github(self):
        [(status, texto)], consulta, sonda = self.postar([CLASSICO], 200, 403)
        self.assertEqual(status, 400)
        self.assertIn("fine-grained (github_pat_) só leitura", texto)
        consulta.assert_not_called()
        sonda.assert_not_called()
        self.assert_nada_gravado()

    def test_grava_token_fine_grained_com_get_200_e_post_403(self):
        [(status, texto)], consulta, sonda = self.postar([FINE], 200, 403)
        self.assertEqual(status, 200)
        self.assertIn("leitura ok (200) e sem escrita (403)", texto)
        consulta.assert_called_once_with(FINE)
        sonda.assert_called_once_with(FINE)
        self.assertEqual(self.token.read_text(), FINE)
        self.assertTrue(self.marcador.exists())

    def test_recusa_escrita_ou_sonda_inconclusiva(self):
        for st in (422, 0):
            with self.subTest(st=st):
                [(status, texto)], consulta, sonda = self.postar([FINE], 200, st)
                self.assertEqual(status, 422)
                self.assertIn(f"HTTP {st}", texto)
                consulta.assert_called_once_with(FINE)
                sonda.assert_called_once_with(FINE)
                self.assert_nada_gravado()

    def test_recusa_get_404_sem_sondar_escrita(self):
        [(status, texto)], consulta, sonda = self.postar([FINE], 404, 403)
        self.assertEqual(status, 422)
        self.assertIn("HTTP 404", texto)
        consulta.assert_called_once_with(FINE)
        sonda.assert_not_called()
        self.assert_nada_gravado()

    def test_falhas_da_sonda_contam_no_limite_de_cinco_tentativas(self):
        respostas, consulta, sonda = self.postar([FINE] * 6, 200, 422)
        self.assertEqual([status for status, _ in respostas], [422] * 5 + [404])
        self.assertEqual(consulta.call_count, 5)
        self.assertEqual(sonda.call_count, 5)
        self.assert_nada_gravado()

    def test_sonda_envia_post_bem_formado_e_devolve_codigo_http(self):
        url = "https://api.github.com/repos/teste/repositorio/git/refs"
        self.abrir.side_effect = HTTPError(url, 403, "Forbidden", {}, None)
        self.assertEqual(self.app.gh_escreve(FINE), 403)
        (req,), kwargs = self.abrir.call_args
        self.assertEqual(kwargs, {"timeout": 20})
        self.assertEqual(req.full_url, url)
        self.assertEqual(req.get_method(), "POST")
        self.assertEqual(json.loads(req.data), {"ref": "refs/heads/hark-sonda-sem-efeito", "sha": "0" * 40})
        self.assertEqual({k.lower(): v for k, v in req.header_items()}, {
            "authorization": "Bearer " + FINE,
            "accept": "application/vnd.github+json",
            "x-github-api-version": "2022-11-28",
            "user-agent": "thainan-grounded-docs",
            "content-type": "application/json",
        })
        self.log.assert_not_called()

    def test_erro_de_rede_na_sonda_devolve_zero_e_so_loga_tipo(self):
        self.abrir.side_effect = URLError(FINE)
        self.assertEqual(self.app.gh_escreve(FINE), 0)
        self.log.assert_called_once_with("teste no GitHub falhou na rede:", "URLError")
