#!/usr/bin/env python3
"""Robô do radar de notícias do {N0SS0_CLUB3} (protótipo, roda no sandbox).

Etapas: coleta (fontes.yaml) -> janela de tempo -> dedupe por URL e título parecido -> nota heurística ->
triagem por IA (tema, relevância, novidade, caça-clique, duplicatas) -> escolhe as 15 do dia equilibrando
temas -> lê as matérias (texto, og, vídeo, repo) -> escreve título+resumo próprios no tom -> confere
(links só das fontes, sem frase copiada, fatos batendo com o texto) -> grava saida/radar-AAAA-MM-DD.json e .md.

Modo hora (padrão, roda no minuto 5 de cada hora no Nonve): o feed do dia é estável. Post publicado não sai
nem muda de posição; vaga livre só entra com nota >= 7 (>= 6 a partir das 22h de Brasília); só se escreve
texto pra notícia que entra; triagem fica em cache por URL (só item novo vai pra IA).
Modo dia (protótipo): escolhe as 15 de uma vez com nota >= 5,5.

Brief (desde 24/12/2026): um arquivo de texto (RADAR_BRIEF, /data/brief.md no Nonve) guia temas, tom, o que entra e o que
não entra, as consultas da busca ("## Buscas") e os domínios evitados ("## Evitar fontes"). Relido a cada rodada.
Busca: descoberta pelo FreeLLMAPI do Nonve (coleta.a_busca), inclusive os posts dos subs do Reddit.
Gosto: post escondido (rota POST /esconder do app) vira sinal negativo; os que ficam, sinal fraco positivo; um resumo
curto do gosto entra na triagem.

Uso: python radar.py [--modo hora|dia] [--max 15] [--janela-h 30] [--saida DIR] [--estado ARQ] [--so-busca | --so-clube]
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import math
import os
import re
import signal
import sqlite3
import sys
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from zoneinfo import ZoneInfo

INICIO_PROCESSO = time.monotonic()

import yaml  # noqa: E402
from rapidfuzz import fuzz  # noqa: E402

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)
import coleta  # noqa: E402
import llm  # noqa: E402

BRT = ZoneInfo("America/Sao_Paulo")

TEMAS = {
    "ia": ("novidades em IA", "🤖"),
    "placas": ("placas de vídeo", "🎮"),
    "gta6pc": ("GTA 6 no PC", "🌴"),
    "discord": ("Discord", "💬"),
    "steam": ("Steam", "🚂"),
    "epic": ("Epic Games", "🎁"),
    "jogospc": ("jogos no PC", "🖥️"),
    "hypados": ("lançamentos hypados", "🔥"),
    "windows": ("Windows e otimizações", "🪟"),
}

STOP = set("""a o os as de da do das dos e em no na nos nas um uma para pra por com que se ao à the a an of to in on
for and or is are was with by at from as its it this that new how why what your you will after over into""".split())


# >>> regras-radar (nan 31/12/2026 22:04, cartão pagina-bio#403; bloco igual no radar.py e na rota /api/publicar)
REGRA_HORAS = 72
REGRA_FUTURO_H = 2
REGRA_VAGA = re.compile(
    r"(?<!\w)(confira|veja|saiba|entenda|descubra|clique)(?!\w)|você não vai acreditar|vai te surpreender"
    r"|pode mudar tudo|o que (?:se )?sabe(?:mos)?|tudo (?:o )?que (?:você precisa saber|sabemos)|\.\.\.|…",
    re.IGNORECASE)


REGRA_ABREV = re.compile(
    r"(?<!\w)(jan|fev|mar|abr|mai|jun|jul|ago|set|out|nov|dez|ex|etc|aprox|sr|sra|dr|dra|vs|pág|nº|núm|jr|inc|ltd)\.(?=\s+\S)",
    re.IGNORECASE)


def regra_frases(texto):
    """Conta as frases do resumo (link markdown conta pelo texto; código inline e abreviação não quebram frase;
    aspas ou parêntese depois do ponto não escondem o fim da frase)."""
    t = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", str(texto or ""))
    t = re.sub(r"`[^`]*`", "x", t)
    t = REGRA_ABREV.sub(r"\1", t)
    partes = re.split(r"""(?<=[.!?…])["'”’»)\]]*\s+""", t.strip())
    return sum(1 for p in partes if re.search(r"\w", p))


def regra_motivo(post, referencia):
    """None se o post cumpre as regras do radar; senão, o motivo curto do descarte.
    referencia = instante da publicação (o fato vale até 72 h antes dela)."""
    if not isinstance(post, dict):
        return "post inválido"
    tema = post.get("tema")
    if not isinstance(tema, str) or tema not in TEMAS:
        return "tema fora da lista"
    titulo = post.get("titulo") if isinstance(post.get("titulo"), str) else ""
    # número com ponto ou vírgula (versão, preço) conta como uma palavra só
    if len(re.findall(r"\w+(?:[.,]\w+)*", titulo)) < 4:
        return "manchete vaga (menos de 4 palavras)"
    if "?" in titulo or "!" in titulo:
        return "manchete vaga (pergunta ou exclamação)"
    if REGRA_VAGA.search(titulo):
        return "manchete vaga"
    n = regra_frases(post.get("resumo"))
    if n < 2 or n > 3:
        return f"resumo com {n} frase(s), precisa de 2 ou 3"
    try:
        quando = datetime.fromisoformat(post.get("data"))
    except (TypeError, ValueError):
        return "sem data do fato"
    if quando.tzinfo is None:
        quando = quando.replace(tzinfo=BRT)
    if referencia.tzinfo is None:
        referencia = referencia.replace(tzinfo=BRT)
    if quando > referencia + timedelta(hours=REGRA_FUTURO_H):
        return "data do fato no futuro"
    if referencia - quando > timedelta(hours=REGRA_HORAS):
        return f"fato com mais de {REGRA_HORAS} h"
    return None


def regra_referencia(post, agora):
    """Instante de referência: a publicação no radar (publicado_em) ou agora, se ainda não foi publicado."""
    try:
        r = datetime.fromisoformat(post.get("publicado_em"))
    except (TypeError, ValueError, AttributeError):
        return agora
    return r if r.tzinfo else r.replace(tzinfo=BRT)
# <<< regras-radar


# ---------------- helpers ----------------
def norm_titulo(t: str) -> str:
    t = unicodedata.normalize("NFKD", t.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub(r"[^\w\s.]", " ", t)
    return " ".join(w for w in t.split() if w not in STOP)


def parecido(a: str, b: str) -> bool:
    na, nb = norm_titulo(a), norm_titulo(b)
    if not na or not nb or min(len(na.split()), len(nb.split())) < 4:
        return na == nb
    sa, sb = set(na.split()), set(nb.split())
    jac = len(sa & sb) / len(sa | sb)
    return fuzz.token_set_ratio(na, nb) >= 88 or jac >= 0.6


FRACOS = re.compile(r"msn\.com|sportstiger|indiatimes|yahoo\.com|newsbreak|aol\.com|dailymotion|benzinga|ndtv|"
                    r"timesnownews|hindustantimes|economictimes|news18|financialexpress|akamaihd\.net")


def melhor_item(itens):
    return max(itens, key=lambda x: (x["oficial"], not FRACOS.search(x["url"]), x["peso"], len(x["resumo_fonte"])))


def dominio(u: str) -> str:
    return urlparse(u).netloc.lower().removeprefix("www.")


def limpa_url(u):
    from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
    p = urlsplit(u)
    q = [(k, v) for k, v in parse_qsl(p.query) if not coleta.RASTREIO.match(k.lower())]
    return urlunsplit((p.scheme, p.netloc, p.path, urlencode(q), ""))


def iso_brt(d):
    return d.astimezone(BRT).isoformat(timespec="minutes") if d else None


# ---------------- brief (arquivo editável pelo nan) ----------------
BRIEF = {"texto": "", "buscas": [], "evitar": set(), "arquivo": None}


def ler_brief(caminho):
    """Lê o brief: texto de instrução (sem as seções de máquina), consultas (tema, consulta) e domínios evitados."""
    if not caminho or not os.path.exists(caminho):
        print(f"[brief] não achei {caminho}; seguindo sem brief")
        return BRIEF
    txt = open(caminho, encoding="utf-8").read()
    secoes, atual = {}, "_topo"
    for linha in txt.splitlines():
        m = re.match(r"^##\s+(.+?)\s*$", linha)
        if m:
            atual = m.group(1).strip().lower()
            secoes[atual] = []
            continue
        secoes.setdefault(atual, []).append(linha)
    buscas = []
    for l in secoes.get("buscas", []):
        m = re.match(r"^\s*[-*]\s*([a-z0-9]+)\s*:\s*(.+?)\s*$", l)
        if m and m.group(1) in TEMAS:
            buscas.append((m.group(1), m.group(2)))
    evitar = set()
    for l in secoes.get("evitar fontes", []):
        m = re.match(r"^\s*[-*]\s*(?:https?://)?(?:www\.)?([a-z0-9.-]+\.[a-z]{2,})", l.strip().lower())
        if m:
            evitar.add(m.group(1))
    instr = []
    for nome, linhas in secoes.items():
        if nome in ("buscas", "evitar fontes"):
            continue
        instr.append(("" if nome == "_topo" else f"## {nome}\n") + "\n".join(linhas).strip())
    BRIEF.update(texto="\n\n".join(i for i in instr if i.strip())[:6000], buscas=buscas, evitar=evitar, arquivo=caminho)
    coleta.EVITAR.clear(); coleta.EVITAR.update(evitar)
    print(f"[brief] {caminho}: {len(BRIEF['texto'])} caracteres de instrução, {len(buscas)} consultas, {len(evitar)} domínios evitados")
    return BRIEF


def com_brief(sistema, papel):
    if not BRIEF["texto"]:
        return sistema
    return (sistema + f"\n\nBRIEF DO NAN ({papel}). Ele é a palavra final sobre temas, tom, o que entra e o que não entra;"
            " se algo acima conflitar com o brief, siga o brief (mas nunca invente fato nem link):\n" + BRIEF["texto"])


# ---------------- gosto (aprendido pelo esconder) ----------------
GOSTO = {"resumo": "", "escondidos": 0}


def post_id(dia, url):
    return f"{dia}-{hashlib.sha1(coleta.url_canonica(url).encode()).hexdigest()[:8]}"


def eventos_esconder(arquivo):
    """Eventos gravados pela rota POST /esconder (um JSON por linha). O último evento de cada post vale."""
    estado = {}
    if arquivo and os.path.exists(arquivo):
        for l in open(arquivo, encoding="utf-8"):
            try:
                e = json.loads(l)
                estado[e["id"]] = e
            except Exception:
                continue
    return {k: v for k, v in estado.items() if v.get("acao", "esconder") == "esconder"}


def aplicar_ocultos(saida, ocultos):
    for p in saida.get("posts", []):
        p["oculto"] = p.get("id") in ocultos


SIS_GOSTO = """Você resume o gosto do nan para o radar de notícias do clube, a partir do que ele ESCONDEU do feed
(sinal forte de que não quer aquilo) e do que FICOU publicado (sinal fraco de que serve). Escreva até 500 caracteres,
em tópicos curtos, dizendo o que evitar e o que preferir (assunto, tipo de notícia, fonte), sem citar título inteiro.
Se o padrão não estiver claro, diga só o que dá pra afirmar. Responda JSON {"resumo": "..."}."""


def atualizar_gosto(db, ocultos, saida_dir):
    """Refaz o resumo do gosto só quando o conjunto de escondidos muda (1 chamada de IA)."""
    db.execute("create table if not exists gosto (k text primary key, resumo text, assinatura text, quando text)")
    GOSTO["escondidos"] = len(ocultos)
    if not ocultos:
        GOSTO["resumo"] = ""
        return
    ass = hashlib.sha1(json.dumps(sorted(ocultos), ensure_ascii=False).encode()).hexdigest()
    row = db.execute("select resumo, assinatura from gosto where k='g'").fetchone()
    if row and row[1] == ass:
        GOSTO["resumo"] = row[0]
        return
    neg = [{"tema": e.get("tema"), "titulo": e.get("titulo"), "fonte": e.get("fonte")} for e in
           sorted(ocultos.values(), key=lambda e: e.get("quando", ""))[-30:]]
    pos = []
    lim = (datetime.now(BRT) - timedelta(days=14)).strftime("%Y-%m-%d")
    for nome in sorted(os.listdir(saida_dir), reverse=True):
        m = re.match(r"radar-(\d{4}-\d{2}-\d{2})\.json$", nome)
        if not m or m.group(1) < lim:
            continue
        try:
            for p in json.load(open(os.path.join(saida_dir, nome))).get("posts", []):
                if p.get("id") not in ocultos:
                    pos.append({"tema": p.get("tema"), "titulo": p.get("titulo")})
        except Exception:
            continue
    try:
        out = llm.chat_json(SIS_GOSTO, "ESCONDEU:\n" + json.dumps(neg, ensure_ascii=False) +
                            "\n\nFICOU (sinal fraco):\n" + json.dumps(pos[:40], ensure_ascii=False))
        resumo = str(out.get("resumo") or "")[:600]
    except Exception as e:  # noqa
        print(f"[gosto] falhou ao resumir: {e}")
        resumo = row[0] if row else ""
    db.execute("insert or replace into gosto values ('g', ?, ?, ?)", (resumo, ass, datetime.now(BRT).isoformat()))
    db.commit()
    GOSTO["resumo"] = resumo
    print(f"[gosto] resumo refeito ({len(ocultos)} escondidos): {resumo[:200]}")


# ---------------- estado (sqlite) ----------------
def abrir_estado(caminho):
    db = sqlite3.connect(caminho)
    db.execute("create table if not exists visto (url text primary key, titulo text, primeira_vez text)")
    db.execute("create table if not exists publicado (dia text, url text, titulo text, oculto int default 0, "
               "primary key (dia, url))")
    db.execute("create table if not exists triagem (url text primary key, json text, quando text)")
    return db


# ---------------- 1. coleta ----------------
def motores_txt():
    u = coleta.BUSCA_USO
    if not u:
        return "nenhum (buscas do cache)"
    return ", ".join(f"{m.removesuffix('-search')} {v['ok']}/{v['chamadas']} ok, {v['itens']} itens"
                     for m, v in sorted(u.items(), key=lambda kv: -kv[1]["itens"])) + f" ({len(u)} motores)"


def jobs_busca():
    return [{"nome": f"Busca: {q}", "tipo": "busca", "q": q, "tema": t, "peso": 0.9, "descoberta": True}
            for t, q in BRIEF["buscas"]]


def coletar(fontes: dict):
    jobs = [dict(f, tema=t) for t, fs in fontes.items() if not t.startswith("_") for f in fs] + jobs_busca()
    saude = []

    def um(f):
        t0 = time.time()
        err = None
        # o túnel do exit node às vezes derruba a conexão: tenta de novo (busca: o adaptador já tenta os motores)
        for tentativa in range(1 if f["tipo"] == "busca" else 3):
            try:
                its = coleta.coletar_fonte(f)
                return f, its, "ok", None, time.time() - t0
            except Exception as e:  # uma fonte quebrada nunca derruba as outras
                err = str(e)[:160]
                if "bloqueado" in err or "vazia" in err:
                    break
                time.sleep(3 * (tentativa + 1))
        return f, [], "falha", err, time.time() - t0

    itens = []
    with ThreadPoolExecutor(8) as ex:
        for f, its, st, err, dt in ex.map(um, jobs):
            s = {"fonte": f["nome"], "tema": f["tema"], "status": st, "itens": len(its), "erro": err,
                 "segundos": round(dt, 1)}
            if f["tipo"] == "busca":
                s["obs"] = coleta.BUSCA_STATUS.get(f["q"])
            saude.append(s)
            itens += its
    return itens, saude


# ---------------- 2. janela + dedupe ----------------
def filtrar_janela(itens, db, janela_h):
    agora = coleta.agora()
    lim = agora - timedelta(hours=janela_h)
    out = []
    for it in itens:
        if not it["url"] or not it["titulo"] or coleta.evitado(it["url"]):
            continue
        can = coleta.url_canonica(it["url"])
        it["url_canonica"] = can
        row = db.execute("select primeira_vez from visto where url=?", (can,)).fetchone()
        if not row:
            db.execute("insert into visto values (?,?,?)", (can, it["titulo"], agora.isoformat()))
            primeira = agora
        else:
            primeira = datetime.fromisoformat(row[0])
        it["primeira_vez"] = primeira
        ref = it["data"]
        if it["extra"].get("estado") == "grátis agora":
            ref = agora  # promoção ativa conta como fato do dia
        if it["fonte"].startswith("GitHub"):
            criado = datetime.fromisoformat(it["extra"]["criado"])
            # repo só vira notícia se é novo (14 dias) ou tem tração, e se mexeu nas últimas 48 h
            if not (ref and ref > agora - timedelta(hours=48) and (criado > agora - timedelta(days=14) or it["social"] >= 50)):
                continue
            ref = max(criado, agora - timedelta(hours=24))
        if ref is None:
            # sem data (página raspada): só vale se apareceu pela primeira vez agora e não é a carga inicial
            continue
        if ref > agora + timedelta(hours=2) or ref < lim:
            continue
        it["ref"] = ref
        out.append(it)
    db.commit()
    return out


def agrupar(itens):
    """Agrupa por URL canônica e título parecido. Cada grupo vira um post com várias fontes."""
    grupos = []
    por_url = {}
    for it in sorted(itens, key=lambda i: (-i["peso"], i["ref"])):
        g = por_url.get(it["url_canonica"])
        if g is None:
            for gg in grupos:
                if any(parecido(it["titulo"], x["titulo"]) for x in gg["itens"]):
                    g = gg
                    break
        if g is None:
            g = {"itens": [], "temas": set()}
            grupos.append(g)
        if all(x["url_canonica"] != it["url_canonica"] for x in g["itens"]):
            g["itens"].append(it)
        g["temas"].add(it["tema"])
        por_url[it["url_canonica"]] = g
    for i, g in enumerate(grupos):
        g["id"] = f"g{i}"
        g["principal"] = melhor_item(g["itens"])
    return grupos


def nota_heuristica(g, agora):
    p = g["principal"]
    idade_h = max(0.0, (agora - min(x["ref"] for x in g["itens"])).total_seconds() / 3600)
    recencia = 0.5 ** (idade_h / 18)
    dominios = {dominio(x["url"]) for x in g["itens"]}
    cobertura = 1 + 0.35 * (len(dominios) - 1)
    social = 1 + 0.08 * math.log10(1 + max(x["social"] for x in g["itens"]))
    return round(max(x["peso"] for x in g["itens"]) * recencia * cobertura * social * (1.15 if p["oficial"] else 1), 3)


# ---------------- 3. triagem por IA ----------------
SIS_TRIAGEM = """Você faz a triagem do radar de notícias de uma comunidade brasileira de gamers de PC e montagem de setup
(o {N0SS0_CLUB3}). Os temas do radar são:
ia = novidades em IA (modelos, ferramentas e recursos que a pessoa pode usar; não política/regulação genérica)
placas = placas de vídeo Nvidia e AMD, incluindo drivers (Game Ready, Studio, Adrenalin), lançamentos, preços, bugs
gta6pc = GTA 6 no PC: versão oficial de PC, ports, recompilação/decompilação, repositórios, desempenho
discord = Discord (recursos novos, mudanças, quedas grandes, políticas que afetam usuários)
steam = Steam (cliente, loja, promoções oficiais, Steam Deck/Frame, regras)
epic = Epic Games Store (jogos grátis, loja, lançamentos)
jogospc = jogos no PC (patches importantes, desempenho, ports, mods, lançamentos já disponíveis)
hypados = lançamentos hypados (jogos muito aguardados: datas, trailers relevantes, adiamentos)
windows = Windows e otimizações (atualizações, bugs, ajustes de desempenho, personalização da área de trabalho)
fora = não serve para nenhum tema

Para cada item, devolva JSON {"itens":[{"id":..., "tema":..., "relevancia":0-10, "novidade":0-10,
"caca_clique":true/false, "tipo":"noticia|lancamento|atualizacao|guia|lista|oferta|opiniao|codigos|patrocinado|rumor",
"mesmo_fato_que": id ou null, "motivo":"até 12 palavras"}]}
relevancia = quanto isso importa para quem joga no PC e cuida do setup no Brasil hoje (10 = todo mundo precisa saber).
novidade = é fato novo e concreto (10) ou repetição, resumo de ano, lista, guia atemporal, códigos de resgate (0-3).
mesmo_fato_que = id de outro item da lista que noticia exatamente o mesmo fato (senão null).
Seja duro: ofertas de produto aleatórias, listas, guias, códigos de jogo, análises de opinião e tretas sem efeito prático
ficam com relevancia baixa. Não invente nada; julgue só pelo título e trecho dados."""


def triar(grupos, por_tema=40, lote=45, db=None):
    por_t = {}
    for g in grupos:
        t = g["principal"]["tema"]
        por_t.setdefault(t, []).append(g)
    cands = []
    for t, gs in por_t.items():
        cands += sorted(gs, key=lambda g: -g["h"])[:por_tema]
    res = {}
    novos = cands
    if db is not None:  # cache: título já triado em outra rodada não volta pra IA
        novos = []
        for g in cands:
            row = db.execute("select json from triagem where url=?", (g["principal"]["url_canonica"],)).fetchone()
            if row:
                r = json.loads(row[0]); r["id"] = g["id"]; r["cache"] = True
                res[g["id"]] = r
            else:
                novos.append(g)
    lotes = [novos[i:i + lote] for i in range(0, len(novos), lote)]

    def faz(lt):
        linhas = []
        for g in lt:
            p = g["principal"]
            fontes = ", ".join(sorted({x["fonte"] for x in g["itens"]}))
            linhas.append(json.dumps({"id": g["id"], "tema_da_fonte": p["tema"], "titulo": p["titulo"],
                                      "trecho": p["resumo_fonte"][:280], "fontes": fontes,
                                      "data": iso_brt(p["ref"])}, ensure_ascii=False))
        sis = com_brief(SIS_TRIAGEM, "o que entra e o que não entra")
        if GOSTO["resumo"]:
            sis += ("\n\nGOSTO DO NAN, aprendido com o que ele escondeu do feed (pese na relevância; não é regra absoluta):\n"
                    + GOSTO["resumo"])
        return llm.chat_json(sis, "Itens:\n" + "\n".join(linhas))

    with ThreadPoolExecutor(4) as ex:
        for out in ex.map(faz, lotes):
            for r in out.get("itens", []):
                res[r["id"]] = r
    if db is not None:
        por_id = {g["id"]: g for g in novos}
        agora = coleta.agora().isoformat()
        for gid, r in res.items():
            if gid in por_id:
                db.execute("insert or replace into triagem values (?,?,?)",
                           (por_id[gid]["principal"]["url_canonica"], json.dumps(r, ensure_ascii=False), agora))
        db.commit()
    return cands, res


def fundir_duplicatas(cands, tri):
    por_id = {g["id"]: g for g in cands}
    for gid, r in tri.items():
        alvo = r.get("mesmo_fato_que")
        if alvo and alvo in por_id and gid in por_id and alvo != gid:
            a, b = por_id[alvo], por_id[gid]
            if a is b:
                continue
            for x in b["itens"]:
                if all(x["url_canonica"] != y["url_canonica"] for y in a["itens"]):
                    a["itens"].append(x)
            a["principal"] = melhor_item(a["itens"])
            b["fundido_em"] = alvo
    return [g for g in cands if not g.get("fundido_em")]


SIS_FATOS = """Abaixo estão manchetes já aprovadas para um radar de notícias. Agrupe as que tratam do MESMO fato
(mesmo acontecimento, mesmo produto/versão/incidente), mesmo que em idiomas ou ângulos diferentes. Desdobramentos
diretos do mesmo caso (ex.: port removido do GitHub e port voltando em outro lugar) contam como o mesmo fato.
Responda JSON {"grupos": [[id, id, ...], ...]} só com grupos de 2 ou mais ids."""


def agrupar_fatos(aprovados, n=45):
    top = aprovados[:n]
    linhas = [json.dumps({"id": g["id"], "tema": g["tema"], "titulo": g["principal"]["titulo"][:160]}, ensure_ascii=False)
              for g in top]
    try:
        out = llm.chat_json(SIS_FATOS, "\n".join(linhas))
    except Exception:
        return aprovados
    por_id = {g["id"]: g for g in top}
    removidos = set()
    for grupo in out.get("grupos", []):
        gs = [por_id[i] for i in grupo if i in por_id and i not in removidos]
        if len(gs) < 2:
            continue
        gs.sort(key=lambda g: -g["nota"])
        a = gs[0]
        for b in gs[1:]:
            for x in b["itens"]:
                if all(x["url_canonica"] != y["url_canonica"] for y in a["itens"]):
                    a["itens"].append(x)
            removidos.add(b["id"])
        a["principal"] = melhor_item(a["itens"])
        a["nota"] = round(a["nota"] + 0.4 * min(3, len(gs) - 1), 2)  # cobertura por vários veículos
    return sorted([g for g in aprovados if g["id"] not in removidos], key=lambda g: -g["nota"])


SIS_JA = """Você confere se notícias candidatas já foram publicadas hoje no radar. Abaixo, JÁ PUBLICADAS (títulos
originais das fontes e títulos do radar) e CANDIDATAS. Uma candidata é repetida quando trata do MESMO fato
(mesmo acontecimento, produto/versão, incidente), mesmo em outro idioma ou ângulo, ou é desdobramento direto sem
fato novo relevante. Responda JSON {"repetidas": [id, ...]}."""


def tirar_ja_publicados(ok, existentes):
    """Tira candidatos que repetem um post já publicado hoje: por URL, título parecido e, por fim, pela IA."""
    if not existentes:
        return ok
    urls = {coleta.url_canonica(l["url"]) for p in existentes for l in p.get("links", [])}
    tit = [t for p in existentes for t in [p.get("titulo_original") or ""] + (p.get("titulos_itens") or []) if t]
    fica = [g for g in ok if not any(x["url_canonica"] in urls for x in g["itens"])
            and not any(parecido(x["titulo"], t) for x in g["itens"] for t in tit)]
    top = fica[:40]
    if not top:
        return fica
    ja = [{"titulo_fonte": p.get("titulo_original"), "titulo_radar": p.get("titulo")} for p in existentes]
    cand = [{"id": g["id"], "titulo": g["principal"]["titulo"][:160]} for g in top]
    try:
        out = llm.chat_json(SIS_JA, "JÁ PUBLICADAS:\n" + json.dumps(ja, ensure_ascii=False) +
                            "\n\nCANDIDATAS:\n" + "\n".join(json.dumps(c, ensure_ascii=False) for c in cand))
        rep_ids = set(out.get("repetidas") or [])
    except Exception:
        rep_ids = set()
    return [g for g in fica if g["id"] not in rep_ids]


def nota_final(g, r):
    if not r or r.get("tema") == "fora" or r.get("caca_clique"):
        return -1
    tipo = r.get("tipo", "noticia")
    pen = {"lista": 3, "guia": 2.5, "codigos": 5, "patrocinado": 5, "opiniao": 2, "oferta": 1.5, "rumor": 1}.get(tipo, 0)
    return round(0.55 * r.get("relevancia", 0) + 0.35 * r.get("novidade", 0) + 2.0 * g["h"] - pen, 2)


def escolher(cands, tri, n=15, minimo=5.5, max_tema=2, cont_inicial=None, filtro=None):
    for g in cands:
        r = tri.get(g["id"], {})
        g["tri"] = r
        g["tema"] = r.get("tema") if r.get("tema") in TEMAS else g["principal"]["tema"]
        g["nota"] = nota_final(g, r)
    ok = sorted([g for g in cands if g["nota"] >= minimo], key=lambda g: -g["nota"])
    ok = agrupar_fatos(ok)
    if filtro:
        ok = filtro(ok)
    escolhidos, cont = [], dict(cont_inicial or {})
    # 1ª passada: o melhor de cada tema (equilíbrio), 2ª: completa pela nota com teto por tema
    for g in ok:
        if g["tema"] not in cont:
            escolhidos.append(g); cont[g["tema"]] = 1
    escolhidos = sorted(escolhidos, key=lambda g: -g["nota"])[:max(n, 0)]
    for g in ok:
        if len(escolhidos) >= n:
            break
        if g not in escolhidos and cont.get(g["tema"], 0) < max_tema:
            escolhidos.append(g); cont[g["tema"]] = cont.get(g["tema"], 0) + 1
    return sorted(escolhidos, key=lambda g: -g["nota"]), ok


# ---------------- 4. leitura das matérias ----------------
def enriquecer(g):
    lidos = []
    ordem = sorted(g["itens"], key=lambda x: (not x["oficial"], bool(FRACOS.search(x["url"])), -x["peso"]))
    for x in ordem[:3]:
        if "reddit.com" in dominio(x["url"]):
            # post do Reddit sem link externo (vídeo do próprio Reddit): não abre o Reddit de novo, usa o que veio da visita
            lidos.append({"url": x["url"], "fonte": x["fonte"], "titulo": x["titulo"],
                          "texto": x["resumo_fonte"] + "\n\nDADOS DA FONTE: " + json.dumps(x["extra"], ensure_ascii=False),
                          "midia": x["midia"], "veiculo": x["extra"].get("credito") or "reddit.com"})
            continue
        if x["fonte"].startswith("GitHub"):
            lidos.append({"url": x["url"], "fonte": x["fonte"], "titulo": x["titulo"],
                          "texto": json.dumps(x["midia"][0], ensure_ascii=False) + "\n" + x["resumo_fonte"],
                          "midia": x["midia"]})
            # README curto do repo ajuda a explicar o que é
            try:
                nome = x["midia"][0]["nome"]
                rd = coleta.cliente().get(f"https://raw.githubusercontent.com/{nome}/HEAD/README.md")
                if rd.status_code == 200:
                    lidos[-1]["texto"] += "\n\nREADME:\n" + rd.text[:3500]
            except Exception:
                pass
            continue
        pg = coleta.ler_pagina(x["url"])
        texto = pg.get("texto") or ""
        if len(texto) < 200:
            texto = (texto + "\n" + x["resumo_fonte"]).strip()
        if x["extra"]:
            texto += "\n\nDADOS DA FONTE: " + json.dumps(x["extra"], ensure_ascii=False)
        lidos.append({"url": pg.get("url_final") or x["url"], "fonte": x["fonte"], "titulo": x["titulo"],
                      "texto": texto[:6000], "midia": (pg.get("midia") or []) + x["midia"],
                      "veiculo": x["extra"].get("veiculo") or dominio(pg.get("url_final") or x["url"])})
    g["lidos"] = lidos
    # mídia: vídeo > repo > fotos (até 2, sem repetir), crédito do veículo
    midia, vistos = [], set()
    for l in lidos:
        for m in l["midia"]:
            u = m.get("url")
            if not u:
                continue
            chave = re.sub(r"\?.*$", "", u)
            chave = re.sub(r"-\d{3,4}-\d{2}(\.\w+)$", r"\1", chave)  # mesmo arquivo em tamanhos diferentes
            yt = re.search(r"youtube(?:-nocookie)?\.com/embed/([\w-]{11})", u)
            chave = "yt:" + yt.group(1) if yt else chave
            if chave in vistos:
                continue
            vistos.add(chave)
            if m["tipo"] == "foto" and (re.search(r"/(?:site[-_]?)?(?:logo|favicon|avatar|placeholder|default)[^/]*$", u.split("?")[0], re.I) or u.endswith(".svg")):
                continue
            vistos.add(u)
            midia.append(m)
    pri = {"video": 0, "repo": 1, "foto": 2}
    midia.sort(key=lambda m: pri.get(m["tipo"], 3))
    fotos_og = [m for m in midia if m["tipo"] == "foto" and m.get("origem") != "feed"]
    # foto do feed (às vezes é imagem de outra matéria no corpo) só entra se a página não deu og:image
    fotos = (fotos_og or [m for m in midia if m["tipo"] == "foto"])[:2]
    g["midia"] = [m for m in midia if m["tipo"] != "foto"][:2] + fotos
    if not g["midia"]:
        p = lidos[0] if lidos else {"url": g["principal"]["url"], "titulo": g["principal"]["titulo"]}
        g["midia"] = [{"tipo": "link", "url": p["url"], "titulo": p.get("titulo"), "miniatura": None,
                       "credito": dominio(p["url"])}]
    return g


# ---------------- 5. escrita ----------------
SIS_TEXTO = """Você escreve um post do radar de notícias do {N0SS0_CLUB3}, comunidade brasileira de quem joga no PC e
cuida do setup. Quem fala é o nan, dono do clube, falando com "você". Nunca "a gente", "nós", "equipe".

Regras firmes:
- Reescreva com suas palavras. Nada de copiar nem traduzir frase por frase. Nenhuma sequência de 6+ palavras igual à fonte.
- Use SÓ fatos que estão no TEXTO DAS FONTES. Não invente números, datas, versões, preços, nomes nem efeitos.
  Não exagere o alcance ("global", "todos", "confirmado") além do que a fonte diz. Relato de usuário é relato, não fato.
- titulo: diz O FATO central com o detalhe que decide (quem fez o quê, número, versão, data). Até ~75 caracteres.
  Sem caça-clique, sem pergunta, sem "confira", sem exclamação. Ex. bom: "app da nvidia regrava o mesmo arquivo
  30 mil vezes a cada print". Ex. ruim: "overlay da nvidia pode refazer índice".
  Tudo em minúsculas, inclusive começo de frase e nomes de marcas/jogos ("steam", "discord", "gta 6", "nvidia");
  siglas técnicas e modelos podem ficar como são (RTX 5090, GPU, SSD, IA, PC).
- resumo: 2 a 3 frases curtas (até ~360 caracteres), mesmo estilo em minúsculas. 1ª frase: o que aconteceu com o
  detalhe que importa. Depois: o que muda pra pessoa (o que fazer, evitar, quando chega, quanto custa).
  Primeira pessoa ("eu atualizaria", "eu esperaria o patch") só para uma dica prática que decorre direto da fonte.
  Nada de conselho genérico que a fonte não sustenta.
- No resumo, 1 ou 2 links inline em markdown [texto curto](url), usando SÓ as URLs dadas. O texto do link é o nome da
  coisa (produto, driver, repo, matéria), não "clique aqui".
- `mono` só para comando, caminho de arquivo, chave de registro, opção de configuração em inglês ou número de versão.
  Nunca para palavras comuns em português.
- Horários: se os DADOS DA FONTE trazem campo *_brasilia, use esse horário (de Brasília). Senão, mantenha o fuso que
  a fonte diz (ex. "16h GMT"); nunca converta fuso de cabeça.
- emoji: um emoji (estilo Apple) que represente o assunto.
- fatos: cada afirmação factual do título e do resumo com o trecho exato da fonte (idioma original) que a sustenta.

Responda JSON: {"titulo":..., "resumo":..., "emoji":..., "fatos":[{"afirmacao":..., "trecho_fonte":..., "url":...}]}"""

SIS_CONFERE = """Você confere um post curto contra o texto das fontes. Responda JSON
{"ok": true/false, "problemas": ["..."]}.
Marque problema quando: (1) alguma afirmação não está nas fontes ou contradiz (número, data, versão, nome);
(2) o título é caça-clique ou não diz o fato; (3) alguma frase é tradução literal/cópia de uma frase da fonte;
(4) há link para URL que não é de nenhuma fonte; (5) exagero de alcance ou certeza além da fonte;
(6) conselho/dica em primeira pessoa que a fonte não sustenta. Opiniões em primeira pessoa do autor ("eu esperaria", "vale testar")
são permitidas desde que não afirmem fato novo. Seja objetivo; não reclame de estilo."""


def montar_fontes_txt(g):
    partes = []
    for i, l in enumerate(g["lidos"], 1):
        partes.append(f"[FONTE {i}] {l['fonte']} | URL: {l['url']}\nTÍTULO: {l['titulo']}\nTEXTO:\n{l['texto']}")
    p = g["principal"]
    if p["extra"].get("discussao"):
        partes.append(f"[DISCUSSÃO] {p['extra']['discussao']}")
    return "\n\n".join(partes)


def shingles(t, k=6):
    w = re.findall(r"\w+", t.lower())
    return {" ".join(w[i:i + k]) for i in range(len(w) - k + 1)}


def copia(texto, g):
    alvo = shingles(re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", texto))
    fonte = set()
    for l in g["lidos"]:
        fonte |= shingles(l["texto"] + " " + l["titulo"])
    return sorted(alvo & fonte)


def links_fora(texto, g):
    permitidas = {coleta.url_canonica(l["url"]) for l in g["lidos"]} | {coleta.url_canonica(x["url"]) for x in g["itens"]}
    usados = re.findall(r"\]\((https?://[^)\s]+)\)", texto)
    return [u for u in usados if coleta.url_canonica(u) not in permitidas], usados


def escrever(g):
    fontes_txt = montar_fontes_txt(g)
    tema = TEMAS[g["tema"]][0]
    pedido = f"TEMA: {tema}\n\nTEXTO DAS FONTES:\n{fontes_txt}"
    feedback = ""
    final = None
    for tentativa in range(3):
        out, modelo_usado = llm.texto_json(com_brief(SIS_TEXTO, "tom e o que entra"), pedido + feedback)
        txt = f"{out.get('titulo','')} {out.get('resumo','')}"
        cop = copia(txt, g)
        fora, usados = links_fora(out.get("resumo", ""), g)
        conf = llm.chat_json(SIS_CONFERE, f"POST:\nTÍTULO: {out.get('titulo')}\nRESUMO: {out.get('resumo')}\n\n"
                                          f"FONTES:\n{fontes_txt}")
        problemas = list(conf.get("problemas") or []) if not conf.get("ok", False) else []
        if cop:
            problemas.append("trechos iguais à fonte: " + "; ".join(cop[:3]))
        if fora:
            problemas.append("links que não são das fontes: " + ", ".join(fora))
        if not usados:
            problemas.append("faltou link inline pra fonte no resumo")
        n_frases = regra_frases(out.get("resumo", ""))
        if n_frases > 3 or len(out.get("resumo", "")) > 460:
            problemas.append(f"resumo longo ({n_frases} frases, {len(out.get('resumo',''))} caracteres): máximo 3 frases")
        elif n_frases < 2:
            problemas.append(f"resumo curto ({n_frases} frase): mínimo 2 frases")
        # manchete: mesmas regras do filtro final (a data do fato é conferida depois, no post montado)
        agora_txt = datetime.now(BRT)
        vaga = regra_motivo({"tema": g["tema"], "titulo": out.get("titulo"), "resumo": "a. b.",
                             "data": agora_txt.isoformat()}, agora_txt)
        if vaga:
            problemas.append(f"{vaga}: o título tem de dizer o fato com o detalhe que decide, sem pergunta nem exclamação")
        final = {**out, "problemas": problemas, "tentativas": tentativa + 1, "modelo": modelo_usado}
        if not problemas:
            break
        feedback = "\n\nSUA VERSÃO ANTERIOR TEVE PROBLEMAS, CORRIJA:\n- " + "\n- ".join(problemas) + \
                   f"\nVersão anterior: {json.dumps({'titulo': out.get('titulo'), 'resumo': out.get('resumo')}, ensure_ascii=False)}"
    g["texto"] = final
    return g


# ---------------- 6. saída ----------------
def montar_saida(escolhidos, saude, dia, stats, existentes=None):
    posts = list(existentes or [])
    for i, g in enumerate(escolhidos, len(posts) + 1):
        t = g["texto"]
        links, vistos = [], set()
        for l in g["lidos"] + [{"url": x["url"], "fonte": x["fonte"]} for x in g["itens"]]:
            c = coleta.url_canonica(l["url"])
            if c in vistos:
                continue
            vistos.add(c)
            if FRACOS.search(l["url"]) and "akamaihd" in l["url"]:
                continue
            links.append({"url": limpa_url(l["url"]), "fonte": l["fonte"], "veiculo": l.get("veiculo") or dominio(l["url"])})
        # crédito do Reddit: o sub + o link do post original
        for x in g["itens"]:
            cu = x["extra"].get("credito_url")
            if cu and coleta.url_canonica(cu) not in vistos:
                vistos.add(coleta.url_canonica(cu))
                links.append({"url": cu, "fonte": x["fonte"], "veiculo": x["extra"].get("credito"), "credito": True})
        p = g["principal"]
        posts.append({
            "id": post_id(dia, links[0]["url"] if links else p["url"]),
            "posicao": i,
            "tema": g["tema"], "tema_nome": TEMAS[g["tema"]][0],
            "titulo": t.get("titulo"), "resumo": t.get("resumo"),
            "emoji": t.get("emoji") or TEMAS[g["tema"]][1],
            "links": links, "fonte": p["fonte"], "fontes": sorted({x["fonte"] for x in g["itens"]}),
            "motores_busca": sorted({x["extra"]["motor"] for x in g["itens"] if x["extra"].get("motor")}),
            "creditos": [{"sub": x["extra"]["credito"], "url": x["extra"]["credito_url"]} for x in g["itens"]
                         if x["extra"].get("credito_url")],
            "data": iso_brt(min(x["ref"] for x in g["itens"])),
            "imagem": next((m["url"] for m in g["midia"] if m["tipo"] == "foto"), None),
            "midia": g["midia"],
            "nota": g["nota"], "triagem": g.get("tri"),
            "fatos": t.get("fatos"), "conferencia": {"ok": not t.get("problemas"), "problemas": t.get("problemas"),
                                                    "tentativas": t.get("tentativas")},
            "modelo_texto": t.get("modelo"),
            "oculto": False,
            "titulo_original": p["titulo"],
            "titulos_itens": [x["titulo"] for x in g["itens"]][:8],
            "publicado_em": datetime.now(BRT).isoformat(timespec="seconds"),
        })
    return {"dia": dia, "gerado_em": datetime.now(BRT).isoformat(timespec="seconds"),
            "modelos": {"triagem": llm.MODELO_TRIAGEM, "texto": llm.MODELO_TEXTO, "texto_reserva": llm.MODELO_TEXTO_RESERVA,
                        "texto_ativo": llm.SAUDE.get("ativo"), "saude_texto": dict(llm.SAUDE)}, "uso_llm": dict(llm.USO),
            "estatisticas": stats, "saude_fontes": saude, "posts": posts}


def md_inline(s):
    return s or ""


def gravar_md(saida, caminho):
    L = [f"# radar de notícias · {saida['dia']}", "",
         f"gerado em {saida['gerado_em']} · triagem {saida['modelos']['triagem']} · texto {saida['modelos']['texto']}", ""]
    for p in saida["posts"]:
        L.append(f"## {p['emoji']} {p['titulo']}")
        L.append(f"*{p['tema_nome']} · {p['data']} · nota {p['nota']}*")
        L.append("")
        L.append(md_inline(p["resumo"]))
        L.append("")
        for m in p["midia"]:
            if m["tipo"] == "foto":
                L.append(f"![foto · {m.get('credito','')}]({m['url']})")
            elif m["tipo"] == "video":
                L.append(f"▶ vídeo: {m['url']} ({m.get('credito','')})")
            elif m["tipo"] == "repo":
                L.append(f"📦 [{m['nome']}]({m['url']}) — {m.get('descricao','')} · ★ {m.get('estrelas',0)}")
            else:
                L.append(f"🔗 {m['url']}")
        L.append("")
        L.append("fontes: " + " · ".join(f"[{l['veiculo']}]({l['url']})" for l in p["links"]))
        if not p["conferencia"]["ok"]:
            L.append(f"> ⚠️ conferência: {'; '.join(p['conferencia']['problemas'])}")
        L.append("")
    L.append("---")
    st = saida["estatisticas"]
    L.append(f"coletados {st['coletados']} · na janela {st['na_janela']} · grupos {st['grupos']} · triados {st['triados']} · "
             f"aprovados {st['aprovados']} · publicados {len(saida['posts'])}")
    falhas = [s for s in saida["saude_fontes"] if s["status"] != "ok"]
    if falhas:
        L.append("fontes com falha nesta rodada: " + ", ".join(f"{s['fonte']} ({s['erro']})" for s in falhas))
    open(caminho, "w").write("\n".join(L) + "\n")


COLUNAS_CLUBE = """id posicao tema tema_nome titulo resumo emoji imagem links creditos midia
oculto fonte fontes motores_busca nota triagem fatos conferencia modelo_texto titulo_original titulos_itens""".split()


class ClubeSemRedirecionamento(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # não repassa a chave a outro destino


CLUBE_ORCAMENTO = 90
CLUBE_ERROS_DE_DADO = (400, 409, 422)


class ClubeFalha(Exception):
    """Falha fatal do envio, com mensagem segura para o log."""


def linha_clube(post, dia, agora):
    if not isinstance(post, dict):
        raise ValueError("post")
    for campo, limite in (("id", None), ("tema", None), ("titulo", 300), ("resumo", 4000)):
        valor = post.get(campo)
        if not isinstance(valor, str) or not valor.strip() or (limite and len(valor) > limite):
            raise ValueError(campo)

    linha = {campo: post.get(campo) for campo in COLUNAS_CLUBE}
    # Valores opcionais nulos contam como ausentes; as três listas NOT NULL mantêm o padrão [].
    for campo in ("links", "creditos", "midia", "fontes", "motores_busca", "fatos", "titulos_itens"):
        valor = linha[campo]
        if valor is None:
            if campo in ("links", "creditos", "midia"):
                linha[campo] = []
            else:
                del linha[campo]
        elif not isinstance(valor, list):
            raise ValueError(campo)
    nota = linha["nota"]
    if nota is None:
        del linha["nota"]
    elif type(nota) not in (int, float) or (isinstance(nota, float) and not math.isfinite(nota)):
        raise ValueError("nota")

    for origem, destino in (("data", "data_fonte"), ("publicado_em", "publicado_em")):
        valor = post.get(origem)
        if valor is not None:
            try:
                datetime.fromisoformat(valor)
            except (TypeError, ValueError):
                raise ValueError(destino) from None
            linha[destino] = valor
    conferencia = linha["conferencia"]
    linha.update(dia=dia, atualizado_em=agora,
                 conferencia_ok=isinstance(conferencia, dict) and conferencia.get("ok") is True)
    if linha["oculto"] is None:
        linha["oculto"] = False

    try:
        corpo = json.dumps(linha, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, RecursionError):
        for campo, valor in linha.items():
            try:
                json.dumps(valor, ensure_ascii=False, allow_nan=False).encode("utf-8")
            except (TypeError, ValueError, RecursionError):
                raise ValueError(campo) from None
        raise ValueError("json") from None
    return frozenset(linha), corpo


def _envia_clube(pasta, hoje, prazo):
    arquivo = os.environ.get("RADAR_CLUBE_KEY_FILE", "/data/segredos/clube-service-role")
    try:
        with open(arquivo, encoding="utf-8") as f:
            chave = f.read().strip()
    except FileNotFoundError:
        chave = ""
    if not chave:
        raise ClubeFalha("sem chave, envio desligado")

    url = os.environ.get("RADAR_CLUBE_URL", "http://thainan-clube-teste_kong_1:8000/rest/v1").rstrip("/")
    if urlparse(url).scheme not in ("http", "https"):
        raise ClubeFalha("URL de envio inválida")
    opener = build_opener(ProxyHandler({}), ClubeSemRedirecionamento())

    def id_log(post, posicao):
        pid = post.get("id") if isinstance(post, dict) else None
        if isinstance(pid, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}-[0-9a-f]{8}", pid) and chave not in pid:
            return f"id {pid}"
        return f"posição {posicao}"

    def postar(lote):
        req = Request(f"{url}/radar_noticias?on_conflict=id", method="POST",
                      data=b"[" + b",".join(corpo for _, corpo in lote) + b"]",
                      headers={"apikey": chave, "Authorization": f"Bearer {chave}",
                               "Content-Type": "application/json", "Prefer": "resolution=merge-duplicates,return=minimal"})
        restante = prazo - time.monotonic()
        if restante <= 0:
            raise ClubeFalha("prazo de envio esgotado")
        try:
            with opener.open(req, timeout=min(20, restante)) as resposta:
                status = resposta.status
        except HTTPError as erro:
            with erro:
                status = erro.code
        except (OSError, HTTPException):
            if time.monotonic() >= prazo:
                raise ClubeFalha("prazo de envio esgotado") from None
            raise ClubeFalha("erro de rede") from None
        if not 200 <= status < 300 and status not in CLUBE_ERROS_DE_DADO:
            raise ClubeFalha(f"HTTP {status}")
        return status

    ok = True
    agora = datetime.now(timezone.utc).isoformat(timespec="seconds")
    # Limites conhecidos: ocultações fora da janela podem não chegar (P1), e falhas não são recuperadas após três dias (P2-4).
    for atraso in range(3):
        nome = f"radar-{hoje - timedelta(days=atraso)}.json"
        try:
            with open(os.path.join(pasta, nome), encoding="utf-8") as f:
                envelope = json.load(f)
            dia, posts = envelope["dia"], envelope["posts"]
            if date.fromisoformat(dia).isoformat() != dia or not isinstance(posts, list):
                raise ValueError("envelope")
        except FileNotFoundError:
            if atraso == 0:
                print(f"[clube] arquivo ausente: {nome}")
                ok = False
            continue
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            print(f"[clube] não foi possível ler {nome}")
            ok = False
            continue

        grupos = {}
        descartados = 0
        for posicao, post in enumerate(posts, 1):
            rotulo = id_log(post, posicao)
            # regras do radar (nan 31/12/2026 22:04): fora delas não vai ao clube (a data conta até a publicação)
            motivo = regra_motivo(post, regra_referencia(post, datetime.now(BRT)))
            if motivo and not (isinstance(post, dict) and post.get("oculto") is True):
                print(f"[clube] {rotulo} descartado pelas regras do radar: {motivo}")
                descartados += 1
                continue
            # fora das regras mas escondido: segue (oculto=true), pra um post já gravado no clube sumir de lá
            try:
                campos, corpo = linha_clube(post, dia, agora)
            except ValueError as erro:
                print(f"[clube] {rotulo} ignorado: campo {erro}")
                ok = False
                continue
            grupos.setdefault(campos, []).append((rotulo, corpo))

        gravadas = 0
        for lote in grupos.values():
            status = postar(lote)
            if 200 <= status < 300:
                gravadas += len(lote)
                continue
            for item in lote:
                individual = postar([item]) if len(lote) > 1 else status
                if 200 <= individual < 300:
                    gravadas += 1
                else:
                    print(f"[clube] {item[0]}: HTTP {individual}")
                    ok = False
        extra = f", {descartados} fora das regras" if descartados else ""
        print(f"[clube] {gravadas}/{len(posts)} notícias gravadas (dia {dia}{extra})")
    return ok


def envia_clube(pasta, hoje):
    """Reenvia até três dias, sem interferir no resultado da rodada local."""
    def esgotou(*_):
        raise ClubeFalha("prazo de envio esgotado")

    try:
        agora = time.monotonic()
        limite_rodada = INICIO_PROCESSO + 2940
        if limite_rodada - agora < 10:
            print("[clube] sem tempo na rodada, envio fica pra próxima")
            return False
        prazo = min(agora + CLUBE_ORCAMENTO, limite_rodada)
        # O timeout do socket é por operação. O alarme limita o envio inteiro no CLI Linux.
        anterior = signal.signal(signal.SIGALRM, esgotou)
        try:
            restante = prazo - time.monotonic()
            if restante <= 0:
                esgotou()
            signal.setitimer(signal.ITIMER_REAL, restante)
            return _envia_clube(pasta, hoje, prazo)
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, anterior)
    except ClubeFalha as erro:
        print(f"[clube] {erro}")
    except Exception:
        # Não exponha credenciais nem detalhes de exceções no log.
        print("[clube] falha ao preparar ou enviar as notícias")
    return False


ESCONDER_ARQ = os.environ.get("RADAR_ESCONDER", "")


def gravar(saida, pasta, dia):
    """radar-AAAA-MM-DD.json/.md + latest.json, gravação atômica (o servidor nunca lê arquivo pela metade).
    Trava saida/.trava (a rota /esconder usa a mesma) e reaplica os escondidos na hora de gravar."""
    js = os.path.join(pasta, f"radar-{dia}.json")
    for p in saida.get("posts", []):  # posts de antes da 0.3.0 não tinham id
        if not p.get("id") and p.get("links"):
            p["id"] = post_id(dia, p["links"][0]["url"])
    with open(os.path.join(pasta, ".trava"), "a") as tv:
        fcntl.flock(tv, fcntl.LOCK_EX)
        aplicar_ocultos(saida, eventos_esconder(ESCONDER_ARQ))
        for destino in (js, os.path.join(pasta, "latest.json")):
            tmp = destino + ".tmp"
            json.dump(saida, open(tmp, "w"), ensure_ascii=False, indent=2, default=str)
            os.replace(tmp, destino)
        fcntl.flock(tv, fcntl.LOCK_UN)
    gravar_md(saida, os.path.join(pasta, f"radar-{dia}.md"))
    return js


def aplicar_regras_novos(saida, n_existentes, agora):
    """Regras do radar (nan 31/12/2026 22:04): post novo fora delas não entra no feed nem vai ao clube.
    Os já publicados no dia ficam como estão. Devolve (novos que ficaram, quantos saíram)."""
    novos_ok, descartados = [], 0
    for p in saida["posts"][n_existentes:]:
        motivo = regra_motivo(p, agora)
        if motivo:
            descartados += 1
            print(f"[regras] descartado: {motivo} | {str(p.get('titulo_original') or p.get('titulo'))[:100]}")
        else:
            p["posicao"] = n_existentes + len(novos_ok) + 1
            novos_ok.append(p)
    saida["posts"] = saida["posts"][:n_existentes] + novos_ok
    return novos_ok, descartados


def main():
    # Virada pro Mestre (0.4.0): com data/segredos/mestre-radar-ativo presente, o robô não coleta nem
    # publica — quem alimenta o radar é o Mestre, pela rota POST /api/publicar. Remover o arquivo reativa o robô.
    base_estado = os.path.dirname(os.environ.get("RADAR_ESTADO", "/data/estado.db"))
    if os.path.exists(os.path.join(base_estado, "segredos", "mestre-radar-ativo")):
        print("[mestre] data/segredos/mestre-radar-ativo presente: o Mestre assumiu o radar; "
              "robô em espera (remova o arquivo pra reativar)")
        return 0
    ap = argparse.ArgumentParser()
    ap.add_argument("--modo", choices=["hora", "dia"], default=os.environ.get("RADAR_MODO", "hora"))
    ap.add_argument("--max", type=int, default=int(os.environ.get("RADAR_MAX", 15)))
    ap.add_argument("--janela-h", type=int, default=30)
    ap.add_argument("--fontes", default=os.environ.get("RADAR_FONTES", os.path.join(AQUI, "fontes.yaml")))
    ap.add_argument("--saida", default=os.environ.get("RADAR_SAIDA", os.path.join(AQUI, "saida")))
    ap.add_argument("--estado", default=os.environ.get("RADAR_ESTADO", os.path.join(AQUI, "estado.db")))
    ap.add_argument("--brief", default=os.environ.get("RADAR_BRIEF", os.path.join(AQUI, "brief.md")))
    modos = ap.add_mutually_exclusive_group()
    modos.add_argument("--so-busca", action="store_true", help="teste: roda as buscas do brief (forçadas), janela e triagem; "
                                                              "não mexe no feed (relatório em RADAR_TESTE_SAIDA ou saida/../logs)")
    modos.add_argument("--so-clube", action="store_true", help="só envia os arquivos do radar dos últimos três dias ao clube")
    a = ap.parse_args()
    if a.so_clube:
        return 0 if envia_clube(a.saida, datetime.now(BRT).date()) else 1
    ler_brief(a.brief)
    if a.so_busca:
        return so_busca(a)

    t0 = time.time()
    os.makedirs(a.saida, exist_ok=True)
    db = abrir_estado(a.estado)
    agora_brt = datetime.now(BRT)
    dia = agora_brt.strftime("%Y-%m-%d")
    js_dia = os.path.join(a.saida, f"radar-{dia}.json")
    anterior = json.load(open(js_dia)) if (a.modo == "hora" and os.path.exists(js_dia)) else None
    existentes = (anterior or {}).get("posts", [])
    rodadas = (anterior or {}).get("rodadas", [])
    vagas = a.max - len(existentes)
    minimo = 5.5 if a.modo == "dia" else (6.0 if agora_brt.hour >= 22 else 7.0)
    rodada = {"inicio": agora_brt.isoformat(timespec="seconds"), "modo": a.modo, "minimo": minimo,
              "vagas_antes": vagas, "novos": 0, "brief": BRIEF["arquivo"], "buscas": len(BRIEF["buscas"])}
    if vagas <= 0:
        print(f"[ok] dia {dia} já tem {len(existentes)} posts; nada a fazer")
        rodada["fim"] = datetime.now(BRT).isoformat(timespec="seconds"); rodada["obs"] = "dia cheio"
        anterior["rodadas"] = (rodadas + [rodada])[-40:]
        gravar(anterior, a.saida, dia)
        db.close()
        envia_clube(a.saida, agora_brt.date())
        return

    ocultos = eventos_esconder(ESCONDER_ARQ)
    for e in ocultos.values():  # sinal negativo também fica no SQLite (publicado.oculto)
        if e.get("url") and e.get("dia"):
            db.execute("update publicado set oculto=1 where dia=? and url=?", (e["dia"], coleta.url_canonica(e["url"])))
    db.commit()
    atualizar_gosto(db, ocultos, a.saida)
    rodada["gosto"] = {"escondidos": GOSTO["escondidos"], "resumo": GOSTO["resumo"][:200]}
    fontes = yaml.safe_load(open(a.fontes))
    itens, saude = coletar(fontes)
    anc = coleta.reddit_corrige_ancora()
    if anc:
        print(f"[busca] {anc}")
    print(f"[busca] motores nesta rodada: {motores_txt()}")
    rodada["motores"] = {m: dict(v) for m, v in coleta.BUSCA_USO.items()}
    nb = [s for s in saude if s["fonte"].startswith("Busca: ")]
    print(f"[coleta] {len(itens)} itens, {sum(s['status']=='ok' for s in saude)}/{len(saude)} fontes ok "
          f"({sum(s['status']=='ok' for s in nb)}/{len(nb)} buscas, {sum(s['itens'] for s in nb)} itens delas) ({time.time()-t0:.0f}s)")
    janela = filtrar_janela(itens, db, a.janela_h)
    grupos = agrupar(janela)
    agora = coleta.agora()
    for g in grupos:
        g["h"] = nota_heuristica(g, agora)
    print(f"[dedupe] {len(janela)} na janela -> {len(grupos)} grupos")
    ja = {r[0] for r in db.execute("select url from publicado where dia != ?", (dia,))}
    grupos = [g for g in grupos if not any(x["url_canonica"] in ja for x in g["itens"])]
    cands, tri = triar(grupos, db=db)
    cands = fundir_duplicatas(cands, tri)
    cont = {}
    for p in existentes:
        cont[p["tema"]] = cont.get(p["tema"], 0) + 1
    escolhidos, aprovados = escolher(cands, tri, n=vagas, minimo=minimo, cont_inicial=cont,
                                     filtro=(lambda ok: tirar_ja_publicados(ok, existentes)) if existentes else None)
    novos_tri = sum(1 for r in tri.values() if not r.get("cache"))
    print(f"[triagem] {len(cands)} triados ({novos_tri} novos na IA), {len(aprovados)} aprovados (nota >= {minimo}), "
          f"{len(escolhidos)} escolhidos pra {vagas} vagas ({time.time()-t0:.0f}s)")
    if escolhidos:
        llm.checar_saude_texto()
        print(f"[texto] modelo ativo {llm.SAUDE['ativo']} (haiku ok={llm.SAUDE['ok']}; {llm.SAUDE['erro'] or ''})")
        with ThreadPoolExecutor(5) as ex:
            escolhidos = list(ex.map(enriquecer, escolhidos))
        with ThreadPoolExecutor(5) as ex:
            escolhidos = list(ex.map(escrever, escolhidos))
    stats = {"coletados": len(itens), "na_janela": len(janela), "grupos": len(grupos), "triados": len(cands),
             "triados_novos": novos_tri, "aprovados": len(aprovados), "segundos": round(time.time() - t0)}
    saida = montar_saida(escolhidos, saude, dia, stats, existentes)
    novos_ok, descartados = aplicar_regras_novos(saida, len(existentes), datetime.now(BRT))
    stats["descartados_regras"] = descartados
    saida["reservas"] = [{"tema": g["tema"], "titulo_original": g["principal"]["titulo"], "nota": g["nota"],
                          "url": g["principal"]["url"], "motivo": (g.get("tri") or {}).get("motivo")}
                         for g in aprovados if g not in escolhidos][:20]
    rodada.update(novos=len(novos_ok), descartados_regras=descartados, fim=datetime.now(BRT).isoformat(timespec="seconds"),
                  aprovados=len(aprovados), modelo_texto=llm.SAUDE.get("ativo") if escolhidos else None,
                  uso_llm=dict(llm.USO))
    saida["rodadas"] = (rodadas + [rodada])[-40:]
    js = gravar(saida, a.saida, dia)
    for p in saida["posts"]:
        db.execute("insert or ignore into publicado (dia, url, titulo) values (?,?,?)",
                   (dia, coleta.url_canonica(p["links"][0]["url"]), p["titulo"]))
    db.commit()
    db.close()
    print(f"[ok] +{len(novos_ok)} posts, {len(saida['posts'])} no dia, em {js} ({time.time()-t0:.0f}s) uso={llm.USO}")
    envia_clube(a.saida, agora_brt.date())


def so_busca(a):
    """Teste das buscas do brief: roda todas agora (forçadas), passa pela janela e pela triagem (que fica em cache pra
    rodada normal). Não escreve no feed do dia. Grava um relatório JSON em RADAR_TESTE_SAIDA."""
    os.environ.setdefault("RADAR_ESTADO", a.estado)
    t0 = time.time()
    coleta.BUSCA_FORCAR["sim"] = True
    db = abrir_estado(a.estado)
    atualizar_gosto(db, eventos_esconder(ESCONDER_ARQ), a.saida)
    fontes = {"_": None}
    itens, saude = coletar(fontes)
    anc = coleta.reddit_corrige_ancora()
    for s in saude:
        print(f"[teste-busca] {s['status']:5} {s['itens']:3} {s['fonte'][:60]:60} {str(s.get('obs') or s.get('erro'))[:200]}")
    if anc:
        print(f"[teste-busca] {anc}")
    print(f"[teste-busca] motores: {motores_txt()}")
    janela = filtrar_janela(itens, db, a.janela_h)
    grupos = agrupar(janela)
    agora = coleta.agora()
    for g in grupos:
        g["h"] = nota_heuristica(g, agora)
    reddit = [i for i in janela if i["extra"].get("credito_url")]
    print(f"[teste-busca] {len(itens)} itens das buscas, {len(janela)} na janela de {a.janela_h} h "
          f"({len(reddit)} do Reddit), {len(grupos)} grupos")
    rel = {"quando": datetime.now(BRT).isoformat(timespec="seconds"), "saude": saude, "itens": len(itens),
           "motores": {m: dict(v) for m, v in coleta.BUSCA_USO.items()},
           "na_janela": len(janela), "reddit_na_janela": len(reddit), "grupos": len(grupos), "candidatos": []}
    if grupos:
        cands, tri = triar(grupos, db=db)
        for g in sorted(cands, key=lambda g: -nota_final(g, tri.get(g["id"], {}))):
            r = tri.get(g["id"], {})
            g["tema"] = r.get("tema") if r.get("tema") in TEMAS else g["principal"]["tema"]
            p = g["principal"]
            rel["candidatos"].append({"nota": nota_final(g, r), "tema": g["tema"], "titulo": p["titulo"], "url": p["url"],
                                      "motor": p["extra"].get("motor"), "oficial": p["oficial"], "busca": p["extra"].get("busca"),
                                      "credito": p["extra"].get("credito_url"), "data": iso_brt(p["ref"]),
                                      "motivo": r.get("motivo")})
        for c in rel["candidatos"][:25]:
            print(f"[teste-busca]   nota {c['nota']:5} {c['tema']:8} [{(c['motor'] or 'fixa').removesuffix('-search')}] "
                  f"{c['titulo'][:70]!r} {c['url'][:80]}")
    destino = os.environ.get("RADAR_TESTE_SAIDA") or os.path.join(os.path.dirname(os.path.abspath(a.saida)), "logs", "teste-busca.json")
    os.makedirs(os.path.dirname(destino), exist_ok=True)
    json.dump(rel, open(destino, "w"), ensure_ascii=False, indent=1, default=str)
    print(f"[teste-busca] fim em {time.time()-t0:.0f} s; relatório {destino}; uso IA {llm.USO}")


if __name__ == "__main__":
    sys.exit(main())
