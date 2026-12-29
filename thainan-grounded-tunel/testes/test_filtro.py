#!/usr/bin/env python3
"""Do diretório do app: python3 testes/test_filtro.py iniciar.py
Ou: INICIAR=iniciar.py python3 testes/test_filtro.py
Só usa 127.0.0.1, com portas efêmeras e dados fictícios.
"""
import contextlib
import http.client
import http.server
import importlib.util
import io
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch


INICIAR = Path(os.environ.get("INICIAR", Path(__file__).resolve().parents[1] / "iniciar.py"))
MARCADOR = "SEGREDO-123"  # dado fictício, não deve aparecer no log


def rpc(metodo, **campos):
    return {"jsonrpc": "2.0", "method": metodo, **campos}


class Upstream(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        bruto = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.vistos.append(bruto)
        pedido = json.loads(bruto)
        status, tipo, corpo = 202, "application/json", b""
        if "id" in pedido:
            resultado = {}
            if pedido["method"] == "tools/list":
                resultado["tools"] = [{"name": "remove_docs"}, {"name": "search_docs"}]
            status = 200
            corpo = json.dumps({"jsonrpc": "2.0", "id": pedido["id"], "result": resultado}).encode()
        if pedido.get("params") == {"simular_erro": True}:
            status, tipo, corpo = 503, "text/plain", MARCADOR.encode()
        self.send_response(status)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(corpo)))
        self.end_headers()
        self.wfile.write(corpo)


class BaseFiltro(unittest.TestCase):
    @classmethod
    def subir(cls, servidor):
        cls.addClassCleanup(servidor.server_close)
        thread = threading.Thread(target=servidor.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()
        cls.addClassCleanup(thread.join)
        cls.addClassCleanup(servidor.shutdown)
        return servidor

    @classmethod
    def setUpClass(cls):
        upstream = cls.subir(http.server.ThreadingHTTPServer(("127.0.0.1", 0), Upstream))
        cls.vistos = upstream.vistos = []
        dados = tempfile.TemporaryDirectory()
        cls.addClassCleanup(dados.cleanup)
        segredos = Path(dados.name, "secrets")
        segredos.mkdir()
        (segredos / "gate.token").write_text("ficticio", encoding="utf-8")
        ambiente = {
            "TC_VERSION": "0", "TC_ZIP_SHA256": "0", "TUNNEL_ID": "teste",
            "UPSTREAM_URL": f"http://127.0.0.1:{upstream.server_port}/mcp", "UPSTREAM_HOST": "",
            "FILTRO_PORTA": "0", "DATA_DIR": dados.name, "FERRAMENTAS": "search_docs",
        }
        spec = importlib.util.spec_from_file_location("iniciar_teste", INICIAR)
        iniciar = importlib.util.module_from_spec(spec)
        with patch.dict(os.environ, ambiente):
            spec.loader.exec_module(iniciar)
        cls.filtro = cls.subir(iniciar.Servidor(("127.0.0.1", 0), iniciar.Filtro))

    def setUp(self):
        self.vistos.clear()

    def conectar(self):
        return socket.create_connection(("127.0.0.1", self.filtro.server_port), timeout=3)

    def ler_resposta(self, conexao):
        with http.client.HTTPResponse(conexao) as resposta:
            resposta.begin()
            tamanho = int(resposta.headers["Content-Length"])
            corpo = resposta.read()
            self.assertEqual(len(corpo), tamanho)
            return resposta.status, resposta.headers, corpo

    def enviar(self, corpo, cabecalhos, caminho=b"/mcp"):
        with self.conectar() as conexao:
            conexao.sendall(b"POST " + caminho + b" HTTP/1.1\r\nHost: localhost\r\n"
                            b"Content-Type: application/json\r\nConnection: close\r\n"
                            + cabecalhos + b"\r\n" + corpo)
            conexao.shutdown(socket.SHUT_WR)
            return self.ler_resposta(conexao)

    def post(self, pedido, extras=b"", caminho=b"/mcp"):
        corpo = pedido if isinstance(pedido, bytes) else json.dumps(pedido).encode()
        return self.enviar(corpo, b"Content-Length: %d\r\n" % len(corpo) + extras, caminho)

    def assertErro(self, resposta, status, codigo):
        recebido, cabecalhos, corpo = resposta
        self.assertEqual(recebido, status)
        self.assertEqual(cabecalhos["Content-Type"], "application/json")
        envelope = json.loads(corpo)
        self.assertEqual(envelope["jsonrpc"], "2.0")
        self.assertEqual(envelope["error"]["code"], codigo)
        return envelope["error"]

    def assertVistos(self, *pedidos):
        self.assertEqual([json.loads(bruto) for bruto in self.vistos], list(pedidos))


class TestFiltro(BaseFiltro):
    def test_json_invalido_sem_dados_livres_no_log(self):
        log = io.StringIO()
        with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
            resposta = self.post(b'{"senha":"SEGREDO-123" quebrado',
                                 b"Authorization: Bearer ficticio\r\nX-SEGREDO-123: ficticio\r\n",
                                 b"/mcp?SEGREDO-123")
        self.assertErro(resposta, 400, -32700)
        self.assertNotIn(MARCADOR, log.getvalue())
        self.assertNotIn("authorization", log.getvalue().lower())
        self.assertIn(f"resposta: {len(resposta[2])} bytes", log.getvalue())
        self.assertVistos()

    def test_erro_upstream_sem_corpo_no_log(self):
        pedido = rpc("ping", id=1, params={"simular_erro": True})
        log = io.StringIO()
        with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
            status, _, corpo = self.post(pedido)
        self.assertEqual((status, corpo), (503, MARCADOR.encode()))
        self.assertNotIn(MARCADOR, log.getvalue())
        self.assertIn(f"resposta: {len(corpo)} bytes", log.getvalue())
        self.assertVistos(pedido)

    def test_tools_call_com_params_lista(self):
        self.assertErro(self.post(rpc("tools/call", id=1, params=["search_docs"])), 200, -32602)
        self.assertVistos()

    def test_metodos_e_ferramenta_nao_liberados(self):
        for pedido in (rpc("tools/call", id=1, params={"name": "remove_docs"}),
                       rpc("resources/read", id=2, params={"uri": "docs://jobs"}),
                       rpc("prompts/get", id=3, params={"name": "exemplo"})):
            with self.subTest(metodo=pedido["method"]):
                self.assertErro(self.post(pedido), 200, -32601)
                self.assertVistos()

    def test_ping_e_initialize(self):
        ping = rpc("ping", id="ping")
        initialize = rpc("initialize", id=1, params={"protocolVersion": "2025-06-18"})
        for pedido in (ping, initialize):
            with self.subTest(metodo=pedido["method"]):
                status, _, corpo = self.post(pedido)
                self.assertEqual(status, 200)
                self.assertEqual(json.loads(corpo)["id"], pedido["id"])
        self.assertVistos(ping, initialize)

    def test_tools_list_filtra_ferramentas(self):
        pedido = rpc("tools/list", id=1)
        status, _, corpo = self.post(pedido)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(corpo)["result"]["tools"], [{"name": "search_docs"}])
        self.assertVistos(pedido)

    def test_notificacao_sem_id(self):
        sem_params = rpc("notifications/initialized")
        com_params = rpc("notifications/initialized", params={})
        for pedido in (sem_params, com_params):
            status, _, corpo = self.post(pedido)
            self.assertEqual((status, corpo), (202, b""))
        self.assertVistos(sem_params, com_params)

    def test_notificacao_com_id(self):
        for id_ in (1, None):
            with self.subTest(id=id_):
                erro = self.assertErro(self.post(rpc("notifications/x", id=id_)), 400, -32600)
                self.assertEqual(erro["message"], "notificação com id")
                self.assertVistos()

    def test_notificacao_sem_versao_ou_com_params_invalidos(self):
        for pedido, codigo in (({"method": "notifications/x"}, -32600),
                               (rpc("notifications/x", jsonrpc="1.0"), -32600),
                               (rpc("notifications/x", params=[]), -32602),
                               (rpc("notifications/x", params=None), -32602)):
            with self.subTest(pedido=pedido):
                self.assertErro(self.post(pedido), 400, codigo)
                self.assertVistos()

    def test_request_sem_envelope_valido(self):
        for pedido in ({"method": "ping", "id": 1}, rpc("ping"), rpc("ping", id=1, jsonrpc="1.0"),
                       *(rpc("ping", id=id_) for id_ in (True, None, 1.5, [], {}))):
            with self.subTest(pedido=pedido):
                self.assertErro(self.post(pedido), 400, -32600)
                self.assertVistos()

    def test_content_length_incompleto_com_conexao_paralela(self):
        ping = rpc("ping", id=2)
        corpo = json.dumps(rpc("ping", id=1)).encode()
        with self.conectar() as parcial:
            parcial.sendall(b"POST /mcp HTTP/1.1\r\nHost: localhost\r\nExpect: 100-continue\r\n"
                            b"Content-Length: %d\r\n\r\n" % (len(corpo) + 1))
            with parcial.makefile("rb") as interino:
                self.assertEqual(interino.readline(), b"HTTP/1.1 100 Continue\r\n")
                self.assertEqual(interino.readline(), b"\r\n")
            parcial.sendall(corpo)
            self.assertEqual(self.post(ping)[0], 200)
            self.assertVistos(ping)
            parcial.shutdown(socket.SHUT_WR)
            try:
                status, _, _ = self.ler_resposta(parcial)
            except (http.client.RemoteDisconnected, ConnectionResetError):
                pass  # Fechar a conexão sem encaminhar também é aceitável.
            else:
                self.assertEqual(status, 400)
        self.assertVistos(ping)


class TestFramingChunked(BaseFiltro):
    """Framing chunked: remova os expectedFailure ao corrigir o parser."""

    pedido = rpc("ping", id=1)
    corpo = json.dumps(pedido).encode()
    chunk = b"%x\r\n%s\r\n" % (len(corpo), corpo)

    def enviar_chunked(self, dados, cabecalhos=b"Transfer-Encoding: chunked\r\n"):
        return self.enviar(dados, cabecalhos)

    def assertRecusado(self, dados, *cabecalhos):
        status, _, _ = self.enviar_chunked(dados, *cabecalhos)
        self.assertEqual((status, self.vistos), (400, []))

    def test_tamanho_negativo(self):
        self.assertRecusado(b"-1\r\n{}\r\n0\r\n\r\n")

    def test_hex_invalido(self):
        self.assertRecusado(b"zz\r\n" + self.chunk + b"0\r\n\r\n")

    @unittest.expectedFailure
    def test_linha_de_tamanho_so_com_lf(self):
        self.assertRecusado(b"%x\n%s\r\n0\r\n\r\n" % (len(self.corpo), self.corpo))

    @unittest.expectedFailure
    def test_linha_de_tamanho_sem_fim(self):
        self.assertRecusado(self.chunk + b"0")

    @unittest.expectedFailure
    def test_tamanho_vazio(self):
        self.assertRecusado(self.chunk + b"\r\n\r\n")

    @unittest.expectedFailure
    def test_menos_bytes_que_o_tamanho_e_eof(self):
        self.assertRecusado(b"%x\r\n%s" % (len(self.corpo) + 1, self.corpo))

    @unittest.expectedFailure
    def test_sem_crlf_apos_dados(self):
        self.assertRecusado(self.chunk[:-2] + b"0\r\n\r\n")

    @unittest.expectedFailure
    def test_eof_sem_chunk_final(self):
        self.assertRecusado(self.chunk)

    @unittest.expectedFailure
    def test_trailer_com_mais_de_8_kib(self):
        self.assertRecusado(self.chunk + b"0\r\nX-Teste: " + b"a" * 8192 + b"\r\n\r\n")

    @unittest.expectedFailure
    def test_trailer_com_mais_de_32_linhas(self):
        self.assertRecusado(self.chunk + b"0\r\n" + b"X-Teste: x\r\n" * 33 + b"\r\n")

    @unittest.expectedFailure
    def test_transfer_encoding_nao_suportado(self):
        self.assertRecusado(self.chunk + b"0\r\n\r\n", b"Transfer-Encoding: gzip, chunked\r\n")

    @unittest.expectedFailure
    def test_transfer_encoding_e_content_length_juntos(self):
        dados = self.chunk + b"0\r\n\r\n"
        self.assertRecusado(dados, b"Transfer-Encoding: chunked\r\nContent-Length: %d\r\n" % len(dados))

    def test_dois_chunks_validos(self):
        partes = self.corpo[:10], self.corpo[10:]
        dados = b"".join(b"%x\r\n%s\r\n" % (len(p), p) for p in partes) + b"0\r\n\r\n"
        status, _, corpo = self.enviar_chunked(dados)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(corpo)["id"], self.pedido["id"])
        self.assertVistos(self.pedido)


def main():
    global INICIAR
    args = sys.argv[:]
    if len(args) > 1 and not args[1].startswith("-"):
        INICIAR = Path(args.pop(1))
    unittest.main(module=__name__, argv=args, verbosity=2)


if __name__ == "__main__":
    main()
