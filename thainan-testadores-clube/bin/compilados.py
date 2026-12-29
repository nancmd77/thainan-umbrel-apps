#!/usr/bin/env python3
"""Guarda e serve os testes compilados (Explore-Compile-Replay) dos testadores do clube, FORA do CI.

Onde fica (no Nonve): ${APP_DATA_DIR}/data/compilados  ->  /compilados no contêiner testers
(variável COMPILADOS; sem ela, /testers/compilados). Só a biblioteca padrão do Python.

  /compilados/
    indice.json                    índice único (alvos, shas, caminhos, estado, estatística de replay)
    indice.lock                    flock de toda escrita no índice
    <alvo>/<sha40>/                alvo = "base" ou "pr-<N>"
      manifesto.json               um registro por caminho gravado nesse head
      traces/<nome>.json           trace ecr.trace/0 como o wat gravou (fonte da verdade)
      tests/<nome>.spec.ts         teste Playwright compilado (bytes do wat; nunca editar à mão)
      fixtures/...                 arquivos de upload (fictícios), se houver

<nome> = id do trace = "<persona>-<caminho>" (o wat põe o id da persona na frente no `wat save`):
visitante-setup, membro-aula-exclusiva, admin-aviso... estável entre rodadas, é a chave de tudo.

Subcomandos:
  guardar   --rodada DIR --alvo base|pr-N --sha SHA [--rodada-id ID]   copia traces/tests da rodada
  montar    --para DIR --sha-novo SHA [--alvo base|pr-N] [--de catalogo|base|pr-N|<alvo>/<sha>]
            monta a pasta de replay (tests/, fixtures/, selecao.json) com UMA versão por nome
  registrar --classificacao ARQ                 grava o resultado do replay no índice (flaky, quarentena)
  promover  --pr N --sha SHA                    PR mergeada: os caminhos dela viram a versão da base
  estabilizar --classificacao ARQ               caminhos em estágio que passaram N/N viram ativos
  manter    [--aplicar]                         política de manutenção (regravar/descartar/quarentena)
  limpar    [--manter-shas 5] [--aplicar]       apaga pastas de sha que nenhum caminho usa mais
  exportar  --para DIR                          formato pronto pro CI (só quando a central mandar)
  listar                                        resumo do índice
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import fcntl
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

VERSAO = 1
RAIZ = Path(os.environ.get("COMPILADOS") or "/testers/compilados")
ALVO_RE = re.compile(r"^(base|pr-[0-9]{1,6})$")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
NOME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,120}$")
PERSONAS = ("visitante", "membro", "admin")
APARELHOS = ("Clube Celular 390", "Clube Desktop 1440")

# Política (README, seção "Manutenção"). Números num lugar só.
POLITICA = {
    "repeticoes": 3,            # tentativas de um teste que falhou antes de chamar de quebra (1 + 2)
    "estagio_repeticoes": 5,    # passar 5/5 no próprio head antes de virar "ativo"
    "quarentena_eventos": 2,    # 2 eventos instáveis em 14 dias -> quarentena
    "quarentena_janela_dias": 14,
    "sair_quarentena_verdes": 20,  # 20 replays verdes seguidos (o upstream mede flaky em 20x)
    "descartar_quarentena_dias": 14,  # em quarentena há 14 dias sem sair -> descartar (sugerido)
    "regravar_no_diff_seguidas": 2,   # quebrou no diff em 2 rodadas seguidas sem versão nova -> regravar
    "manter_shas_por_pr": 5,
}


def agora() -> str:
    return dt.datetime.now(dt.timezone.utc).astimezone().isoformat(timespec="seconds")


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def escrever_json(caminho: Path, dado) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=caminho.parent, prefix=".tmp-", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(dado, f, ensure_ascii=False, indent=1, sort_keys=False)
        f.write("\n")
    os.replace(tmp, caminho)


def ler_json(caminho: Path, padrao=None):
    try:
        return json.loads(caminho.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return padrao


@contextlib.contextmanager
def indice_travado(raiz: Path = None):
    raiz = raiz or RAIZ
    raiz.mkdir(parents=True, exist_ok=True)
    with open(raiz / "indice.lock", "a+") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        ind = ler_json(raiz / "indice.json") or {"versao": VERSAO, "alvos": {}, "caminhos": {}}
        yield ind
        ind["atualizado_em"] = agora()
        escrever_json(raiz / "indice.json", ind)


# ---------------------------------------------------------------- leitura de trace

def textos_do_alvo(obj) -> list[str]:
    """Strings visíveis de um target/check (name, text, label, placeholder, value...)."""
    out = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in ("kind", "role", "id", "frame", "nth", "observed", "exact", "path"):
                continue
            out += textos_do_alvo(v)
    elif isinstance(obj, list):
        for v in obj:
            out += textos_do_alvo(v)
    elif isinstance(obj, str) and len(obj.strip()) >= 3:
        out.append(obj.strip())
    return out


def resumo_trace(trace: dict) -> dict:
    """Rota em vigor em cada passo (última goto ou check de url), textos e known bugs por passo."""
    rota = "/"
    passos = []
    known = []
    fixtures = []
    for st in trace.get("steps", []):
        ac = st.get("action") or {}
        if ac.get("kind") == "goto" and isinstance(ac.get("path"), str):
            rota = ac["path"]
        rota_passo = rota
        textos = textos_do_alvo({k: v for k, v in ac.items() if k != "path"})
        for cp in st.get("checkpoints") or []:
            ck = cp.get("check") or {}
            if ck.get("kind") == "url" and isinstance(ck.get("path"), str):
                rota = ck["path"]  # vale do próximo passo em diante (a ação deste já levou até lá)
            textos += textos_do_alvo(ck)
            if cp.get("observed") == "failed":
                known.append(cp.get("id"))
        if ac.get("kind") == "upload":
            fixtures += list(ac.get("files") or [])
        passos.append({"id": st.get("id"), "intent": st.get("intent", ""), "rota": rota_passo,
                       "rota_depois": rota, "textos": sorted(set(textos))})
    return {"passos": passos, "known_bugs": [k for k in known if k], "fixtures": fixtures}


def hash_trace_wat(trace: dict) -> str:
    """SHA-256 do JSON com chaves ordenadas (como o cabeçalho do teste diz). Só informativo."""
    s = json.dumps(trace, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return sha256_bytes(s.encode("utf-8"))


def achar_teste(tests_dir: Path, nome: str) -> Path | None:
    cand = [tests_dir / f"{nome}.spec.ts", tests_dir / f"{nome}.test.ts"]
    for c in cand:
        if c.is_file():
            return c
    alvo = f"// Trace: {nome}\n"
    for p in sorted(tests_dir.glob("*.ts")):
        try:
            if alvo in p.read_text(encoding="utf-8", errors="replace")[:2000]:
                return p
        except OSError:
            pass
    return None


def segredos_do_ambiente() -> list[str]:
    """Valores de senha das contas fictícias (contas.env já carregado no ambiente)."""
    vals = []
    for k, v in os.environ.items():
        if k.startswith("CONTA_") and k.endswith("_SENHA") and len(v) >= 6:
            vals.append(v)
    return vals


# ---------------------------------------------------------------- guardar

def cmd_guardar(a) -> int:
    if not ALVO_RE.match(a.alvo) or not SHA_RE.match(a.sha):
        print("alvo ou sha inválido", file=sys.stderr)
        return 2
    wat = Path(a.rodada) / "web-agent-testers"
    traces = sorted((wat / "traces").glob("*.json"))
    if not traces:
        print("guardar: nenhum trace em", wat / "traces")
        return 0
    destino = RAIZ / a.alvo / a.sha
    segredos = segredos_do_ambiente()
    regs, recusados = [], []
    for tp in traces:
        bruto = tp.read_bytes()
        try:
            tr = json.loads(bruto)
        except json.JSONDecodeError as e:
            recusados.append((tp.name, f"json inválido: {e}"))
            continue
        nome = str(tr.get("id") or tp.stem)
        if not NOME_RE.match(nome):
            recusados.append((tp.name, "nome fora do padrão"))
            continue
        teste = achar_teste(wat / "tests", nome)
        if not teste:
            recusados.append((nome, "sem teste compilado (rodar wat compile)"))
            continue
        tb = teste.read_bytes()
        if any(s.encode() in bruto or s.encode() in tb for s in segredos):
            recusados.append((nome, "valor de senha dentro do trace/teste (L7): não guardado"))
            continue
        persona = (tr.get("persona") or {}).get("id") or nome.split("-", 1)[0]
        aparelho = ((tr.get("persona") or {}).get("context") or {}).get("device", "")
        rs = resumo_trace(tr)
        avisos = []
        if persona not in PERSONAS:
            avisos.append(f"persona {persona} fora das 3 do clube")
        if aparelho not in APARELHOS:
            avisos.append(f"aparelho '{aparelho}' não é 390/1440 do clube")
        hdr = re.search(r"// Trace hash: sha256:([0-9a-f]{64})", tb[:3000].decode("utf-8", "replace"))
        (destino / "traces").mkdir(parents=True, exist_ok=True)
        (destino / "tests").mkdir(parents=True, exist_ok=True)
        (destino / "traces" / f"{nome}.json").write_bytes(bruto)
        (destino / "tests" / f"{nome}.spec.ts").write_bytes(tb)
        for fx in rs["fixtures"]:
            src = wat / "fixtures" / fx
            if src.is_file() and ".." not in Path(fx).parts:
                d = destino / "fixtures" / fx
                d.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, d)
        regs.append({
            "nome": nome, "persona": persona, "aparelho": aparelho,
            "trace_sha256": sha256_bytes(bruto), "teste_sha256": sha256_bytes(tb),
            "hash_no_cabecalho": hdr.group(1) if hdr else None,
            "hash_confere": (hdr.group(1) == hash_trace_wat(tr)) if hdr else None,
            "passos": len(rs["passos"]), "rotas": sorted({p["rota"] for p in rs["passos"]}),
            "known_bugs": rs["known_bugs"], "fixtures": rs["fixtures"], "avisos": avisos,
        })
    man_p = destino / "manifesto.json"
    man = ler_json(man_p) or {"versao": VERSAO, "alvo": a.alvo, "sha": a.sha, "caminhos": {}}
    for r in regs:
        man["caminhos"][r["nome"]] = {**r, "gravado_em": agora(), "rodada": a.rodada_id}
    if regs:
        escrever_json(man_p, man)
    with indice_travado() as ind:
        al = ind["alvos"].setdefault(a.alvo, {"shas": []})
        ent = next((s for s in al["shas"] if s["sha"] == a.sha), None)
        if not ent:
            ent = {"sha": a.sha, "gravado_em": agora(), "rodadas": []}
            al["shas"].append(ent)
        if a.rodada_id and a.rodada_id not in ent["rodadas"]:
            ent["rodadas"].append(a.rodada_id)
        ent["caminhos"] = len(man["caminhos"])
        al["ultimo"] = a.sha
        for r in regs:
            c = ind["caminhos"].setdefault(r["nome"], {
                "persona": r["persona"], "aparelho": r["aparelho"], "estado": "estagio",
                "versoes": [], "stats": novo_stats()})
            ref = f"{a.alvo}/{a.sha}"
            mudou = not c["versoes"] or c["versoes"][-1]["trace_sha256"] != r["trace_sha256"]
            c["versoes"] = [v for v in c["versoes"] if v["ref"] != ref]
            c["versoes"].append({"ref": ref, "trace_sha256": r["trace_sha256"], "em": agora()})
            c["rotas"] = r["rotas"]
            if c["estado"] == "descartado" or (mudou and a.alvo == "base"):
                c["estado"] = "estagio"   # versão nova da base passa pelo estágio de novo
            c["stats"]["no_diff_seguidas"] = 0
    print(f"guardar: {len(regs)} caminhos em {destino}")
    for n, m in recusados:
        print(f"  recusado {n}: {m}")
    return 0 if not recusados else 1


def novo_stats() -> dict:
    return {"replays": 0, "passou": 0, "verdes_seguidos": 0, "instavel": [], "quebrou_no_diff": 0,
            "quebrou_fora": 0, "no_diff_seguidas": 0, "ultima": None, "quarentena_desde": None}


# ---------------------------------------------------------------- montar

def versao_para(c: dict, alvo: str | None, de: str) -> str | None:
    """Qual versão (ref alvo/sha) de um caminho entra no replay.
    catalogo: a versão da PR (se replay de pr-N e ela gravou o caminho), senão a última da base."""
    refs = [v["ref"] for v in c["versoes"]]
    if "/" in de:
        return de if de in refs else None
    if de in ("base",) or (de.startswith("pr-")):
        cand = [r for r in refs if r.startswith(de + "/")]
        return cand[-1] if cand else None
    # catalogo
    if alvo and alvo.startswith("pr-"):
        cand = [r for r in refs if r.startswith(alvo + "/")]
        if cand:
            return cand[-1]
    cand = [r for r in refs if r.startswith("base/")]
    return cand[-1] if cand else None


def cmd_montar(a) -> int:
    para = Path(a.para)
    ind = ler_json(RAIZ / "indice.json") or {"caminhos": {}}
    if any(p.is_symlink() for p in (para, *para.parents)):
        print("montar: --para não pode passar por link simbólico", file=sys.stderr)
        return 2
    for sub in ("tests", "traces", "fixtures"):
        destino = para / sub
        if destino.is_symlink() or not destino.is_dir():
            destino.unlink(missing_ok=True)
        else:
            shutil.rmtree(destino)
    sel = []
    for nome, c in sorted(ind["caminhos"].items()):
        if c.get("estado") == "descartado":
            continue
        if a.nomes and nome not in a.nomes:
            continue
        if not a.incluir_estagio and c.get("estado") == "estagio" and not a.nomes:
            # estágio só entra no replay do próprio alvo (pra estabilizar), nunca como linha de base
            ref = versao_para(c, a.alvo, a.de)
            if not (ref and a.alvo and ref.startswith(a.alvo + "/")):
                continue
        ref = versao_para(c, a.alvo, a.de)
        if not ref:
            continue
        src = RAIZ / ref
        t = src / "tests" / f"{nome}.spec.ts"
        if not t.is_file():
            continue
        (para / "tests").mkdir(parents=True, exist_ok=True)
        shutil.copyfile(t, para / "tests" / f"{nome}.spec.ts")
        tr = src / "traces" / f"{nome}.json"
        (para / "traces").mkdir(parents=True, exist_ok=True)
        if tr.is_file():
            shutil.copyfile(tr, para / "traces" / f"{nome}.json")
        if (src / "fixtures").is_dir():
            shutil.copytree(src / "fixtures", para / "fixtures", dirs_exist_ok=True)
        sel.append({"nome": nome, "ref": ref, "estado": c.get("estado"), "persona": c.get("persona"),
                    "aparelho": c.get("aparelho")})
    escrever_json(para / "selecao.json", {"sha_novo": a.sha_novo, "alvo": a.alvo, "de": a.de,
                                          "montado_em": agora(), "testes": sel})
    print(f"montar: {len(sel)} testes em {para}")
    return 0 if sel else 5


# ---------------------------------------------------------------- registrar / estabilizar / promover

def cmd_registrar(a) -> int:
    cl = ler_json(Path(a.classificacao))
    hoje = dt.date.today()
    jan = dt.timedelta(days=POLITICA["quarentena_janela_dias"])
    mudancas = []
    with indice_travado() as ind:
        for t in cl["testes"]:
            c = ind["caminhos"].get(t["nome"])
            if not c:
                continue
            s = c.setdefault("stats", novo_stats())
            classe = t["classe"]
            if classe in ("ambiente", "nao-rodou"):
                continue  # não conta contra o teste
            s["replays"] += 1
            s["ultima"] = {"classe": classe, "sha": cl.get("sha_novo"), "em": agora(),
                           "confianca": t.get("confianca"), "tela_sumiu": t.get("tela_sumiu")}
            if classe == "passou":
                s["passou"] += 1
                s["verdes_seguidos"] += 1
                s["no_diff_seguidas"] = 0
            else:
                s["verdes_seguidos"] = 0
            if classe == "instavel":
                s["instavel"].append({"em": hoje.isoformat(), "sha": cl.get("sha_novo"),
                                      "tentativas": t.get("tentativas")})
            if classe == "quebrou-no-diff":
                s["quebrou_no_diff"] += 1
                s["no_diff_seguidas"] += 1
            if classe == "quebrou-fora-do-diff":
                s["quebrou_fora"] += 1
            recentes = [e for e in s["instavel"] if hoje - dt.date.fromisoformat(e["em"]) <= jan]
            if c["estado"] != "quarentena" and len(recentes) >= POLITICA["quarentena_eventos"]:
                c["estado"] = "quarentena"
                s["quarentena_desde"] = hoje.isoformat()
                mudancas.append(f"{t['nome']}: quarentena ({len(recentes)} instáveis em 14 dias)")
            elif c["estado"] == "quarentena" and s["verdes_seguidos"] >= POLITICA["sair_quarentena_verdes"]:
                c["estado"] = "ativo"
                s["quarentena_desde"] = None
                mudancas.append(f"{t['nome']}: saiu da quarentena ({s['verdes_seguidos']} verdes seguidos)")
    for m in mudancas:
        print(m)
    print(f"registrar: {len(cl['testes'])} resultados")
    return 0


def cmd_estabilizar(a) -> int:
    """Rodada de estabilidade: replay.sh --estabilidade 5 no PRÓPRIO head; 5/5 = ativo; senão fica no estágio."""
    cl = ler_json(Path(a.classificacao))
    n_exig = POLITICA["estagio_repeticoes"]
    with indice_travado() as ind:
        for t in cl["testes"]:
            c = ind["caminhos"].get(t["nome"])
            if not c or c.get("estado") != "estagio":
                continue
            tent = t.get("tentativas") or []
            if not tent:
                print(f"{t['nome']}: sem tentativas registradas")
                continue
            if len(tent) >= n_exig and all(x == "passed" for x in tent):
                c["estado"] = "ativo"
                print(f"{t['nome']}: ativo ({len(tent)}/{len(tent)})")
            else:
                c.setdefault("estagio_falhas", []).append({"em": agora(), "tentativas": tent})
                print(f"{t['nome']}: segue em estágio ({tent.count('passed')}/{len(tent)})")
    return 0


def cmd_promover(a) -> int:
    """PR mergeada na base: cada caminho gravado no head final da PR vira a versão 'base' (sem modelo)."""
    alvo = f"pr-{a.pr}"
    src = RAIZ / alvo / a.sha
    man = ler_json(src / "manifesto.json")
    if not man:
        print("promover: sem manifesto em", src, file=sys.stderr)
        return 2
    dst = RAIZ / "base" / a.sha
    for sub in ("tests", "traces", "fixtures"):
        if (src / sub).is_dir():
            shutil.copytree(src / sub, dst / sub, dirs_exist_ok=True)
    mb = ler_json(dst / "manifesto.json") or {"versao": VERSAO, "alvo": "base", "sha": a.sha, "caminhos": {}}
    mb["caminhos"].update(man["caminhos"])
    escrever_json(dst / "manifesto.json", mb)
    with indice_travado() as ind:
        al = ind["alvos"].setdefault("base", {"shas": []})
        if not any(s["sha"] == a.sha for s in al["shas"]):
            al["shas"].append({"sha": a.sha, "gravado_em": agora(), "rodadas": [f"promovido-de-{alvo}"],
                               "caminhos": len(mb["caminhos"])})
        al["ultimo"] = a.sha
        for nome, r in man["caminhos"].items():
            c = ind["caminhos"].get(nome)
            if not c:
                continue
            c["versoes"].append({"ref": f"base/{a.sha}", "trace_sha256": r["trace_sha256"], "em": agora(),
                                 "promovido_de": alvo})
            c["stats"]["no_diff_seguidas"] = 0
        ind["alvos"].setdefault(alvo, {"shas": []})["mergeada"] = {"sha": a.sha, "em": agora()}
    print(f"promover: {len(man['caminhos'])} caminhos de {alvo}/{a.sha[:7]} viraram base")
    return 0


# ---------------------------------------------------------------- manter / limpar

def politica_acoes(ind: dict, hoje: dt.date | None = None) -> list[dict]:
    hoje = hoje or dt.date.today()
    acoes = []
    for nome, c in sorted(ind.get("caminhos", {}).items()):
        s = c.get("stats") or novo_stats()
        est = c.get("estado")
        if est == "descartado":
            continue
        if est == "quarentena" and s.get("quarentena_desde"):
            dias = (hoje - dt.date.fromisoformat(s["quarentena_desde"])).days
            if dias >= POLITICA["descartar_quarentena_dias"]:
                acoes.append({"nome": nome, "acao": "descartar",
                              "motivo": f"em quarentena há {dias} dias sem {POLITICA['sair_quarentena_verdes']} verdes seguidos; regravar o caminho do zero se a tela ainda importa"})
        if s.get("no_diff_seguidas", 0) >= POLITICA["regravar_no_diff_seguidas"]:
            acoes.append({"nome": nome, "acao": "regravar",
                          "motivo": f"quebrou por mudança do diff em {s['no_diff_seguidas']} rodadas seguidas sem versão nova: explorar de novo com o Pi focado em {', '.join(c.get('rotas') or ['?'])}"})
        if not any(v["ref"].startswith("base/") for v in c.get("versoes", [])):
            prs = {v["ref"].split("/")[0] for v in c.get("versoes", [])}
            mergeadas = [p for p in prs if (ind.get("alvos", {}).get(p) or {}).get("mergeada")]
            fechada_sem_merge = [p for p in prs if (ind.get("alvos", {}).get(p) or {}).get("fechada")]
            if fechada_sem_merge and not mergeadas:
                acoes.append({"nome": nome, "acao": "descartar",
                              "motivo": "só existe numa PR fechada sem merge"})
        ult = s.get("ultima") or {}
        if ult.get("classe") == "quebrou-no-diff" and ult.get("tela_sumiu"):
            acoes.append({"nome": nome, "acao": "descartar", "motivo": "a tela do caminho saiu do clube"})
    return acoes


def cmd_manter(a) -> int:
    ind = ler_json(RAIZ / "indice.json") or {"caminhos": {}, "alvos": {}}
    acoes = politica_acoes(ind)
    for x in acoes:
        print(f"{x['acao']:9} {x['nome']}: {x['motivo']}")
    if a.aplicar:
        with indice_travado() as ind2:
            for x in acoes:
                if x["acao"] == "descartar" and x["nome"] in ind2["caminhos"]:
                    ind2["caminhos"][x["nome"]]["estado"] = "descartado"
                    ind2["caminhos"][x["nome"]]["descartado"] = {"em": agora(), "motivo": x["motivo"]}
                elif x["acao"] == "regravar" and x["nome"] in ind2["caminhos"]:
                    ind2["caminhos"][x["nome"]]["regravar"] = {"pedido_em": agora(), "motivo": x["motivo"]}
        print(f"manter: {len(acoes)} ações aplicadas (descartar marca estado; regravar vira pedido pra esteira)")
    if a.fechar_pr:
        with indice_travado() as ind2:
            ind2["alvos"].setdefault(f"pr-{a.fechar_pr}", {"shas": []})["fechada"] = {"em": agora()}
    return 0


def cmd_limpar(a) -> int:
    ind = ler_json(RAIZ / "indice.json") or {"caminhos": {}, "alvos": {}}
    usados = {v["ref"] for c in ind["caminhos"].values() if c.get("estado") != "descartado"
              for v in c.get("versoes", [])[-2:]}  # versão atual + a anterior (pra comparar)
    apagar = []
    for alvo, al in ind.get("alvos", {}).items():
        shas = [s["sha"] for s in al.get("shas", [])]
        guardar = set(shas[-a.manter_shas:])
        for sha in shas:
            ref = f"{alvo}/{sha}"
            if sha not in guardar and ref not in usados and (RAIZ / ref).is_dir():
                apagar.append(ref)
    for ref in apagar:
        print("apagar", ref)
        if a.aplicar:
            shutil.rmtree(RAIZ / ref)
    if a.aplicar and apagar:
        with indice_travado() as ind2:
            for ref in apagar:
                alvo, sha = ref.split("/")
                al = ind2["alvos"][alvo]
                al["shas"] = [s for s in al["shas"] if s["sha"] != sha]
    return 0


# ---------------------------------------------------------------- exportar (CI futuro)

CONFIG_CI = """// Gerado por compilados.py exportar. Só entra no CI quando a central mandar
// (depende da esteira de prints dividida em jobs 390/1440). Não sobe artefato (cota do Actions).
import { defineConfig } from "@playwright/test";
import os from "node:os";

const cpus = Math.max(1, Math.min(os.availableParallelism?.() ?? os.cpus().length, 2));
export default defineConfig({
  testDir: "tests",
  workers: Number(process.env.REPLAY_WORKERS ?? cpus),
  retries: 2,               // = 3 tentativas, mesma política do replay no Nonve
  timeout: 120_000,
  expect: { timeout: 10_000 },
  reporter: [["list"], ["json", { outputFile: "replay.json" }]],
  use: { trace: "off", screenshot: "only-on-failure", baseURL: process.env.BASE_URL },
  // os aparelhos (390x844 dsf 3 / 1440x900) já vêm dentro de cada teste (test.use do wat)
});
"""


def cmd_exportar(a) -> int:
    para = Path(a.para)
    rc = cmd_montar(argparse.Namespace(para=str(para), sha_novo="(ci)", alvo="base", de="base",
                                       nomes=None, incluir_estagio=False))
    if rc not in (0,):
        return rc
    # no CI só entra o que está ativo (sem estágio e sem quarentena)
    sel = ler_json(para / "selecao.json")
    fora = [t for t in sel["testes"] if t["estado"] != "ativo"]
    for t in fora:
        (para / "tests" / f"{t['nome']}.spec.ts").unlink(missing_ok=True)
    sel["testes"] = [t for t in sel["testes"] if t["estado"] == "ativo"]
    escrever_json(para / "selecao.json", sel)
    (para / "playwright.config.ts").write_text(CONFIG_CI, encoding="utf-8")
    (para / "LEIA.md").write_text(
        "# Testes dos testadores do clube (compilados, sem modelo)\n\n"
        "Gerados pelo web-agent-testers (formato ecr.trace/0) e exportados do Nonve.\n"
        "Rodar: `BASE_URL=http://localhost:8080 npx playwright test -c playwright.config.ts` com o clube local "
        "de seed fictício e as variáveis CONTA_MEMBRO_EMAIL/SENHA e CONTA_ADMIN_EMAIL/SENHA.\n"
        "Nunca editar um .spec.ts à mão: mudar o trace em traces/ e compilar com `wat compile`.\n"
        f"Testes: {len(sel['testes'])} (só os ativos; estágio e quarentena ficam fora).\n", encoding="utf-8")
    print(f"exportar: {len(sel['testes'])} testes ativos em {para} ({len(fora)} fora: estágio/quarentena)")
    return 0


def cmd_listar(a) -> int:
    ind = ler_json(RAIZ / "indice.json") or {"caminhos": {}, "alvos": {}}
    for alvo, al in sorted(ind["alvos"].items()):
        print(f"{alvo}: {len(al.get('shas', []))} shas, último {str(al.get('ultimo', ''))[:7]}"
              + (" (mergeada)" if al.get("mergeada") else "") + (" (fechada)" if al.get("fechada") else ""))
    for nome, c in sorted(ind["caminhos"].items()):
        s = c.get("stats") or {}
        print(f"  {nome:40} {c.get('estado'):10} versões {len(c.get('versoes', []))} "
              f"replays {s.get('replays', 0)} instáveis {len(s.get('instavel', []))}")
    return 0


def main(argv=None) -> int:
    global RAIZ
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--raiz", help="pasta dos compilados (padrão: $COMPILADOS ou /testers/compilados)")
    sp = p.add_subparsers(dest="cmd", required=True)
    g = sp.add_parser("guardar"); g.add_argument("--rodada", required=True); g.add_argument("--alvo", required=True)
    g.add_argument("--sha", required=True); g.add_argument("--rodada-id", default="")
    m = sp.add_parser("montar"); m.add_argument("--para", required=True); m.add_argument("--sha-novo", required=True)
    m.add_argument("--alvo"); m.add_argument("--de", default="catalogo"); m.add_argument("--nomes", nargs="*")
    m.add_argument("--incluir-estagio", action="store_true")
    r = sp.add_parser("registrar"); r.add_argument("--classificacao", required=True)
    e = sp.add_parser("estabilizar"); e.add_argument("--classificacao", required=True)
    pr = sp.add_parser("promover"); pr.add_argument("--pr", required=True); pr.add_argument("--sha", required=True)
    mt = sp.add_parser("manter"); mt.add_argument("--aplicar", action="store_true"); mt.add_argument("--fechar-pr")
    li = sp.add_parser("limpar"); li.add_argument("--manter-shas", type=int, default=POLITICA["manter_shas_por_pr"])
    li.add_argument("--aplicar", action="store_true")
    ex = sp.add_parser("exportar"); ex.add_argument("--para", required=True)
    sp.add_parser("listar")
    a = p.parse_args(argv)
    if a.raiz:
        RAIZ = Path(a.raiz)
    return {"guardar": cmd_guardar, "montar": cmd_montar, "registrar": cmd_registrar,
            "estabilizar": cmd_estabilizar, "promover": cmd_promover, "manter": cmd_manter,
            "limpar": cmd_limpar, "exportar": cmd_exportar, "listar": cmd_listar}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
