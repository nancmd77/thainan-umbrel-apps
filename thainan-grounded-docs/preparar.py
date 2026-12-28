"""Grounded Docs no Nonve: preparação (MODO=preparar) e revelação única do token (MODO=revelar).

preparar (roda antes do servidor, como root, e sai):
1. Cria as pastas de data/ com o dono certo (o servidor roda como node, uid 1000).
2. Gera o token Bearer da portaria (data/segredos-gate/gate.token, 600, só root) se ainda não existir.
3. Garante uma chave virtual do LiteLLM só pra este app (alias grounded-docs, só o modelo EMBED_MODEL),
   criada com a chave mestra do LiteLLM, e grava em data/segredos-web/litellm.key (400, uid 1000).
   A chave mestra fica só neste contêiner; o servidor recebe só a chave virtual.
4. Autoteste do embedding pelo LiteLLM (encoding_format float, input_type, lote de 100, cache desligado)
   e grava o resultado, sem segredo nenhum, em data/logs/autoteste.json.
Nenhum segredo vai pro log. Falha no LiteLLM não impede o servidor de subir (fica anotado no log).

revelar (fica de pé até 30 min e sai):
Se o token ainda não foi revelado, abre na porta 8790 um caminho aleatório de 256 bits (aparece no log)
que a portaria expõe em <PUBLIC_URL>/_revelar/<caminho>. A primeira visita mostra o token uma vez, marca
data/segredos-gate/revelado e o processo sai. Pra revelar de novo: apagar o arquivo revelado (ou o
gate.token, que gera um token novo) e reiniciar o app.
"""
import http.server, json, os, secrets, socketserver, sys, threading, time, urllib.error, urllib.request

D = "/data"
WEB = D + "/segredos-web"; GATE = D + "/segredos-gate"
K_WEB = WEB + "/litellm.key"; K_GATE = GATE + "/gate.token"; REVELADO = GATE + "/revelado"
LITELLM = os.environ.get("LITELLM_URL", "http://thainan-litellm_web_1:4000").rstrip("/")
MODELO = os.environ.get("EMBED_MODEL", "voyage-4-large")
DIM = int(os.environ.get("EMBED_DIM", "1024"))
ALIAS = os.environ.get("KEY_ALIAS", "grounded-docs")
PUBLIC_URL = os.environ.get("PUBLIC_URL", "").rstrip("/")
UID = 1000


def log(*a):
    print("[grounded]", time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()), *a, flush=True)


class _SemRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):  # nunca reenviar a chave pra outro lugar
        return None


_ABRIR = urllib.request.build_opener(_SemRedirect).open


def chamar(metodo, caminho, chave, corpo=None, timeout=60):
    """Devolve (status, json|texto, headers). Nunca levanta por status HTTP."""
    dados = json.dumps(corpo).encode() if corpo is not None else None
    req = urllib.request.Request(LITELLM + caminho, data=dados, method=metodo)
    req.add_header("Authorization", "Bearer " + chave)
    if dados is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with _ABRIR(req, timeout=timeout) as r:
            b = r.read(); st = r.status; h = dict(r.headers)
    except urllib.error.HTTPError as e:
        b = e.read(); st = e.code; h = dict(e.headers or {})
    except Exception as e:  # rede
        return 0, type(e).__name__ + ": " + str(e)[:200], {}
    try:
        return st, json.loads(b or b"{}"), h
    except Exception:
        return st, b[:300].decode("utf-8", "replace"), h


def gravar(caminho, valor, modo, uid):
    tmp = caminho + ".novo"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(valor)
    os.chown(tmp, uid, uid); os.chmod(tmp, modo); os.replace(tmp, caminho)


def pastas():
    for p, dono, modo in [(D + "/store", UID, 0o755), (D + "/config", UID, 0o755), (D + "/logs", UID, 0o755),
                          (D + "/cron", UID, 0o755), (WEB, UID, 0o700), (GATE, 0, 0o700)]:
        os.makedirs(p, exist_ok=True); os.chown(p, dono, dono); os.chmod(p, modo)


def token_gate():
    if os.path.exists(K_GATE) and len(open(K_GATE).read().strip()) >= 32:
        log("token da portaria já existe (data/segredos-gate/gate.token)")
        return
    gravar(K_GATE, secrets.token_urlsafe(32), 0o600, 0)
    try:
        os.remove(REVELADO)
    except FileNotFoundError:
        pass
    log("token da portaria gerado (data/segredos-gate/gate.token); a revelação única abre no serviço revelador")


def esperar_litellm():
    for i in range(60):
        try:
            with _ABRIR(LITELLM + "/health/liveliness", timeout=5) as r:
                if r.status == 200:
                    return True
        except Exception:
            pass
        time.sleep(5)
    return False


def chave_virtual(mestra):
    if os.path.exists(K_WEB):
        atual = open(K_WEB).read().strip()
        st, info, _ = chamar("GET", "/key/info", atual)
        if st == 200:
            modelos = (info.get("info") or {}).get("models") if isinstance(info, dict) else None
            log(f"chave virtual {ALIAS} já existe e vale (modelos: {modelos})")
            return atual
        log(f"chave virtual guardada não vale mais (status {st}); vou criar outra")
    if not mestra:
        log("ERRO: sem LITELLM_MASTER_KEY (o app thainan-litellm está instalado?); sem chave virtual")
        return None
    st, r, _ = chamar("POST", "/key/delete", mestra, {"key_aliases": [ALIAS]})
    log(f"limpeza de chaves antigas com alias {ALIAS}: status {st}")
    corpo = {"key_alias": ALIAS, "models": [MODELO],
             "metadata": {"app": "thainan-grounded-docs", "criada_por": "preparar.py"}}
    st, r, _ = chamar("POST", "/key/generate", mestra, corpo)
    if st != 200 or not isinstance(r, dict) or not r.get("key"):
        log(f"ERRO ao criar a chave virtual: status {st} {str(r)[:300] if st != 200 else ''}")
        return None
    gravar(K_WEB, r["key"], 0o400, UID)
    log(f"chave virtual {ALIAS} criada (só o modelo {MODELO}) e gravada em data/segredos-web/litellm.key")
    return r["key"]


def embed(chave, entrada, extra):
    corpo = {"model": MODELO, "input": entrada, "encoding_format": "float",
             "cache": {"no-cache": True, "no-store": True}}
    corpo.update(extra)
    return chamar("POST", "/v1/embeddings", chave, corpo, timeout=120)


def autoteste(chave):
    res = {"quando_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "modelo": MODELO}
    st, r, _ = chamar("GET", "/v1/models", chave)
    ids = [m.get("id") for m in r.get("data", [])] if st == 200 and isinstance(r, dict) else []
    res["modelo_visivel_na_chave"] = MODELO in ids
    res["modelos_da_chave"] = ids
    if MODELO not in ids:
        log(f"ATENÇÃO: o modelo {MODELO} não aparece no LiteLLM pra esta chave (status {st}); cadastre em Models")
    for nome, extra in [("documento", {"input_type": "document"}), ("consulta", {"input_type": "query"})]:
        st, r, h = embed(chave, ["Grounded Docs: teste de embedding no Nonve."], extra)
        ok = st == 200 and isinstance(r, dict) and r.get("data")
        vet = r["data"][0].get("embedding") if ok else None
        res[nome] = {"status": st, "dim": len(vet) if isinstance(vet, list) else None,
                     "floats": isinstance(vet, list) and all(isinstance(x, (int, float)) for x in vet[:8]),
                     "cache_hit": h.get("x-litellm-cache-key") is not None,
                     "erro": None if ok else str(r)[:300]}
    st, r, _ = embed(chave, ["teste"], {"input_type": "invalido-de-proposito"})
    # Se o LiteLLM repassa input_type, a Voyage recusa o valor inválido (4xx). Se aceitar, ele foi descartado.
    res["input_type_repassado"] = 400 <= st < 500
    res["input_type_invalido_status"] = st
    lote = ["trecho %d de documentação para testar o lote máximo do app. " % i * 10 for i in range(100)]
    st, r, _ = embed(chave, lote, {"input_type": "document"})
    res["lote_100"] = {"status": st, "itens": len(r.get("data", [])) if st == 200 and isinstance(r, dict) else 0,
                       "tokens": (r.get("usage") or {}).get("total_tokens") if isinstance(r, dict) else None,
                       "erro": None if st == 200 else str(r)[:300]}
    res["ok"] = bool(res["documento"]["status"] == 200 and res["documento"]["dim"] == DIM
                     and res["consulta"]["dim"] == DIM and res["lote_100"]["itens"] == 100)
    with open(D + "/logs/autoteste.json", "w") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    os.chown(D + "/logs/autoteste.json", UID, UID)
    log("autoteste:", json.dumps(res, ensure_ascii=False))


def preparar():
    pastas()
    token_gate()
    if not esperar_litellm():
        log("ERRO: LiteLLM não respondeu em 5 min; o servidor sobe, mas sem embedding até reiniciar o app")
        return
    chave = chave_virtual(os.environ.get("LITELLM_MASTER_KEY", ""))
    if chave:
        autoteste(chave)


def revelar():
    if os.path.exists(REVELADO):
        log("token já revelado uma vez; pra revelar de novo apague data/segredos-gate/revelado e reinicie o app")
        return
    for _ in range(60):
        if os.path.exists(K_GATE):
            break
        time.sleep(2)
    tok = secrets.token_hex(32); alvo = ("/_revelar/" + tok).encode(); fim = threading.Event()

    class H(http.server.BaseHTTPRequestHandler):
        timeout = 20

        def log_message(self, *a):  # sem log de acesso (o caminho é segredo)
            pass

        def do_GET(self):
            ganhou = False
            if not fim.is_set() and secrets.compare_digest(self.path.encode("utf-8", "replace"), alvo):
                # Marcador criado de forma atômica (O_EXCL) ANTES de ler o token: com pedidos simultâneos,
                # só o primeiro cria o arquivo e recebe o token; os outros caem no 404.
                try:
                    fd = os.open(REVELADO, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                    with os.fdopen(fd, "w") as f:
                        f.write(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
                    ganhou = True
                except FileExistsError:
                    log("pedido extra na revelação recusado (token já entregue a outro pedido)")
                fim.set()
            if not ganhou:
                b = b"nada aqui\n"; self.send_response(404)
            else:
                token = open(K_GATE).read().strip()
                b = ("<!doctype html><meta charset=utf-8><meta name=robots content=noindex>"
                     "<title>Grounded Docs - token</title><h1>Token Bearer do Grounded Docs</h1>"
                     "<p>Aparece só esta vez. Salve no cofre e feche a página.</p>"
                     f"<pre id=token>{token}</pre>").encode()
                self.send_response(200)
                log("token revelado (uma vez); revelador vai sair")
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store"); self.send_header("X-Robots-Tag", "noindex")
            self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

    srv = socketserver.ThreadingTCPServer(("0.0.0.0", 8790), H); srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    log(f"revelação única aberta por 30 min: {PUBLIC_URL}/_revelar/{tok}")
    fim.wait(1800)
    time.sleep(2); srv.shutdown()
    if not fim.is_set():
        log("revelação expirou sem visita; reinicie o app pra abrir outra")


if __name__ == "__main__":
    modo = os.environ.get("MODO", "preparar")
    preparar() if modo == "preparar" else revelar()
