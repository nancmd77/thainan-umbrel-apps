import os, sys, json, socket, threading, time, http.server, importlib.util, io, contextlib
# Prova do filtro: sobe o Filtro real do iniciar.py contra um servidor MCP falso local. Uso: python3 prova-filtro.py <caminho do iniciar.py>
os.environ.update(TC_VERSION="0", TC_ZIP_SHA256="0", TUNNEL_ID="t", UPSTREAM_URL="http://127.0.0.1:18081/mcp", FILTRO_PORTA="18766", DATA_DIR="/tmp/tt/d")
os.makedirs("/tmp/tt/d/secrets", exist_ok=True); open("/tmp/tt/d/secrets/gate.token","w").write("x")
spec = importlib.util.spec_from_file_location("ini", sys.argv[1]); ini = importlib.util.module_from_spec(spec); spec.loader.exec_module(ini)
vistos = []
class Up(http.server.BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def do_POST(self):
        b = self.rfile.read(int(self.headers["Content-Length"])); vistos.append(json.loads(b).get("method"))
        out = json.dumps({"jsonrpc":"2.0","id":1,"result":{}}).encode()
        self.send_response(200); self.send_header("Content-Type","application/json"); self.send_header("Content-Length",str(len(out))); self.end_headers(); self.wfile.write(out)
threading.Thread(target=http.server.ThreadingHTTPServer(("127.0.0.1",18081),Up).serve_forever,daemon=True).start()
srv = ini.Servidor(("127.0.0.1",18766), ini.Filtro); srv.timeout=None
threading.Thread(target=srv.serve_forever,daemon=True).start(); time.sleep(.3)
def raw(data, wait=3):
    s=socket.create_connection(("127.0.0.1",18766)); s.settimeout(wait); s.sendall(data)
    try: r=s.recv(4000)
    except socket.timeout: r=b"<TIMEOUT>"
    s.close(); return r.split(b"\r\n")[0]
def post(body, extra=b""):
    return raw(b"POST /mcp HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n"+extra+b"Content-Length: %d\r\n\r\n"%len(body)+body)
buf = io.StringIO()
with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
    a = post(b'{"senha":"SEGREDO-123" broken')
    c = post(b'{"jsonrpc":"2.0","id":1,"method":"tools/call","params":["remove_docs"]}')
    b1 = post(b'{"jsonrpc":"2.0","id":2,"method":"resources/read","params":{"uri":"docs://jobs"}}')
    b2 = post(b'{"jsonrpc":"2.0","id":3,"method":"prompts/get","params":{"name":"x"}}')
    b3 = post(b'{"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"remove_docs"}}')
    t0=time.time(); d = raw(b"POST /mcp HTTP/1.1\r\nHost: x\r\nContent-Length: 100\r\n\r\n{", wait=4); dt=time.time()-t0
    ok_par = post(b'{"jsonrpc":"2.0","id":5,"method":"ping"}')
    neg = raw(b"POST /mcp HTTP/1.1\r\nHost: x\r\nTransfer-Encoding: chunked\r\n\r\n-1\r\n{}", wait=4)
print("(a) json invalido ->", a, "| log contem corpo:", "SEGREDO-123" in buf.getvalue())
print("(c) params lista ->", c)
print("(b) resources/read ->", b1, "| prompts/get ->", b2, "| tools/call remove_docs ->", b3, "| upstream viu:", vistos)
print(f"(d) corpo incompleto -> {d} apos {dt:.1f}s; outra conexao em paralelo ->", ok_par)
print("(d2) chunk negativo ->", neg)
