"""Grounded Docs no Nonve: preparação (MODO=preparar), revelação única do token (MODO=revelar) e
recebimento único do token do GitHub (MODO=receber).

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

receber (fica de pé até 60 min e sai):
Se ainda não há data/segredos-web/github.token, abre na porta 8791 um caminho aleatório de 256 bits (aparece
no log) que a portaria expõe em <PUBLIC_URL>/_github/<caminho>: um formulário com um campo de senha. O POST
recebe o token (fine-grained, só leitura), confere o formato e testa no GitHub: acesso aos metadados do
repositório, leitura do conteúdo da branch padrão e sonda sem efeito em git/refs com 403 específico de
falta de permissão, sem sinal de rate limit. Só então grava data/segredos-web/github.token
(400, uid 1000), com marcador O_EXCL (só um pedido grava).
O valor nunca vai pro log nem volta na resposta. O servidor lê o arquivo como GITHUB_TOKEN ao subir, então
depois de gravar é preciso reiniciar o app. Pra trocar: apagar github.token (e github.recebido) e reiniciar.
"""
import http.server, json, os, re, secrets, socketserver, sys, threading, time, urllib.error, urllib.parse, urllib.request

D = "/data"
WEB = D + "/segredos-web"; GATE = D + "/segredos-gate"
K_WEB = WEB + "/litellm.key"; K_GATE = GATE + "/gate.token"; REVELADO = GATE + "/revelado"
K_GH = WEB + "/github.token"; GH_RECEBIDO = GATE + "/github.recebido"
GH_REPO = os.environ.get("GITHUB_REPO", "nancmd77/papaga")
GH_FORMATO = re.compile(r"github_pat_[A-Za-z0-9_]{40,255}")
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


def gh_testar(token) -> tuple[int, str]:
    """Devolve o status dos metadados (ou do conteúdo se inconclusivo) e o resultado da leitura."""
    repo = "https://api.github.com/repos/" + GH_REPO
    st, _, dados = _gh_resposta(urllib.request.Request(repo), token)
    if st != 200:
        return st, "sem_leitura"
    branch = dados.get("default_branch") if isinstance(dados, dict) else None
    if not isinstance(branch, str) or not branch.strip():
        return st, "sem_leitura"
    try:
        ref = urllib.parse.urlencode({"ref": branch})
    except UnicodeError:
        return st, "sem_leitura"
    st_conteudo, headers, itens = _gh_resposta(urllib.request.Request(repo + "/contents/?" + ref), token)
    if st_conteudo == 200 and isinstance(itens, list) and itens:
        return st, "ok"
    mensagem = itens.get("message") if isinstance(itens, dict) else None
    if st_conteudo in (0, 429) or (st_conteudo == 403 and _gh_rate_limit(headers, mensagem)):
        return st_conteudo, "inconclusivo"
    return st, "sem_leitura"


def _gh_rate_limit(headers, mensagem):
    return (headers.get("x-ratelimit-remaining", "").strip() == "0" or "retry-after" in headers
            or (isinstance(mensagem, str) and "rate limit" in mensagem.casefold()))


def gh_escreve(token) -> tuple[str, int]:
    """Sonda escrita em Contents sem criar ref: o SHA de zeros não existe."""
    # Corpo bem formado: o GitHub pode devolver 422 antes de conferir a permissão.
    corpo = {"ref": "refs/heads/hark-sonda-sem-efeito-" + secrets.token_hex(8), "sha": "0" * 40}
    req = urllib.request.Request("https://api.github.com/repos/" + GH_REPO + "/git/refs",
                                 data=json.dumps(corpo).encode(), method="POST")
    req.add_header("Content-Type", "application/json")
    st, headers, dados = _gh_resposta(req, token)
    mensagem = dados.get("message") if isinstance(dados, dict) else None
    mensagem = mensagem.casefold() if isinstance(mensagem, str) else ""
    if (st == 403 and "resource not accessible by personal access token" in mensagem
            and not _gh_rate_limit(headers, mensagem)):
        return "sem_escrita", st
    if st in (201, 422):
        return "tem_escrita", st
    return "inconclusivo", st


def _gh_resposta(req, token):
    """Devolve (status, cabeçalhos de rate limit, JSON); nunca registra o corpo."""
    req.add_header("Authorization", "Bearer " + token)
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    req.add_header("User-Agent", "thainan-grounded-docs")
    try:
        try:
            resposta = _ABRIR(req, timeout=20)
        except urllib.error.HTTPError as e:
            resposta = e
        with resposta as r:
            st = r.status
            headers = {k.lower(): v for k, v in (r.headers or {}).items()
                       if k.lower() in ("x-ratelimit-remaining", "retry-after")}
            dados = None
            if st in (403, 429) or (st == 200 and req.get_method() == "GET"):
                limite = 8 * 1024 * 1024
                corpo = r.read(limite + 1)
                if len(corpo) <= limite:
                    try:
                        dados = json.loads(corpo)
                    except (ValueError, RecursionError):
                        pass
            return st, headers, dados
    except Exception as e:
        log("teste no GitHub falhou na rede:", type(e).__name__)
        return 0, {}, None


def receber():
    # A checagem só vale para novos envios; o token já gravado não é revalidado.
    # A sonda cobre uma operação em um repositório. É complemento à emissão de um
    # PAT fine-grained só leitura, não um atestado de todas as permissões do token.
    if os.path.exists(K_GH) and os.path.getsize(K_GH) > 0:
        log("token do GitHub já gravado (data/segredos-web/github.token); pra trocar apague ele e github.recebido e reinicie o app")
        return
    try:
        os.remove(GH_RECEBIDO)  # marcador velho sem token gravado (troca de token)
    except FileNotFoundError:
        pass
    for _ in range(60):
        if os.path.isdir(WEB) and os.path.isdir(GATE):
            break
        time.sleep(2)
    tok = secrets.token_hex(32); alvo = ("/_github/" + tok).encode(); fim = threading.Event()
    tentativas = {"n": 0}; trava = threading.Lock()
    form = ("<!doctype html><meta charset=utf-8><meta name=robots content=noindex>"
            "<title>Grounded Docs - token do GitHub</title><h1>Token do GitHub (só leitura)</h1>"
            "<form method=post autocomplete=off><label for=token>Token</label> "
            "<input type=password id=token name=token autocomplete=off required> "
            "<button type=submit id=gravar>Gravar</button></form>").encode()

    class H(http.server.BaseHTTPRequestHandler):
        timeout = 20

        def log_message(self, *a):  # sem log de acesso (o caminho é segredo)
            pass

        def responder(self, st, texto):
            b = ("<!doctype html><meta charset=utf-8><meta name=robots content=noindex>"
                 f"<title>Grounded Docs - token do GitHub</title><p id=resultado>{texto}</p>").encode() if isinstance(texto, str) else texto
            self.send_response(st)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store"); self.send_header("X-Robots-Tag", "noindex")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

        def caminho_certo(self):
            return not fim.is_set() and secrets.compare_digest(self.path.encode("utf-8", "replace"), alvo)

        def do_GET(self):
            if not self.caminho_certo():
                return self.responder(404, "nada aqui")
            self.responder(200, form)

        def do_POST(self):
            if not self.caminho_certo():
                return self.responder(404, "nada aqui")
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = 0
            if n <= 0 or n > 4096:
                return self.responder(400, "pedido inválido")
            campos = urllib.parse.parse_qs(self.rfile.read(n).decode("utf-8", "replace"))
            valor = (campos.get("token") or [""])[0].strip()
            if not GH_FORMATO.fullmatch(valor):
                return self.responder(400, "só token fine-grained (github_pat_) só leitura é aceito; nada gravado")
            with trava:
                if fim.is_set():
                    return self.responder(404, "nada aqui")
                tentativas["n"] += 1
                st, leitura = gh_testar(valor)
                if leitura == "inconclusivo":
                    return self.recusar(f"leitura de conteúdo inconclusiva (HTTP {st})",
                                        f"teste de leitura inconclusivo (rede ou rate limit) (HTTP {st}), tente depois")
                if st != 200:
                    return self.recusar(f"token recusado no teste do GitHub (HTTP {st})",
                                        f"o GitHub respondeu HTTP {st} para {GH_REPO}")
                if leitura != "ok":
                    return self.recusar("token sem leitura de conteúdo", "token sem leitura de conteúdo")
                escrita, st = gh_escreve(valor)
                if escrita == "tem_escrita":
                    return self.recusar(f"token recusado: tem escrita em Contents (HTTP {st})",
                                        "o token tem escrita em Contents. Use um token fine-grained com Contents só leitura")
                if escrita != "sem_escrita":
                    motivo = " (rate limit ou resposta desconhecida)" if st in (403, 429) else ""
                    return self.recusar(f"sonda de escrita inconclusiva{motivo} (HTTP {st})",
                                        f"teste de escrita inconclusivo{motivo} (HTTP {st}), tente depois")
                try:
                    fd = os.open(GH_RECEBIDO, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                    with os.fdopen(fd, "w") as f:
                        f.write(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
                except FileExistsError:
                    fim.set(); log("pedido extra recusado (token do GitHub já recebido)")
                    return self.responder(404, "nada aqui")
                gravar(K_GH, valor, 0o400, UID)
                fim.set()
            log(f"token do GitHub recebido ({GH_REPO}: leitura de conteúdo ok e sonda de escrita bloqueada) e gravado em data/segredos-web/github.token; reinicie o app pro servidor ler")
            self.responder(200, f"gravado: {GH_REPO}: leitura de conteúdo ok e sonda de escrita bloqueada. Reinicie o app.")

        def recusar(self, motivo, resposta):
            log(f"{motivo}; nada gravado; tentativa {tentativas['n']} de 5")
            if tentativas["n"] >= 5:
                fim.set(); log("5 tentativas recusadas; recebimento fechado")
            return self.responder(422, f"{resposta}; nada gravado")

    srv = socketserver.ThreadingTCPServer(("0.0.0.0", 8791), H); srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    log(f"recebimento único do token do GitHub aberto por 60 min: {PUBLIC_URL}/_github/{tok}")
    fim.wait(3600)
    time.sleep(2); srv.shutdown()
    if not os.path.exists(K_GH):
        log("recebimento fechou sem token gravado; reinicie o app pra abrir outro")


if __name__ == "__main__":
    modo = os.environ.get("MODO", "preparar")
    {"preparar": preparar, "revelar": revelar, "receber": receber}[modo]()
