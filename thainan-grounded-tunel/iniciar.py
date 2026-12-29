#!/usr/bin/env python3
"""Grounded Docs no ChatGPT (neo) pelo Secure MCP Tunnel da OpenAI, rodando no Nonve.

1. Baixa o tunnel-client oficial (release do GitHub openai/tunnel-client) e confere o SHA256 do zip
   com o valor fixado no compose (tirado do SHA256SUMS.txt da release). Guarda em /data/bin.
2. Espera os dois segredos em /data/secrets (copiados dentro do Nonve pelo Hark, nunca pelo repo):
   runtime.key (chave restrita Tunnels Read+Use da OpenAI) e gate.token (token Bearer da portaria do
   Grounded Docs). Os valores nunca vão pro log.
3. Sobe um filtro MCP só na interface local (127.0.0.1:8766): repassa ao Grounded Docs pela rede interna
   do Umbrel (portaria thainan-grounded-docs_gate_1:8080) com o Bearer lido do arquivo e deixa passar
   só as ferramentas de leitura (LIBERADAS). tools/list volta filtrado e tools/call de qualquer outra
   ferramenta é recusado aqui, sem chegar ao servidor.
4. Testa o filtro (initialize + tools/list), escreve o perfil, roda `tunnel-client doctor --explain` e
   mantém `tunnel-client run` apontando pro filtro. Se um dos dois cair, o container sai e o Docker sobe de novo.
"""
import hashlib, http.server, io, json, os, re, socketserver, subprocess, sys, threading, time
import urllib.error, urllib.request, zipfile

D = os.environ.get("DATA_DIR", "/data"); SEC = D + "/secrets"; BIN = D + "/bin"
VER = os.environ["TC_VERSION"]; ZIP_SHA = os.environ["TC_ZIP_SHA256"].lower()
TUNNEL = os.environ["TUNNEL_ID"]; UPSTREAM = os.environ["UPSTREAM_URL"]
UP_HOST = os.environ.get("UPSTREAM_HOST", "")
HEALTH = os.environ.get("HEALTH_ADDR", "0.0.0.0:8080")
FILTRO_PORTA = int(os.environ.get("FILTRO_PORTA", "8766"))
FILTRO_URL = f"http://127.0.0.1:{FILTRO_PORTA}/mcp"
K_RUNTIME = SEC + "/runtime.key"; K_GATE = SEC + "/gate.token"
LIBERADAS = frozenset(os.environ.get(
    "FERRAMENTAS", "search_docs,read_page,list_pages,list_libraries,find_version,list_jobs,get_job_info").split(","))
MAX_CORPO = 1 << 20
MAX_LINHA_CHUNK = 1024
MAX_LINHAS_TRAILERS = 32
MAX_BYTES_TRAILERS = 8 * 1024
# Métodos que o túnel repassa (o resto volta -32601 aqui). resources/* e prompts/* ficam de fora.
METODOS = frozenset(("initialize", "ping", "tools/list", "tools/call"))
# Cabeçalhos do pedido que seguem pro servidor: estes + todo mcp-* (Mcp-Method, Mcp-Session-Id,
# MCP-Protocol-Version...; o servidor confere Mcp-Method contra o corpo). O resto, inclusive Authorization
# vindo de fora, fica.
CAB_IDA = ("content-type", "accept", "last-event-id")
CAB_VOLTA = ("cache-control",)
# Só nomes conhecidos entram no log: até um nome de cabeçalho pode carregar dados livres.
CAB_LOG = frozenset(CAB_IDA + ("host", "content-length", "transfer-encoding", "connection",
                               "mcp-method", "mcp-session-id", "mcp-protocol-version"))


def _passa(nome, fixos):
    n = nome.lower()
    return n in fixos or (n.startswith("mcp-") and n != "mcp-authorization")


class _SemRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):  # nunca reenviar o Authorization pra outro lugar
        return None


_ABRIR = urllib.request.build_opener(_SemRedirect, urllib.request.ProxyHandler({})).open


def log(*a):
    print("[grounded-tunel]", time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()), *a, flush=True)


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


def esperar_segredos():
    avisado = 0
    while True:
        falta = [os.path.basename(k) for k in (K_RUNTIME, K_GATE) if not (os.path.exists(k) and os.path.getsize(k) > 0)]
        if not falta:
            break
        if time.time() - avisado > 600:
            log("faltam segredos em data/secrets:", ", ".join(falta), "(copiar dentro do Nonve; ver README da loja)")
            avisado = time.time()
        time.sleep(15)
    try:
        os.chmod(SEC, 0o700)
        for k in (K_RUNTIME, K_GATE):
            os.chmod(k, 0o600)
    except OSError as e:
        log("aviso: não consegui ajustar permissões:", type(e).__name__)
    log("segredos presentes (runtime.key e gate.token)")


def bearer():
    with open(K_GATE) as f:
        t = f.read().strip()
    if t.lower().startswith("bearer "):
        t = t[7:].strip()
    return "Bearer " + t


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
    return json.dumps(msgs[0], ensure_ascii=False).encode() if msgs else b""


def erro_rpc(id_, msg, codigo=-32601):
    return {"jsonrpc": "2.0", "id": id_, "error": {"code": codigo, "message": msg}}


class _ErroFraming(Exception):
    def __init__(self, status=400):
        super().__init__(status)
        self.status = status


class Filtro(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 30  # só leitura/escrita no socket do cliente; a espera pelo servidor usa o timeout=170 do urlopen

    def log_message(self, *a):
        pass

    def _resp(self, cod, corpo=b"", tipo="application/json", extra=None):
        if cod >= 400 and not (cod == 405 and self.command in ("GET", "DELETE")):
            nomes_cab = ",".join(sorted(CAB_LOG.intersection(k.lower() for k in self.headers.keys())))
            comando = self.command if self.command in ("POST", "GET", "DELETE") else "-"
            caminho = self.path.split("?", 1)[0]
            caminho = caminho if caminho in ("/mcp", "/saude") else "-"
            log(f"{comando} {caminho[:40]} -> {cod}; cabeçalhos: {nomes_cab}; "
                f"método: {getattr(self, '_metodo', '-')}; resposta: {len(corpo)} bytes")
        self.send_response(cod)
        if corpo:
            self.send_header("Content-Type", tipo)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(corpo)))
        self.end_headers()
        if corpo:
            self.wfile.write(corpo)

    def do_GET(self):
        if self.path == "/saude":
            return self._resp(200, b"ok\n", "text/plain")
        # Servidor sem estado: sem stream de notificações por GET.
        self._resp(405, extra={"Allow": "POST"})

    def do_DELETE(self):
        self._resp(405, extra={"Allow": "POST"})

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
            if len(corpo) + tamanho > MAX_CORPO:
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
        if tamanho > MAX_CORPO:
            raise _ErroFraming(413)
        return self._ler_exato(tamanho)

    def do_POST(self):
        self._metodo = "-"
        if self.path.split("?")[0] != "/mcp":
            return self._resp(404)
        try:
            bruto = self._ler_corpo()
        except _ErroFraming as e:
            self.close_connection = True
            return self._resp(e.status, extra={"Connection": "close"})
        except OSError:
            self.close_connection = True
            return
        try:
            pedido = json.loads(bruto) if bruto else {}
        except ValueError:
            return self._resp(400, json.dumps(erro_rpc(None, "JSON inválido", -32700)).encode())
        if not isinstance(pedido, dict):
            return self._resp(400, json.dumps(erro_rpc(None, "lote não suportado", -32600)).encode())
        metodo = pedido.get("method")
        notificacao = isinstance(metodo, str) and metodo.startswith("notifications/")
        if notificacao:
            self._metodo = "notifications/*"
            if "id" in pedido:
                return self._resp(400, montar([erro_rpc(None, "notificação com id", -32600)], "json"))
        elif not isinstance(metodo, str) or metodo not in METODOS:
            log("método recusado")
            return self._resp(200, json.dumps(erro_rpc(pedido.get("id"), f"método não liberado neste túnel: {str(metodo)[:60]}")).encode())
        else:
            self._metodo = metodo
        if pedido.get("jsonrpc") != "2.0" or (not notificacao and type(pedido.get("id")) not in (str, int)):
            return self._resp(400, montar([erro_rpc(None, "envelope JSON-RPC inválido", -32600)], "json"))
        if notificacao and "params" in pedido and not isinstance(pedido["params"], dict):
            return self._resp(400, montar([erro_rpc(None, "params inválidos para notificação", -32602)], "json"))
        if metodo == "tools/call":
            params = pedido.get("params")
            if not isinstance(params, dict) or not isinstance(params.get("name"), str):
                return self._resp(200, json.dumps(erro_rpc(pedido.get("id"), "params inválidos para tools/call", -32602)).encode())
            nome = params["name"]
            if nome not in LIBERADAS:
                log("tools/call recusado")
                return self._resp(200, json.dumps(erro_rpc(pedido.get("id"), f"ferramenta não liberada neste túnel: {nome}")).encode())
        cab = {k: v for k, v in self.headers.items() if _passa(k, CAB_IDA)}
        cab["Authorization"] = bearer()
        cab["User-Agent"] = "thainan-grounded-tunel/1"
        if UP_HOST:
            cab["Host"] = UP_HOST
        req = urllib.request.Request(UPSTREAM, data=bruto, headers=cab, method="POST")
        try:
            with _ABRIR(req, timeout=170) as r:
                st, tipo, corpo = r.status, r.headers.get("Content-Type", ""), r.read()
                volta = {k: v for k, v in r.headers.items() if _passa(k, CAB_VOLTA)}
        except urllib.error.HTTPError as e:
            st, tipo, corpo, volta = e.code, e.headers.get("Content-Type", ""), e.read(), {}
            if st == 401:
                log("servidor recusou o token da portaria (401): gate.token desatualizado?")
        except Exception as e:
            log("servidor fora:", type(e).__name__)
            return self._resp(502, json.dumps(erro_rpc(pedido.get("id"), "Grounded Docs fora do ar", -32603)).encode())
        if metodo == "tools/list" and st == 200 and corpo:
            try:
                msgs, fmt = mensagens(corpo, tipo)
                for m in msgs:
                    res = m.get("result") if isinstance(m, dict) else None
                    if isinstance(res, dict) and isinstance(res.get("tools"), list):
                        res["tools"] = [t for t in res["tools"] if t.get("name") in LIBERADAS]
                corpo = montar(msgs, fmt)
            except Exception as e:
                log("não consegui filtrar tools/list; recusando:", type(e).__name__)
                return self._resp(502, json.dumps(erro_rpc(pedido.get("id"), "falha ao filtrar ferramentas", -32603)).encode())
        self._resp(st, corpo, tipo or "application/json", volta)


class Servidor(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def rpc(metodo, params, id_):
    corpo = {"jsonrpc": "2.0", "method": metodo, "params": params}
    if id_ is not None:
        corpo["id"] = id_
    req = urllib.request.Request(FILTRO_URL, data=json.dumps(corpo).encode(), method="POST", headers={
        "Content-Type": "application/json", "Accept": "application/json, text/event-stream"})
    with _ABRIR(req, timeout=60) as r:
        tipo, txt = r.headers.get("Content-Type", ""), r.read()
    if id_ is None:
        return None
    msgs, _ = mensagens(txt, tipo)
    return msgs[-1]


def testar_filtro():
    rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                       "clientInfo": {"name": "thainan-grounded-tunel", "version": "1"}}, 1)
    try:
        rpc("notifications/initialized", {}, None)
    except Exception:
        pass
    nomes = [t["name"] for t in rpc("tools/list", {}, 2)["result"]["tools"]]
    recusa = rpc("tools/call", {"name": "remove_docs", "arguments": {"library": "x"}}, 3)
    return nomes, "error" in recusa


def main():
    log(f"iniciando; tunnel {TUNNEL}; servidor {UPSTREAM}; liberadas: {', '.join(sorted(LIBERADAS))}")
    tc = garantir_binario()
    esperar_segredos()
    srv = Servidor(("127.0.0.1", FILTRO_PORTA), Filtro)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    log(f"filtro MCP em {FILTRO_URL}")
    while True:
        try:
            nomes, recusou = testar_filtro()
            extras = [n for n in nomes if n not in LIBERADAS]
            if extras or not nomes or not recusou:
                log("filtro NÃO está seguro; não abro o túnel:", extras, len(nomes), recusou)
                time.sleep(600); sys.exit(3)
            log(f"teste ok: {len(nomes)} ferramentas visíveis ({', '.join(nomes)}); remove_docs recusado")
            break
        except Exception as e:
            log("teste do filtro falhou (Grounded fora?); nova tentativa em 60 s:", type(e).__name__, getattr(e, "code", ""))
            time.sleep(60)
    perfil = D + "/perfil.yaml"
    with open(perfil, "w") as f:
        f.write(f"""control_plane:
  tunnel_id: {TUNNEL}
  api_key: file:{K_RUNTIME}
log:
  level: info
  format: json
health:
  listen_addr: {HEALTH}
mcp:
  server_urls:
    - channel: main
      url: {FILTRO_URL}
  oauth_discovery: disabled
""")
    r = subprocess.run([tc, "doctor", "--config", perfil, "--explain"], capture_output=True, text=True, timeout=120)
    for linha in (r.stdout + r.stderr).splitlines():
        if linha.strip():
            log("doctor:", linha)
    log("doctor saiu com código", r.returncode, "; ligando o tunnel-client run")
    p = subprocess.Popen([tc, "run", "--config", perfil])
    cod = p.wait()
    log("tunnel-client saiu com código", cod)
    sys.exit(cod or 1)


if __name__ == "__main__":
    main()
