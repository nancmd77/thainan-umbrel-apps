#!/usr/bin/env python3
"""Testes sem serviços externos: loopback, portas efêmeras e dados fictícios."""
import contextlib
import hashlib
import http.client
import http.server
import inspect
import ipaddress
import importlib.util
import io
import json
import os
import re
import socket
import stat
import tempfile
import threading
import time
import unittest
import zipfile
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

APP = Path(__file__).resolve().parents[1]
MARCADOR = "marcador-ficticio-123456"
AUTH = "Bearer " + MARCADOR
FERRAMENTAS = [{"name": "uninstall_app"}, {"name": "list_apps"}]


def rpc(metodo, **campos):
    return {"jsonrpc": "2.0", "id": 1, "method": metodo, **campos}


class UmbrelFalso(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def responder(self, status, corpo, tipo="application/json", tamanho=True):
        self.send_response(status)
        self.send_header("Mcp-Session-Id", "sessao-ficticia")
        self.send_header("Mcp-Authorization", "resposta-ficticia")
        self.send_header("Content-Type", tipo)
        self.send_header("Cache-Control", "no-store")
        if tamanho is not None:
            self.send_header("Content-Length", str(len(corpo) if tamanho is True else tamanho))
        self.end_headers()
        self.wfile.write(corpo)

    def receber(self):
        bruto = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.server.vistos.append((self.command, self.headers, bruto))
        if self.headers.get("Authorization") not in self.server.autorizacoes:
            return self.responder(401, b"token recusado", "text/plain")
        if self.command == "DELETE":
            return self.responder(204, b"")
        pedido = json.loads(bruto)
        if isinstance(pedido, list):
            respostas = [{"jsonrpc": "2.0", "id": p["id"], "result": {}} for p in pedido]
            return self.responder(200, json.dumps(respostas).encode())
        metodo = pedido["method"]
        if metodo == "notifications/initialized":
            return self.responder(202, b"")
        resposta = {"jsonrpc": "2.0", "id": pedido["id"]}
        tipo = "application/json"
        if metodo == "initialize":
            resposta["result"] = {"protocolVersion": "2025-06-18"}
        elif metodo == "tools/list":
            resposta["result"] = {"tools": FERRAMENTAS}
        elif metodo == "teste/erro-rpc":
            resposta["error"] = {"code": -32603, "message": MARCADOR}
        elif metodo == "teste/corte":
            return self.responder(200, b"a" * 10, tamanho=100)
        elif metodo == "teste/erro-ferramenta":
            resposta["result"] = {"isError": True}
            tipo = "text/event-stream"
        else:
            resposta["result"] = {"eco": pedido}
        corpo = json.dumps(resposta).encode()
        if tipo == "text/event-stream":
            corpo = b": comentario\r\nevent: message\r\ndata: " + corpo + b"\r\n\r\n"
        self.responder(200, corpo, tipo, tamanho=None if tipo == "text/event-stream" else True)

    do_POST = receber
    do_DELETE = receber


class TesteProxy(unittest.TestCase):
    def subir(self, srv):
        thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        self.addCleanup(srv.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(srv.shutdown)
        return srv

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dados = Path(tmp.name)
        self.umbrel = self.subir(http.server.ThreadingHTTPServer(("127.0.0.1", 0), UmbrelFalso))
        self.umbrel.vistos = []
        self.umbrel.autorizacoes = {AUTH}
        spec = importlib.util.spec_from_file_location("iniciar_teste", APP / "iniciar.py")
        self.app = importlib.util.module_from_spec(spec)
        with patch.dict(os.environ, {"DATA_DIR": tmp.name, "TC_VERSION": "0", "TC_ZIP_SHA256": "0",
                                     "TC_BIN_SHA256": "0", "TUNNEL_ID": "teste", "PROXY_PORTA": "0",
                                     "REGISTRO_MAX_BYTES": "1048576", "REGISTRO_ARQUIVOS": "2",
                                     "UPSTREAM_TIMEOUT": "1", "UPSTREAM_URL": f"http://127.0.0.1:{self.umbrel.server_port}/mcp"}):
            spec.loader.exec_module(self.app)
        Path(self.app.SEC).mkdir(mode=0o700)
        self.token = Path(self.app.K_UMBREL)
        self.token.write_text(AUTH)
        self.registro = self.app.abrir_registro()
        self.addCleanup(self.registro.close)
        self.proxy = self.subir(self.app.Servidor(("127.0.0.1", 0), self.app.Proxy))
        self.proxy.registro = self.registro
        self.log = Path(self.registro.baseFilename)

    def pedido(self, metodo, caminho="/mcp", corpo=None, cab=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.proxy.server_port, timeout=3)
        try:
            conn.request(metodo, caminho, body=corpo, headers=cab or {})
            res = conn.getresponse()
            return res.status, res.headers, res.read()
        finally:
            conn.close()

    def post(self, pedido, cab=None):
        bruto = json.dumps(pedido, indent=2).encode()
        return self.pedido("POST", corpo=bruto, cab={"Content-Type": "application/json", **(cab or {})})

    def linhas(self, minimo=1):
        prazo = time.monotonic() + 2
        while True:
            texto = self.log.read_text() if self.log.exists() else ""
            linhas = [json.loads(linha) for linha in texto.splitlines(keepends=True) if linha.endswith("\n")]
            if len(linhas) >= minimo or time.monotonic() >= prazo:
                return linhas
            time.sleep(0.01)

    def test_acesso_total_cabecalhos_e_auditoria(self):
        for ferramenta in FERRAMENTAS:
            pedido = rpc("tools/call", id=MARCADOR, params={"name": ferramenta["name"], "arguments": {"dado": MARCADOR}})
            status, cab, corpo = self.post(pedido, {"Authorization": "Bearer falso", "Mcp-Authorization": MARCADOR,
                                                   "Mcp-Session-Id": MARCADOR, "Last-Event-Id": MARCADOR})
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(corpo)["result"]["eco"], pedido)
            _, ida, bruto = self.umbrel.vistos[-1]
            self.assertEqual(bruto, json.dumps(pedido, indent=2).encode())
            self.assertEqual(ida["Authorization"], AUTH)
            self.assertIsNone(ida["Mcp-Authorization"])
            self.assertEqual(ida["Mcp-Session-Id"], MARCADOR)
            self.assertEqual(ida["Last-Event-Id"], MARCADOR)
            self.assertEqual(ida["User-Agent"], "thainan-umbrel-mcp-tunel/1.0.0")
            self.assertEqual(cab["Mcp-Session-Id"], "sessao-ficticia")
            self.assertEqual(cab["Mcp-Authorization"], "resposta-ficticia")
            self.assertEqual(cab["Cache-Control"], "no-store")
            self.assertEqual(cab["Content-Length"], str(len(corpo)))
            self.assertIsNone(cab["Transfer-Encoding"])
        self.assertEqual(json.loads(self.post(rpc("tools/list"))[2])["result"]["tools"], FERRAMENTAS)
        self.assertEqual(self.post(rpc("resources/read"))[0], 200)
        linha = self.linhas(len(FERRAMENTAS) + 2)[0]
        self.assertEqual(set(linha), {"hora", "metodo", "ferramenta", "status", "erro", "corte", "ms"})
        self.assertIsNotNone(datetime.fromisoformat(linha["hora"]).utcoffset())
        self.assertGreaterEqual(linha["ms"], 0)
        self.assertIs(linha["corte"], False)
        self.assertEqual((linha["metodo"], linha["ferramenta"], linha["status"], linha["erro"]),
                         ("tools/call", "uninstall_app", 200, False))
        self.assertNotIn(MARCADOR, self.log.read_text())

    def test_main_usa_loopback(self):
        self.assertIn('Servidor(("127.0.0.1", PROXY_PORTA), Proxy)', inspect.getsource(self.app.main))
        self.assertEqual(self.proxy.server_address[0], "127.0.0.1")

    def test_proxy_recusa_ipv4_fora_do_loopback(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            try:
                s.connect(("192.0.2.1", 9))  # Seleciona a rota sem enviar dados.
                ip = ipaddress.IPv4Address(s.getsockname()[0])
            except OSError:
                self.skipTest("sem rota IPv4 para descobrir o endereço local")
        if ip.is_loopback or ip.is_unspecified:
            self.skipTest("sem IPv4 não-loopback")
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(1)
            with self.assertRaises(OSError):
                s.connect((str(ip), self.proxy.server_port))

    def test_corte_no_corpo(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.proxy.server_port, timeout=3)
        self.addCleanup(conn.close)
        conn.request("POST", "/mcp", body=json.dumps(rpc("teste/corte")))
        with conn.getresponse() as resposta:
            self.assertEqual(resposta.status, 200)
            self.assertEqual(resposta.headers["Content-Length"], "100")
            with self.assertRaises(http.client.IncompleteRead) as falha:
                resposta.read()
            self.assertEqual(falha.exception.partial, b"a" * 10)
        linha, = self.linhas()
        self.assertEqual(linha["status"], 200)
        self.assertIs(linha["corte"], True)
        self.assertIs(linha["erro"], True)

    def verificar_fluxo_interrompido(self, trecho):
        conn = http.client.HTTPConnection("127.0.0.1", self.proxy.server_port, timeout=3)
        self.addCleanup(conn.close)
        conn.request("POST", "/mcp", body=json.dumps(rpc("teste/corte")))
        with conn.getresponse() as resposta:
            self.assertEqual(resposta.status, 200)
            self.assertEqual(resposta.headers["Transfer-Encoding"], "chunked")
            with self.assertRaises(http.client.IncompleteRead) as falha:
                resposta.read()
            self.assertEqual(falha.exception.partial, trecho)
        linha, = self.linhas()
        self.assertIs(linha["corte"], True)
        self.assertIs(linha["erro"], True)

    def test_corte_chunked_sem_chunk_final(self):
        class ChunkedCortado(UmbrelFalso):
            def responder(self, status, corpo, tipo="application/json", tamanho=True):
                self.send_response(status)
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                self.wfile.write(b"3\r\nabc\r\n")

        self.umbrel.RequestHandlerClass = ChunkedCortado
        self.verificar_fluxo_interrompido(b"abc")

    def test_timeout_no_meio_do_sse(self):
        liberar = threading.Event()
        trecho = b'data: {"id": 1}\n\n'

        class SSEParado(UmbrelFalso):
            def responder(self, status, corpo, tipo="application/json", tamanho=True):
                super().responder(status, trecho, "text/event-stream", None)
                liberar.wait(5)

        self.umbrel.RequestHandlerClass = SSEParado
        try:
            self.verificar_fluxo_interrompido(trecho)
        finally:
            liberar.set()

    def test_erros_e_preservacao_sse(self):
        self.post(rpc("teste/erro-rpc"))
        status, cab, corpo = self.post(rpc("teste/erro-ferramenta"))
        self.assertEqual(status, 200)
        self.assertEqual(cab["Content-Type"], "text/event-stream")
        self.assertEqual(cab["Transfer-Encoding"], "chunked")
        self.assertIsNone(cab["Content-Length"])
        self.assertEqual(corpo, b': comentario\r\nevent: message\r\ndata: {"jsonrpc": "2.0", "id": 1, "result": {"isError": true}}\r\n\r\n')
        self.assertEqual([(l["erro"], l["corte"]) for l in self.linhas(2)], [(True, False), (True, False)])
        self.assertNotIn(MARCADOR, self.log.read_text())

    def test_lote(self):
        lote = [rpc("tools/call", params={"name": "inválido!"}), rpc("resources/list", id=2)]
        self.assertEqual(self.post(lote)[0], 200)
        self.assertEqual(json.loads(self.umbrel.vistos[0][2]), lote)
        linha, = self.linhas()
        self.assertEqual(linha["metodo"], ["tools/call", "resources/list"])
        self.assertEqual(linha["ferramenta"], ["?", None])

    def test_metodos_invalidos_e_lote_limitado_so_no_registro(self):
        validos = ["a_1/.:-", "x" * 64]
        invalidos = ["", "x" * 65, "método", "a\nb", {}, None]
        for metodo in invalidos:
            pedido = rpc(metodo)
            self.assertEqual(json.loads(self.post(pedido)[2])["result"]["eco"], pedido)
        lote = [rpc(m) for m in validos + invalidos + ["ok"] * 42 + ["fora/do/registro"]]
        self.assertEqual(self.post(lote)[0], 200)
        self.assertEqual(json.loads(self.umbrel.vistos[-1][2]), lote)
        *individuais, linha = self.linhas(len(invalidos) + 1)
        self.assertEqual([l["metodo"] for l in individuais], ["?"] * len(invalidos))
        self.assertEqual(linha["lote"], 51)
        self.assertEqual(linha["metodo"], validos + ["?"] * len(invalidos) + ["ok"] * 42)
        self.assertEqual(linha["ferramenta"], [None] * 50)

    def test_intervalo_e_contagem_dos_diagnosticos_por_tipo(self):
        with patch.object(self.app.time, "monotonic", side_effect=[0, 1, 599, 599, 600, 601, 1200]), \
                patch.object(self.app, "log") as log:
            for tipo in ("servidor fora:", "servidor fora:", "401", "servidor fora:",
                         "servidor fora:", "401", "servidor fora:"):
                self.app.diagnostico(tipo)
        self.assertEqual([chamada.args for chamada in log.call_args_list],
                         [("servidor fora:",), ("401",), ("servidor fora:", "(+2 iguais)"), ("servidor fora:",)])

    def test_rotacao(self):
        inicio = time.monotonic()
        metodo = "teste/" + "a" * 8000
        for _ in range(420):
            self.app.registrar(self.registro, metodo, None, 200, False, inicio)
        arquivos = sorted(self.log.parent.iterdir())
        self.assertEqual(arquivos, [self.log, self.log.with_suffix(".log.1")])
        self.assertTrue(all(0 < p.stat().st_size <= 1048576 for p in arquivos))
        self.assertEqual(stat.S_IMODE(self.log.parent.stat().st_mode), 0o700)

    def test_falha_no_registro_nao_muda_resposta(self):
        with patch.object(self.registro, "handle", side_effect=OSError), contextlib.redirect_stdout(io.StringIO()) as logs:
            self.assertEqual(self.post(rpc("tools/list"))[0], 200)
            mensagem = "não consegui escrever o registro"
            prazo = time.monotonic() + 3
            while mensagem not in logs.getvalue() and time.monotonic() < prazo:
                time.sleep(0.02)
            self.assertIn(mensagem, logs.getvalue())

    def test_enquadramento_invalido(self):
        for dados in (b"Transfer-Encoding: chunked\r\n\r\nxyz\r\n",
                      b"Content-Length: 2\r\nContent-Length: 2\r\n\r\n{}"):
            with self.subTest(dados=dados), socket.create_connection(("127.0.0.1", self.proxy.server_port), timeout=3) as s:
                s.sendall(b"POST /mcp HTTP/1.1\r\nHost: localhost\r\n" + dados)
                with http.client.HTTPResponse(s) as r:
                    r.begin()
                    self.assertEqual(r.status, 400)
        self.assertEqual(self.umbrel.vistos, [])
        self.assertEqual([l["status"] for l in self.linhas(2)], [400, 400])

    def test_delete_get_e_caminhos(self):
        self.assertEqual(self.pedido("DELETE", cab={"Mcp-Session-Id": "teste"})[0], 204)
        cmd, cab, bruto = self.umbrel.vistos[0]
        self.assertEqual((cmd, cab["Mcp-Session-Id"], cab["Authorization"], bruto), ("DELETE", "teste", AUTH, b""))
        self.assertEqual(self.linhas()[0]["metodo"], "DELETE")
        status, cab, _ = self.pedido("GET")
        self.assertEqual((status, cab["Allow"]), (405, "POST, DELETE"))
        self.assertEqual(self.pedido("GET", "/saude")[0::2], (200, b"ok\n"))
        self.assertEqual(self.pedido("POST", "/outro")[0], 404)

    def test_json_invalido_e_servidor_indisponivel(self):
        status, _, corpo = self.pedido("POST", corpo=b"{")
        self.assertEqual((status, json.loads(corpo)["error"]["code"]), (400, -32700))
        with patch.object(self.app, "_ABRIR", side_effect=ConnectionRefusedError), contextlib.redirect_stdout(io.StringIO()):
            status, _, corpo = self.post(rpc("qualquer/metodo"))
        self.assertEqual((status, json.loads(corpo)["error"]["code"]), (502, -32603))

    def test_token_relido_e_erro_http_repassado(self):
        novo = "Bearer outro-token-ficticio-123"
        cliente = {"Authorization": "Bearer token-ficticio-do-cliente"}
        with contextlib.redirect_stdout(io.StringIO()) as logs:
            ok = self.post(rpc("tools/list"), cliente)
            self.token.write_text(novo.removeprefix("Bearer "))
            recusado = self.post(rpc("tools/list"), cliente)
            linhas = self.linhas(2)
        self.assertEqual(ok[0], 200)
        status, cab, corpo = recusado
        self.assertEqual((status, corpo), (401, b"token recusado"))
        self.assertEqual(cab["Mcp-Session-Id"], "sessao-ficticia")
        self.assertEqual([h["Authorization"] for _, h, _ in self.umbrel.vistos], [AUTH, novo])
        self.assertIn("servidor recusou o token (401)", logs.getvalue())
        self.assertEqual([linha["status"] for linha in linhas], [200, 401])
        self.assertIsNone(linhas[-1]["erro"])
        for segredo in (MARCADOR, novo.removeprefix("Bearer ")):
            for _, cab, corpo in (ok, recusado):
                self.assertNotIn(segredo, cab.as_string())
                self.assertNotIn(segredo.encode(), corpo)
            self.assertNotIn(segredo, self.log.read_text())
            self.assertNotIn(segredo, logs.getvalue())

    def test_sem_arquivo_de_token_nao_encaminha(self):
        self.token.unlink()
        with contextlib.redirect_stdout(io.StringIO()):
            for cab in ({}, {"Authorization": "Bearer token-ficticio-do-cliente"}):
                with self.subTest(cab=cab):
                    status, _, corpo = self.post(rpc("tools/list"), cab)
                    self.assertEqual((status, json.loads(corpo)["error"]["code"]), (502, -32603))
            self.assertEqual([linha["status"] for linha in self.linhas(2)], [502, 502])
        self.assertEqual(self.umbrel.vistos, [])

    def test_autoteste_pelo_proxy(self):
        url = f"http://127.0.0.1:{self.proxy.server_port}/mcp"
        self.assertEqual(self.app.mcp_ferramentas(url), len(FERRAMENTAS))
        self.assertEqual([json.loads(p)["method"] for _, _, p in self.umbrel.vistos],
                         ["initialize", "notifications/initialized", "tools/list"])
        self.assertEqual(self.umbrel.vistos[-1][1]["Mcp-Session-Id"], "sessao-ficticia")
        self.assertEqual(self.umbrel.vistos[-1][1]["MCP-Protocol-Version"], "2025-06-18")

    def test_autoteste_sse_sem_esperar_fim_do_fluxo(self):
        liberar = threading.Event()

        class SSEAberto(UmbrelFalso):
            def responder(self, status, corpo, tipo="application/json", tamanho=True):
                if status != 200:
                    return super().responder(status, corpo, tipo, tamanho)
                sse = b'data: {"id": -1, "result": {}}\n\ndata: ' + corpo + b"\n\n"
                super().responder(status, sse, "text/event-stream; charset=utf-8", None)
                liberar.wait(4)

        self.umbrel.RequestHandlerClass = SSEAberto
        url = f"http://127.0.0.1:{self.umbrel.server_port}/mcp"
        inicio = time.monotonic()
        try:
            self.assertEqual(self.app.mcp_ferramentas(url, AUTH), len(FERRAMENTAS))
            self.assertLess(time.monotonic() - inicio, 3)
        finally:
            liberar.set()

    def test_autoteste_sse_invalido(self):
        class SSEInvalido(UmbrelFalso):
            def responder(self, status, corpo, tipo="application/json", tamanho=True):
                super().responder(status, self.server.evento, "text/event-stream", None)

        self.umbrel.RequestHandlerClass = SSEInvalido
        url = f"http://127.0.0.1:{self.umbrel.server_port}/mcp"
        with patch.object(self.app, "MAX_CORPO", 100):
            for evento, erro in (
                (b'data: {"id": 1, "error": {}}\n\n', "JSON-RPC"),
                (b'data: {"id": 2, "result": {}}\n\n', "não chegou"),
                (b": " + b"x" * 101 + b"\n\n", "excede o limite"),
            ):
                with self.subTest(erro=erro), self.assertRaisesRegex(ValueError, erro):
                    self.umbrel.evento = evento
                    self.app.mcp_ferramentas(url, AUTH)

    def zip_falso(self, executavel):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as zip_:
            zip_.writestr("tunnel-client", executavel)
        dados = buffer.getvalue()
        self.app.ZIP_SHA = hashlib.sha256(dados).hexdigest()
        self.app.BIN_SHA = hashlib.sha256(b"executavel correto").hexdigest()
        return io.BytesIO(dados)

    def test_cache_alterado_mesmo_com_marca_valida(self):
        download = self.zip_falso(b"executavel correto")
        pasta = Path(self.app.BIN)
        pasta.mkdir()
        alvo = pasta / "tunnel-client"
        alvo.write_bytes(b"executavel alterado")
        (pasta / ".zip-sha256").write_text(self.app.ZIP_SHA)

        def baixar(*args, **kwargs):
            self.assertFalse(alvo.exists())
            return download

        with patch.object(self.app.urllib.request, "urlopen", side_effect=baixar) as baixar_mock:
            self.assertEqual(Path(self.app.garantir_binario()), alvo)
            self.assertEqual(alvo.read_bytes(), b"executavel correto")
            self.assertEqual(Path(self.app.garantir_binario()), alvo)
        baixar_mock.assert_called_once()

    def test_zip_valido_com_executavel_de_hash_errado(self):
        download = self.zip_falso(b"executavel errado")
        with (patch.object(self.app.urllib.request, "urlopen", return_value=download),
              patch.object(self.app.subprocess, "run") as doctor,
              patch.object(self.app.subprocess, "Popen") as run,
              self.assertRaises(SystemExit) as falha):
            self.app.main()
        self.assertEqual(falha.exception.code, 2)
        self.assertFalse((Path(self.app.BIN) / "tunnel-client").exists())
        doctor.assert_not_called()
        run.assert_not_called()

    def test_espera_pelos_dois_segredos(self):
        runtime = Path(self.app.K_RUNTIME)
        self.token.write_text("")
        Path(self.app.SEC).chmod(0o755)

        def provisionar(_):
            runtime.write_text("chave-ficticia")
            self.token.write_text(AUTH)
            for arquivo in (runtime, self.token):
                arquivo.chmod(0o644)

        with patch.object(self.app.time, "sleep", side_effect=provisionar), patch.object(self.app, "log") as log:
            self.app.esperar_segredos()
        log.assert_called_once_with("faltam segredos em data/secrets: runtime.key, umbrel.token (provisionar dentro do Nonve)")
        self.assertEqual(stat.S_IMODE(Path(self.app.SEC).stat().st_mode), 0o700)
        for arquivo in (runtime, self.token):
            self.assertEqual(stat.S_IMODE(arquivo.stat().st_mode), 0o600)


class TesteCompose(unittest.TestCase):
    def test_integridade_e_portas(self):
        texto = (APP / "docker-compose.yml").read_text()
        self.assertRegex(texto, r"(?m)^\s*REF: [a-f0-9]{40}$")
        self.assertNotRegex(texto, r"(?m)^\s*REF: main\s*$")
        hash_script = hashlib.sha256((APP / "iniciar.py").read_bytes()).hexdigest()
        self.assertEqual(re.findall(r"^\s*INICIAR_SHA256: ([a-f0-9]{64})$", texto, re.M), [hash_script])
        self.assertNotRegex(texto, r"(?m)^\s*ports:")
        self.assertRegex(texto, r"(?m)^\s*image: python:3\.12-alpine@sha256:[a-f0-9]{64}$")


if __name__ == "__main__":
    unittest.main()
