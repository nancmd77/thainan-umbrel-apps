#!/usr/bin/env python3
"""Expõe o MCP do Umbrel via túnel de saída, sem filtrar métodos nem ferramentas."""
import hashlib
import http.client
import http.server
import io
import json
import logging.handlers
import os
import re
import secrets
import socketserver
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime

D = os.environ.get("DATA_DIR", "/data")
SEC = D + "/secrets"
BIN = D + "/bin"
VER = os.environ["TC_VERSION"]
ZIP_SHA = os.environ["TC_ZIP_SHA256"].lower()
TUNNEL = os.environ["TUNNEL_ID"]
UPSTREAM = os.environ["UPSTREAM_URL"]
HEALTH = os.environ.get("HEALTH_ADDR", "0.0.0.0:8080")
PROXY_PORTA = int(os.environ.get("PROXY_PORTA", "8767"))
PROXY_URL = f"http://127.0.0.1:{PROXY_PORTA}/mcp"
RECEPTOR_PORTA = int(os.environ.get("RECEPTOR_PORTA", "8791"))
K_RUNTIME = SEC + "/runtime.key"
K_UMBREL = SEC + "/umbrel.token"
REGISTRO_MAX_BYTES = int(os.environ.get("REGISTRO_MAX_BYTES", "1048576"))
REGISTRO_ARQUIVOS = int(os.environ.get("REGISTRO_ARQUIVOS", "2"))
MAX_CORPO = 1 << 20
MAX_LINHA_CHUNK = 1024
MAX_LINHAS_TRAILERS = 32
MAX_BYTES_TRAILERS = 8 * 1024
CAB_IDA = ("content-type", "accept", "last-event-id")
CAB_VOLTA = ("content-type", "cache-control")
NOME = "thainan-umbrel-mcp-tunel"
VERSAO = "1.0.0"


def _passa(nome, fixos):
    n = nome.lower()
    return n in fixos or (n.startswith("mcp-") and n != "mcp-authorization")


class _SemRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):  # nunca reenviar o Authorization pra outro lugar
        return None


_ABRIR = urllib.request.build_opener(_SemRedirect, urllib.request.ProxyHandler({})).open


def log(*a):
    print("[umbrel-tunel]", time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()), *a, flush=True)


def garantir_binario():
    os.makedirs(BIN, exist_ok=True)
    alvo, marca = BIN + "/tunnel-client", BIN + "/.zip-sha256"
    if os.path.exists(alvo) and os.path.exists(marca) and open(marca).read().strip() == ZIP_SHA:
        log(f"tunnel-client v{VER} já baixado (zip sha256 {ZIP_SHA[:12]}... confere)")
        return alvo
    arq = os.environ.get("TC_ARCH", "amd64")
    url = f"https://github.com/openai/tunnel-client/releases/download/v{VER}/tunnel-client-v{VER}-linux-{arq}.zip"
    log("baixando", url)
    dados = urllib.request.urlopen(url, timeout=300).read()
    h = hashlib.sha256(dados).hexdigest()
    if h != ZIP_SHA:
        log(f"SHA256 do zip NÃO confere: {h} (esperado {ZIP_SHA}); não vou rodar")
        time.sleep(300); sys.exit(2)
    with zipfile.ZipFile(io.BytesIO(dados)) as z:
        with z.open("tunnel-client") as f, open(alvo + ".novo", "wb") as o:
            o.write(f.read())
    os.chmod(alvo + ".novo", 0o755); os.replace(alvo + ".novo", alvo)
    open(marca, "w").write(ZIP_SHA)
    log(f"tunnel-client v{VER} instalado (zip sha256 {h} confere com o SHA256SUMS.txt da release)")
    return alvo


def mensagens(corpo, tipo):
    """Devolve (lista de objetos JSON-RPC, formato) de uma resposta JSON ou SSE."""
    txt = corpo.decode("utf-8", "replace")
    if "text/event-stream" in (tipo or ""):
        msgs = []
        for bloco in txt.replace("\r\n", "\n").split("\n\n"):
            dados = [l[5:].lstrip() for l in bloco.split("\n") if l.startswith("data:")]
            if dados:
                msgs.append(json.loads("\n".join(dados)))
        return msgs, "sse"
    return ([json.loads(txt)] if txt.strip() else []), "json"


def montar(msgs, formato):
    if formato == "sse":
        return "".join(f"event: message\ndata: {json.dumps(m, ensure_ascii=False)}\n\n" for m in msgs).encode()
    return json.dumps(msgs[0]).encode() if msgs else b""


def erro_rpc(id_, msg, codigo=-32601):
    return {"jsonrpc": "2.0", "id": id_, "error": {"code": codigo, "message": msg}}


class _ErroFraming(Exception):
    def __init__(self, status=400):
        super().__init__(status)
        self.status = status


class HTTP(http.server.BaseHTTPRequestHandler):
    timeout = 30
    limite_corpo = MAX_CORPO

    def log_message(self, *a):
        pass

    def _resp(self, status, corpo=b"", cab=()):
        self.send_response(status)
        for nome, valor in cab:
            self.send_header(nome, valor)
        self.send_header("Content-Length", str(len(corpo)))
        self.end_headers()
        if corpo:
            self.wfile.write(corpo)

    def _ler_linha(self, limite):
        linha = self.rfile.readline(limite + 1)
        if len(linha) > limite or not linha.endswith(b"\r\n"):
            raise _ErroFraming()
        return linha

    def _ler_exato(self, tamanho):
        dados = self.rfile.read(tamanho)
        if len(dados) != tamanho:
            raise _ErroFraming()
        return dados

    def _descartar_trailers(self):
        linhas = total = 0
        while (linha := self._ler_linha(MAX_BYTES_TRAILERS)) != b"\r\n":
            linhas += 1
            total += len(linha)
            if linhas > MAX_LINHAS_TRAILERS or total > MAX_BYTES_TRAILERS:
                raise _ErroFraming()

    def _ler_chunked(self):
        corpo = bytearray()
        while True:
            linha = self._ler_linha(MAX_LINHA_CHUNK)
            hex_, separador, _ = linha[:-2].partition(b";")
            if separador:
                hex_ = hex_.rstrip(b" \t")
            if not re.fullmatch(rb"[0-9A-Fa-f]{1,8}", hex_):
                raise _ErroFraming()
            tamanho = int(hex_, 16)
            if tamanho == 0:
                self._descartar_trailers()
                return bytes(corpo)
            if len(corpo) + tamanho > self.limite_corpo:
                raise _ErroFraming(413)
            corpo.extend(self._ler_exato(tamanho))
            if self._ler_exato(2) != b"\r\n":
                raise _ErroFraming()

    def _ler_corpo(self):
        te = self.headers.get_all("Transfer-Encoding", [])
        cl = self.headers.get_all("Content-Length", [])
        if te:
            codificacoes = [parte.strip(" \t").lower() for parte in ",".join(te).split(",")]
            if cl or codificacoes != ["chunked"]:
                raise _ErroFraming()
            return self._ler_chunked()
        if not cl:
            return b""
        valor = cl[0].strip(" \t")
        if len(cl) != 1 or not re.fullmatch(r"[0-9]{1,10}", valor):
            raise _ErroFraming()
        tamanho = int(valor)
        if tamanho > self.limite_corpo:
            raise _ErroFraming(413)
        return self._ler_exato(tamanho)


class _ArquivoRegistro(logging.handlers.RotatingFileHandler):
    def handleError(self, record):
        log("não consegui escrever o registro de chamadas")


def abrir_registro():
    if REGISTRO_MAX_BYTES < 256 or REGISTRO_ARQUIVOS < 2:
        raise ValueError("limites do registro inválidos")
    pasta = D + "/logs"
    os.makedirs(pasta, mode=0o700, exist_ok=True)
    os.chmod(pasta, 0o700)
    return _ArquivoRegistro(pasta + "/chamadas.log", maxBytes=REGISTRO_MAX_BYTES,
                            backupCount=REGISTRO_ARQUIVOS - 1, encoding="utf-8", delay=True)


def registrar(arquivo, metodo, ferramenta, status, erro, inicio, corte=False):
    try:
        linha = dict(hora=datetime.now().astimezone().isoformat(timespec="seconds"), metodo=metodo,
                     ferramenta=ferramenta, status=status, erro=erro, corte=corte,
                     ms=int((time.monotonic() - inicio) * 1000))
        texto = json.dumps(linha)
        if len(texto) + 1 >= arquivo.maxBytes:
            # Um lote adversarial não pode gerar uma linha maior que o arquivo.
            linha.update(metodo=None, ferramenta=None)
            texto = json.dumps(linha)
        arquivo.handle(logging.LogRecord(NOME, logging.INFO, "", 0, texto, (), None))
    except Exception:
        log("não consegui escrever o registro de chamadas")


def metadados(pedido):
    if isinstance(pedido, list):
        pares = [metadados(p) for p in pedido]
        return [m for m, _ in pares], [f for _, f in pares]
    metodo = pedido.get("method")
    metodo = metodo if isinstance(metodo, str) else None
    params = pedido.get("params")
    nome = params.get("name") if isinstance(params, dict) else None
    if metodo != "tools/call":
        return metodo, None
    return metodo, nome if isinstance(nome, str) and re.fullmatch(r"[A-Za-z0-9_.:\-]{1,80}", nome) else "?"


def tem_erro(corpo, tipo):
    def algum(obj):
        if isinstance(obj, list):
            return any(algum(m) for m in obj)
        if not isinstance(obj, dict):
            return False
        res = obj.get("result")
        return "error" in obj or (isinstance(res, dict) and res.get("isError") is True)

    try:
        msgs, _ = mensagens(corpo, tipo)
        return algum(msgs)
    except (ValueError, RecursionError):
        return None


def normalizar_token(valor):
    valor = valor.strip(" \t\r\n")
    if valor[:7].lower() == "bearer ":
        valor = valor[7:]
    if not re.fullmatch(r"[\x21-\x7e]{16,512}", valor):
        raise ValueError("formato de token inválido")
    return "Bearer " + valor


def _constante_invalida(_):
    raise ValueError("constante JSON inválida")


class Proxy(HTTP):
    protocol_version = "HTTP/1.1"

    def do_GET(self):
        self.close_connection = True
        if self.path == "/saude":
            self._resp(200, b"ok\n", [("Content-Type", "text/plain"), ("Connection", "close")])
        elif self.path == "/mcp":
            self._resp(405, cab=[("Allow", "POST, DELETE"), ("Connection", "close")])
        else:
            self._resp(404, cab=[("Connection", "close")])

    def do_POST(self):
        self._encaminhar("POST")

    def do_DELETE(self):
        self._encaminhar("DELETE")

    def _encaminhar(self, http_metodo):
        inicio = time.monotonic()
        metodo, ferramenta = ("DELETE" if http_metodo == "DELETE" else None), None
        status, erro, corte = 400, None, False
        self.close_connection = True
        fim = [("Connection", "close")]
        json_cab = fim + [("Content-Type", "application/json")]
        try:
            if self.path != "/mcp":
                status = 404
                return self._resp(status, cab=fim)
            try:
                bruto = self._ler_corpo()
            except _ErroFraming as e:
                status = e.status
                return self._resp(status, cab=fim)
            pedido = None
            if http_metodo == "POST":
                try:
                    pedido = json.loads(bruto.decode("utf-8"), parse_constant=_constante_invalida)
                except (ValueError, RecursionError):
                    erro = True
                    return self._resp(status, montar([erro_rpc(None, "JSON inválido", -32700)], "json"), json_cab)
                itens = pedido if isinstance(pedido, list) else [pedido]
                if not itens or not all(isinstance(p, dict) and p.get("jsonrpc") == "2.0" for p in itens):
                    erro = True
                    return self._resp(status, montar([erro_rpc(None, "envelope JSON-RPC inválido", -32600)], "json"), json_cab)
                metodo, ferramenta = metadados(pedido)
            cab = {k: v for k, v in self.headers.items()
                   if _passa(k, CAB_IDA)}
            status = 502
            try:
                with open(K_UMBREL, encoding="ascii") as f:
                    cab["Authorization"] = normalizar_token(f.read(528))
                cab["User-Agent"] = f"{NOME}/{VERSAO}"
                req = urllib.request.Request(UPSTREAM, data=(bruto or None) if http_metodo == "DELETE" else bruto,
                                             headers=cab, method=http_metodo)
                try:
                    resposta = _ABRIR(req, timeout=170)
                except urllib.error.HTTPError as e:
                    resposta = e
            except (OSError, ValueError, http.client.HTTPException) as e:
                log("servidor fora:", type(e).__name__)
                id_ = pedido.get("id") if isinstance(pedido, dict) else None
                erro = True
                return self._resp(status, montar([erro_rpc(id_, "MCP do Umbrel fora do ar", -32603)], "json"), json_cab)
            with resposta:
                status = resposta.status
                if status == 401:
                    log("servidor recusou o token (401): umbrel.token desatualizado?")
                self.send_response(status)
                for k, v in resposta.headers.items():
                    if k.lower() in CAB_VOLTA or k.lower().startswith("mcp-"):
                        self.send_header(k, v)
                sem_corpo = status in (204, 304) or 100 <= status < 200
                origem = resposta.fp if isinstance(resposta, urllib.error.HTTPError) else resposta
                tamanhos = resposta.headers.get_all("Content-Length", [])
                restante = origem.length if (not origem.chunked and len(tamanhos) == 1
                                              and re.fullmatch(r"[0-9]+", tamanhos[0].strip())) else None
                if sem_corpo:
                    restante = 0
                elif restante is None:
                    self.send_header("Transfer-Encoding", "chunked")
                else:
                    self.send_header("Content-Length", str(restante))
                self.send_header("Connection", "close")
                self.end_headers()
                # Não espere o fim do SSE para devolver bytes. Limite só a cópia da auditoria.
                amostra = bytearray()
                try:
                    while restante != 0:
                        trecho = resposta.read1(65536 if restante is None else min(restante, 65536))
                        if not trecho:
                            if restante is not None:
                                raise http.client.IncompleteRead(b"", restante)
                            self.wfile.write(b"0\r\n\r\n")
                            break
                        if restante is None:
                            self.wfile.write(f"{len(trecho):X}\r\n".encode("ascii") + trecho + b"\r\n")
                        else:
                            self.wfile.write(trecho)
                            restante -= len(trecho)
                        if len(amostra) <= MAX_CORPO:
                            amostra.extend(trecho[:MAX_CORPO + 1 - len(amostra)])
                except (OSError, http.client.HTTPException):
                    corte = erro = True
                else:
                    if len(amostra) <= MAX_CORPO:
                        erro = tem_erro(amostra, resposta.headers.get("Content-Type", ""))
        except (OSError, http.client.HTTPException):
            pass
        finally:
            registrar(self.server.registro, metodo, ferramenta, status, erro, inicio, corte)


class Servidor(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):
        log("falha interna ao atender pedido HTTP")


def _eventos_sse(resposta, tipo):
    restante = MAX_CORPO
    evento = bytearray()
    while linha := resposta.readline(restante + 1):
        restante -= len(linha)
        if restante < 0:
            raise ValueError("resposta do teste excede o limite")
        if linha in (b"\n", b"\r\n"):
            msgs, _ = mensagens(evento, tipo)
            yield from msgs
            evento.clear()
        elif linha.startswith(b"data:"):
            evento.extend(linha)


def mcp_ferramentas(url, auth=None):
    """Abre uma sessão de teste, diretamente ou pelo proxy, e conta as ferramentas."""
    cab = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
           "User-Agent": f"{NOME}/{VERSAO}"}
    if auth is not None:
        cab["Authorization"] = auth

    def rpc(metodo, params, id_=None):
        corpo = {"jsonrpc": "2.0", "method": metodo, "params": params}
        if id_ is not None:
            corpo["id"] = id_
        req = urllib.request.Request(url, data=json.dumps(corpo).encode(), headers=cab, method="POST")
        with _ABRIR(req, timeout=60) as r:
            if sessao := r.headers.get("Mcp-Session-Id"):
                cab["Mcp-Session-Id"] = sessao
            if id_ is None:
                return None
            tipo = r.headers.get("Content-Type", "").lower()
            if "text/event-stream" in tipo:
                msgs = _eventos_sse(r, tipo)
            else:
                bruto = r.read(MAX_CORPO + 1)
                if len(bruto) > MAX_CORPO:
                    raise ValueError("resposta do teste excede o limite")
                msgs, _ = mensagens(bruto, tipo)
            for m in msgs:
                if isinstance(m, dict) and m.get("id") == id_:
                    if "error" in m or "result" not in m:
                        raise ValueError("resposta JSON-RPC inválida ou com erro")
                    return m["result"]
            raise ValueError("resposta esperada do teste não chegou")

    res = rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                             "clientInfo": {"name": NOME, "version": VERSAO}}, 1)
    cab["MCP-Protocol-Version"] = res["protocolVersion"]
    rpc("notifications/initialized", {})
    cursor, total = None, 0
    for id_ in range(2, 22):
        res = rpc("tools/list", {"cursor": cursor} if cursor else {}, id_)
        ferramentas = res["tools"]
        if not isinstance(ferramentas, list):
            raise ValueError("lista de ferramentas inválida")
        total += len(ferramentas)
        cursor = res.get("nextCursor")
        if not cursor:
            return total
    raise ValueError("lista de ferramentas não terminou")


def gravar(caminho, valor):
    novo = caminho + ".novo-" + secrets.token_hex(8)
    fd = os.open(novo, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="ascii") as f:
            f.write(valor)
        os.replace(novo, caminho)
    finally:
        if os.path.exists(novo):
            os.unlink(novo)


FORM = """<!doctype html><html lang="pt-BR"><meta charset="utf-8"><title>Token do MCP do Umbrel</title>
<form method="post" autocomplete="off">
<label>Token do MCP do Umbrel <input type="password" name="t" required></label>
<button type="submit">Enviar</button></form>"""


def handler_receptor(tok, pronto, trava, prazo):
    class Receptor(HTTP):
        timeout = 20
        limite_corpo = 8192

        def _texto(self, status, texto, tipo="text/plain"):
            self._resp(status, texto.encode("utf-8"), [("Content-Type", tipo + "; charset=utf-8"),
                       ("Cache-Control", "no-store"), ("X-Robots-Tag", "noindex"),
                       ("Referrer-Policy", "no-referrer"), ("X-Content-Type-Options", "nosniff"),
                       ("Content-Security-Policy", "default-src 'none'; form-action 'self'; frame-ancestors 'none'")])

        def _receber(self):
            segmento = self.path.split("?", 1)[0].rsplit("/", 1)[-1]
            if (not secrets.compare_digest(segmento.encode("utf-8"), tok.encode("ascii"))
                    or pronto.is_set() or time.monotonic() >= prazo):
                return self._texto(404, "não")
            autorizacoes = self.headers.get_all("Authorization", [])
            try:
                bruto = self._ler_corpo() if self.command == "POST" else b""
                if len(autorizacoes) == 1:
                    valor = autorizacoes[0]
                elif not autorizacoes and self.command == "GET":
                    return self._texto(200, FORM, "text/html")
                elif not autorizacoes and self.headers.get_content_type() == "application/x-www-form-urlencoded":
                    campos = urllib.parse.parse_qs(bruto.decode("utf-8"), errors="strict", max_num_fields=32)
                    valor, = campos.get("t", [])
                else:
                    raise ValueError("envio inválido")
                auth = normalizar_token(valor)
            except (ValueError, _ErroFraming):
                return self._texto(400, "envio inválido (nada gravado)")
            except OSError:
                return
            try:
                total = mcp_ferramentas(UPSTREAM, auth)
            except Exception:
                log("teste do token do Umbrel falhou")
                return self._texto(400, "o token não abriu o MCP (nada gravado)")
            with trava:
                if pronto.is_set() or time.monotonic() >= prazo:
                    return self._texto(404, "não")
                try:
                    gravar(K_UMBREL, auth)
                except OSError:
                    log("não consegui gravar umbrel.token")
                    return self._texto(500, "não consegui guardar o token")
                pronto.set()
            self._texto(200, f"ok, token guardado; MCP com {total} ferramentas")

        do_GET = _receber
        do_POST = _receber

    return Receptor


def presente(caminho):
    return os.path.isfile(caminho) and os.path.getsize(caminho) > 0


def esperar_segredos():
    os.makedirs(SEC, mode=0o700, exist_ok=True)
    os.chmod(SEC, 0o700)
    while not presente(K_UMBREL):
        tok = secrets.token_hex(32)
        pronto, trava = threading.Event(), threading.Lock()
        prazo = time.monotonic() + 1800
        handler = handler_receptor(tok, pronto, trava, prazo)
        with Servidor(("0.0.0.0", RECEPTOR_PORTA), handler) as srv:
            thread = threading.Thread(target=srv.serve_forever, daemon=True)
            thread.start()
            log(f"faltam segredos: receptor de uso único em :{RECEPTOR_PORTA}/{tok} (vale 30 min)")
            pronto.wait(max(0, prazo - time.monotonic()))
            with trava:
                pronto.set()
            srv.shutdown()
            thread.join()
        if not presente(K_UMBREL):
            log("receptor expirou sem envio; abrindo outro")
    os.chmod(K_UMBREL, 0o600)
    avisar = time.monotonic()
    while not presente(K_RUNTIME):
        if time.monotonic() >= avisar:
            log("falta runtime.key em data/secrets (copiar dentro do Nonve)")
            avisar = time.monotonic() + 600
        time.sleep(15)
    os.chmod(K_RUNTIME, 0o600)
    log("segredos presentes (runtime.key e umbrel.token)")


def main():
    log(f"iniciando; tunnel {TUNNEL}; servidor {UPSTREAM}")
    tc = garantir_binario()
    esperar_segredos()
    srv = Servidor(("127.0.0.1", PROXY_PORTA), Proxy)
    srv.registro = abrir_registro()
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    log(f"proxy MCP em {PROXY_URL}")
    while True:
        try:
            total = mcp_ferramentas(PROXY_URL)
            log(f"teste ok: {total} ferramentas")
            break
        except Exception as e:
            log("teste do proxy falhou; nova tentativa em 60 s:", type(e).__name__)
            time.sleep(60)
    perfil = D + "/perfil.yaml"
    with open(perfil, "w") as f:
        f.write(f"""control_plane:
  tunnel_id: {TUNNEL}
  api_key: file:{K_RUNTIME}
log:
  level: warn
  format: json
health:
  listen_addr: {HEALTH}
mcp:
  server_urls:
    - channel: main
      url: {PROXY_URL}
  oauth_discovery: disabled
""")
    r = subprocess.run([tc, "doctor", "--config", perfil, "--explain"], capture_output=True, text=True, timeout=120)
    saida = r.stdout + r.stderr
    for caminho in (K_RUNTIME, K_UMBREL):
        with open(caminho, encoding="ascii") as f:
            valor = f.read().strip().removeprefix("Bearer ")
        if valor:
            saida = saida.replace(valor, "[oculto]")
    for linha in saida.splitlines():
        if linha.strip():
            log("doctor:", linha)
    log("doctor saiu com código", r.returncode, "; ligando o tunnel-client run")
    p = subprocess.Popen([tc, "run", "--config", perfil])
    cod = p.wait()
    log("tunnel-client saiu com código", cod)
    sys.exit(cod or 1)


if __name__ == "__main__":
    main()
