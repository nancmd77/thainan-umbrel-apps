#!/usr/bin/env python3
"""Supermemory PT no ChatGPT (dot) pelo Secure MCP Tunnel da OpenAI, rodando no Nonve.

1. Baixa o tunnel-client oficial (release do GitHub openai/tunnel-client) e confere o SHA256 do zip
   com o valor fixado no compose (tirado do SHA256SUMS.txt da release). Guarda em /data/bin.
2. Se faltar segredo (/data/secrets/runtime.key ou /data/secrets/sm-auth), abre um receptor de uso
   único na porta 8790, num caminho aleatório de 256 bits (aparece no log). Ele aceita UM envio com a
   chave de runtime do tunnel e a chave do Supermemory PT, testa a do Supermemory no MCP e grava as
   duas com permissão 600. Os valores nunca vão pro log.
3. Testa o MCP (initialize + tools/list) com o cabeçalho guardado e anota no log quantas e quais
   ferramentas vieram (recusa se aparecer ferramenta de apagar).
4. Escreve o perfil, roda `tunnel-client doctor --explain` e troca o processo por `tunnel-client run`.
"""
import hashlib, html, http.server, io, json, os, re, secrets, socketserver, subprocess, sys, threading, time
import urllib.parse, urllib.request, zipfile

D = os.environ.get("DATA_DIR", "/data"); SEC = D + "/secrets"; BIN = D + "/bin"
VER = os.environ["TC_VERSION"]; ZIP_SHA = os.environ["TC_ZIP_SHA256"].lower()
TUNNEL = os.environ["TUNNEL_ID"]; MCP = os.environ["MCP_URL"]
HEALTH = os.environ.get("HEALTH_ADDR", "0.0.0.0:8080")
RECEPTOR_PORTA = int(os.environ.get("RECEPTOR_PORTA", "8790"))
K_RUNTIME = SEC + "/runtime.key"; K_SM = SEC + "/sm-auth"
class _SemRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):  # nunca reenviar o Authorization pra outro lugar
        return None


_ABRIR = urllib.request.build_opener(_SemRedirect).open
PROIBIDAS = re.compile(r"delete|forget|set_profile_buckets|update_namespace|update_organization|replace_document")


def log(*a):
    print("[sm-tunel]", time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()), *a, flush=True)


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


def mcp_ferramentas(auth):
    """initialize + tools/list no MCP com o Authorization dado. Devolve a lista de nomes."""
    sessao = {}

    def rpc(metodo, params, id_):
        corpo = {"jsonrpc": "2.0", "method": metodo, "params": params}
        if id_ is not None:
            corpo["id"] = id_
        cab = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
               "Authorization": auth, "User-Agent": "thainan-supermemory-tunel/teste"}
        if sessao.get("id"):
            cab["Mcp-Session-Id"] = sessao["id"]
        req = urllib.request.Request(MCP, data=json.dumps(corpo).encode(), headers=cab, method="POST")
        with _ABRIR(req, timeout=60) as r:
            if r.headers.get("Mcp-Session-Id"):
                sessao["id"] = r.headers["Mcp-Session-Id"]
            txt = r.read().decode("utf-8", "replace")
        if id_ is None:
            return None
        for linha in txt.splitlines():
            if linha.startswith("data:"):
                txt = linha[5:].strip(); break
        return json.loads(txt)

    rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                       "clientInfo": {"name": "thainan-supermemory-tunel", "version": "1"}}, 1)
    try:
        rpc("notifications/initialized", {}, None)
    except Exception:
        pass
    nomes, cursor, i = [], None, 2
    while True:
        r = rpc("tools/list", {"cursor": cursor} if cursor else {}, i)
        nomes += [t["name"] for t in r["result"]["tools"]]
        cursor = r["result"].get("nextCursor"); i += 1
        if not cursor or i > 20:
            return nomes


def gravar(caminho, valor):
    os.makedirs(SEC, mode=0o700, exist_ok=True); os.chmod(SEC, 0o700)
    fd = os.open(caminho + ".novo", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(valor)
    os.replace(caminho + ".novo", caminho)


FORM = """<!doctype html><meta charset=utf-8><meta name=robots content=noindex><title>Supermemory no dot: chaves</title>
<form method=post autocomplete=off>
<p><label>Chave de runtime do tunnel (OpenAI) <input type=password name=k id=k autocomplete=off></label></p>
<p><label>Chave do Supermemory PT <input type=password name=s id=s autocomplete=off></label></p>
<p><button type=submit>Enviar</button></p></form>"""


def receptor():
    """Recebe as duas chaves uma vez. Volta quando as duas estão gravadas."""
    while not (os.path.exists(K_RUNTIME) and os.path.exists(K_SM)):
        tok = secrets.token_hex(32)
        pronto = threading.Event(); trava = threading.Lock(); alvo = ("/" + tok).encode()

        class H(http.server.BaseHTTPRequestHandler):
            timeout = 20  # pedido lento não segura a thread

            def _ok(self):
                return secrets.compare_digest(self.path.encode("utf-8", "replace"), alvo)

            def log_message(self, *a):  # sem log de acesso (o caminho é o token)
                pass

            def _resp(self, cod, corpo, tipo="text/plain; charset=utf-8"):
                b = corpo.encode()
                self.send_response(cod)
                self.send_header("Content-Type", tipo); self.send_header("Cache-Control", "no-store")
                self.send_header("X-Robots-Tag", "noindex"); self.send_header("Content-Length", str(len(b)))
                self.end_headers(); self.wfile.write(b)

            def do_GET(self):
                if not self._ok() or pronto.is_set():
                    return self._resp(404, "não")
                self._resp(200, FORM, "text/html; charset=utf-8")

            def do_POST(self):
                if not self._ok() or pronto.is_set():
                    return self._resp(404, "não")
                n = int(self.headers.get("Content-Length") or 0)
                if n <= 0 or n > 8192:
                    return self._resp(400, "tamanho inesperado")
                q = urllib.parse.parse_qs(self.rfile.read(n).decode("utf-8", "replace"))
                k = (q.get("k") or [""])[0].strip(); s = (q.get("s") or [""])[0].strip()
                if s.lower().startswith("bearer "):
                    s = s[7:].strip()
                if not re.fullmatch(r"sk-[A-Za-z0-9_\-]{20,300}", k):
                    return self._resp(400, "chave de runtime com formato inesperado (nada gravado)")
                if not re.fullmatch(r"[\x21-\x7e]{16,512}", s):
                    return self._resp(400, "chave do Supermemory com formato inesperado (nada gravado)")
                try:
                    nomes = mcp_ferramentas("Bearer " + s)
                except Exception as e:
                    log("teste da chave do Supermemory falhou:", type(e).__name__, getattr(e, "code", ""))
                    return self._resp(400, "a chave do Supermemory não abriu o MCP (nada gravado)")
                with trava:  # um envio só: o segundo POST, mesmo simultâneo, não grava nada
                    if pronto.is_set():
                        return self._resp(404, "não")
                    gravar(K_SM, "Bearer " + s); gravar(K_RUNTIME, k)
                    pronto.set()
                log(f"chaves recebidas e gravadas (600); MCP respondeu {len(nomes)} ferramentas")
                self._resp(200, f"ok, chaves guardadas; MCP com {len(nomes)} ferramentas")

        class S(socketserver.ThreadingMixIn, http.server.HTTPServer):
            daemon_threads = True
            allow_reuse_address = True

        srv = S(("0.0.0.0", RECEPTOR_PORTA), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        log(f"faltam chaves: receptor de uso único em :{RECEPTOR_PORTA}/{tok} (vale 30 min)")
        pronto.wait(30 * 60)
        with trava:
            pronto.set()  # janela fechada: handler atrasado não grava mais
        time.sleep(1); srv.shutdown(); srv.server_close()
        if not (os.path.exists(K_RUNTIME) and os.path.exists(K_SM)):
            log("receptor expirou sem envio; abrindo outro")


def main():
    log(f"iniciando; tunnel {TUNNEL}; MCP {MCP}")
    tc = garantir_binario()
    receptor()
    try:
        nomes = mcp_ferramentas(open(K_SM).read().strip())
        ruins = [n for n in nomes if PROIBIDAS.search(n)]
        log(f"teste MCP ok: {len(nomes)} ferramentas: {', '.join(nomes)}")
        if ruins:
            log("ATENÇÃO: o MCP expôs ferramentas de apagar/configurar; não vou abrir o túnel:", ", ".join(ruins))
            time.sleep(600); sys.exit(3)
    except Exception as e:
        # Sem conferir a lista de ferramentas o túnel não abre; o container tenta de novo em 1 min.
        log("teste MCP falhou; não abro o túnel sem conferir as ferramentas:", type(e).__name__, getattr(e, "code", ""))
        time.sleep(60); sys.exit(4)
    perfil = D + "/perfil.yaml"
    open(perfil, "w").write(f"""control_plane:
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
      url: {MCP}
  extra_headers:
    Authorization: file:{K_SM}
  oauth_discovery: disabled
""")
    r = subprocess.run([tc, "doctor", "--config", perfil, "--explain"], capture_output=True, text=True, timeout=120)
    for linha in (r.stdout + r.stderr).splitlines():
        if linha.strip():
            log("doctor:", linha)
    log("doctor saiu com código", r.returncode, "; ligando o tunnel-client run")
    os.execv(tc, [tc, "run", "--config", perfil])


if __name__ == "__main__":
    main()
