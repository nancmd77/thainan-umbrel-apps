#!/usr/bin/env python3
"""Classifica o replay dos testes compilados contra um head novo (sem modelo).

Entrada: pasta do replay montada pelo replay.sh:
  selecao.json (compilados.py montar), traces/<nome>.json, passadas/passada-<k>.json (reporter json do
  Playwright, uma por tentativa), passadas/carga-<k>.txt (load1 no início da tentativa), e opcionalmente
  --diff (lista de arquivos de `git diff --name-only base...head`, como work/esteira/rotas/<pr>-<head7>.diff.txt),
  --patch (diff unificado do mesmo intervalo) e --rotas (work/personas/rotas.json).

Classes (uma por teste):
  passou                 passou na 1ª tentativa (known bugs ainda lá / corrigidos vão como informação)
  instavel               falhou e passou em outra tentativa (flaky): não é quebra; vai pro registro
  quebrou-no-diff        falhou em TODAS as tentativas e a falha é explicável pelo diff (mudança intencional
                         provável): o texto esperado saiu no patch, ou a tela da falha é de arquivo tocado,
                         ou o diff mexe em peça compartilhada (confiança baixa). Pede regravar, não é bug.
  quebrou-fora-do-diff   falhou em TODAS as tentativas numa tela que o diff não toca: candidato a regressão,
                         vai pra triagem com print (triagem humana antes de virar achado)
  ambiente               clube local fora/caído (conexão recusada, 502, navegador não abriu): não conta
  nao-rodou              teste selecionado que não apareceu no relatório (erro de carga do arquivo)
Teste em quarentena que quebra fica com a classe dele, mas marcado "quarentena": true (triagem com prioridade baixa).
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from compilados import resumo_trace, ler_json, escrever_json, agora  # noqa: E402

AMBIENTE_RE = re.compile(
    r"ERR_CONNECTION_REFUSED|ECONNREFUSED|ERR_CONNECTION_RESET|ERR_NAME_NOT_RESOLVED|ERR_EMPTY_RESPONSE|"
    r"ERR_INTERNET_DISCONNECTED|502 Bad Gateway|503 Service Unavailable|browserType\.launch|"
    r"Executable doesn't exist|Target page, context or browser has been closed|Browser closed|"
    r"Worker process exited unexpectedly|Test timeout of \d+ms exceeded while setting up|"
    r"\bKilled\b|exit code 137|SIGKILL", re.I)
STEP_RE = re.compile(r"^(s\d+):\s*(.*)$")
CHECK_RE = re.compile(r"//\s*(s\d+-[A-Za-z]+-\d+)")
CHECK_ID_RE = re.compile(r"\b(s\d+-[A-Za-z]+-\d+)\b")
LOCATOR_STR_RE = re.compile(r"""(?:getByText|getByRole|getByLabel|getByPlaceholder|getByTitle|getByAltText|name:)\s*\(?\s*['"]([^'"]{3,})['"]""")


# ---------------------------------------------------------------- leitura do relatório do Playwright

def _specs(suite: dict):
    for sp in suite.get("specs", []) or []:
        yield suite, sp
    for sub in suite.get("suites", []) or []:
        yield from _specs(sub)


def nome_do_arquivo(f: str) -> str:
    base = Path(f).name
    for suf in (".spec.ts", ".test.ts", ".ts"):
        if base.endswith(suf):
            return base[: -len(suf)]
    return base


def ler_passada(caminho: Path) -> dict[str, dict]:
    """nome -> {status, erro, passo, check, anotacoes, prints, url}. Um teste por arquivo (wat)."""
    rep = ler_json(caminho) or {}
    out: dict[str, dict] = {}
    for suite in rep.get("suites", []) or []:
        for su, sp in _specs(suite):
            nome = nome_do_arquivo(sp.get("file") or su.get("file") or su.get("title") or "")
            for t in sp.get("tests", []) or []:
                res = (t.get("results") or [{}])[-1]
                st = res.get("status") or ("passed" if t.get("status") == "expected" else "failed")
                anot = list(t.get("annotations") or []) + list(res.get("annotations") or [])
                erros = [res.get("error")] if res.get("error") else []
                erros += [e for e in (res.get("errors") or []) if e and e not in erros]
                msg = "\n".join(_texto_erro(e) for e in erros).strip()
                passo, intent, err_passo = passo_falho(res.get("steps") or [])
                check = None
                for e in erros:
                    m = CHECK_RE.search((e or {}).get("snippet") or "") or CHECK_RE.search((e or {}).get("message") or "")
                    if m:
                        check = m.group(1)
                        break
                prints = [a.get("path") for a in (res.get("attachments") or [])
                          if a.get("path") and (a.get("contentType") or "").startswith("image/")]
                url = next((a.get("description") for a in anot if a.get("type") == "replay-url-na-falha"), None)
                out[nome] = {"status": st, "erro": msg[:4000], "passo": passo, "intent": intent,
                             "erro_passo": err_passo, "check": check, "anotacoes": anot,
                             "prints": prints, "url": url}
    return out


def _texto_erro(e: dict) -> str:
    if not e:
        return ""
    return re.sub(r"\x1b\[[0-9;]*m", "", (e.get("message") or "") + "\n" + (e.get("snippet") or ""))


def passo_falho(steps: list) -> tuple[str | None, str, str]:
    for s in steps:
        m = STEP_RE.match(s.get("title") or "")
        if m and s.get("error"):
            return m.group(1), m.group(2), _texto_erro(s["error"])[:1500]
    return None, "", ""


def known_bugs(anot: list) -> tuple[list[str], list[str]]:
    ainda, corrigidos = [], []
    for a in anot:
        tipo = (a.get("type") or "").lower()
        desc = a.get("description") or ""
        ids = CHECK_ID_RE.findall(desc) or [desc]
        if "known bug" in tipo:
            ainda += ids
        elif "bug fixed" in tipo:
            corrigidos += ids
    return sorted(set(ainda)), sorted(set(corrigidos))


# ---------------------------------------------------------------- diff -> telas

def telas_da_rota(rota: str | None, rotas: dict) -> list[str]:
    if not rota:
        return []
    caminho = re.sub(r"^[a-z]+://[^/]+", "", rota).split("?")[0].split("#")[0] or "/"
    out = []
    for t in rotas.get("telas", []):
        r = t.get("rota") or ""
        if (r == "/" and caminho == "/") or (r != "/" and (caminho == r or caminho.startswith(r.rstrip("/") + "/"))):
            out.append(t["id"])
    return out


def mapa_diff(arquivos: list[str], rotas: dict) -> dict:
    telas, compart, sem_tela = set(), [], []
    pref_comp = (rotas.get("compartilhados") or {}).get("prefixos") or []
    for f in arquivos:
        if not f.startswith("clube-app/") or f.startswith("clube-app/e2e/"):
            continue
        app = f.removeprefix("clube-app/")
        hit = False
        for t in rotas.get("telas", []):
            if any(f.startswith(p) for p in t.get("arquivos", [])):
                telas.add(t["id"])
                hit = True
        if (any(f.startswith(p) for p in pref_comp)
                or app.startswith(("server/", "supabase/", "public/", "vite.config.", "tailwind.config.", "postcss.config."))
                or app in {"index.html", "package.json", "package-lock.json", "npm-shrinkwrap.json",
                           "pnpm-lock.yaml", "yarn.lock", "bun.lock", "bun.lockb"}):
            compart.append(f)
            hit = True
        if not hit:
            sem_tela.append(f)
    return {"telas": sorted(telas), "compartilhados": compart, "sem_tela": sem_tela, "arquivos": len(arquivos)}


def linhas_patch(patch: str) -> tuple[str, str]:
    rem, add = [], []
    for ln in patch.splitlines():
        if ln.startswith("---") or ln.startswith("+++"):
            continue
        if ln.startswith("-"):
            rem.append(ln[1:])
        elif ln.startswith("+"):
            add.append(ln[1:])
    return "\n".join(rem).lower(), "\n".join(add).lower()


# ---------------------------------------------------------------- classificação

def classificar_um(nome: str, tentativas: list[dict | None], passos_trace: list[dict], dmap: dict | None,
                   patch_rem: str, patch_add: str, rotas: dict, estado: str | None) -> dict:
    sts = [(t or {}).get("status", "ausente") for t in tentativas]
    r = {"nome": nome, "tentativas": sts, "estado_caminho": estado, "quarentena": estado == "quarentena"}
    ult_falha = next((t for t in reversed(tentativas) if t and t.get("status") not in ("passed", "skipped")), None)
    prim = tentativas[0] if tentativas else None
    kb_ainda, kb_corr = known_bugs((tentativas[-1] or {}).get("anotacoes", []) if tentativas else [])
    r["known_bugs"] = {"ainda": kb_ainda, "corrigidos": kb_corr}
    if not prim:
        return {**r, "classe": "nao-rodou", "motivo": "o teste não apareceu no relatório (erro ao carregar o arquivo?)", "confianca": "-"}
    if all(s == "passed" for s in sts):
        return {**r, "classe": "passou", "motivo": f"passou ({len(sts)}/{len(sts)})", "confianca": "-"}
    if all(s == "skipped" for s in sts):
        return {**r, "classe": "nao-rodou", "motivo": "pulado", "confianca": "-"}
    falha = ult_falha or prim
    r.update({"passo": falha.get("passo"), "intent": falha.get("intent"), "check": falha.get("check"),
              "erro": (falha.get("erro_passo") or falha.get("erro") or "")[:1500], "url_na_falha": falha.get("url"),
              "prints": [p for t in tentativas if t for p in t.get("prints", [])]})
    if any(AMBIENTE_RE.search((t or {}).get("erro") or "") for t in tentativas if t and t.get("status") != "passed"):
        if not any(s == "passed" for s in sts):
            return {**r, "classe": "ambiente", "motivo": "clube local ou navegador fora durante o teste", "confianca": "alta"}
    if any(s == "passed" for s in sts):
        return {**r, "classe": "instavel", "motivo": f"passou {sts.count('passed')} de {len(sts)} tentativas (flaky)", "confianca": "alta"}

    # quebrou em todas as tentativas: no diff ou fora?
    passo = next((p for p in passos_trace if p["id"] == r["passo"]), None)
    rota_trace = passo["rota"] if passo else None
    rota = r["url_na_falha"] or rota_trace
    telas = telas_da_rota(rota, rotas)
    r["rota_na_falha"] = rota
    r["telas_na_falha"] = telas
    # a rota que o passo abria não existe mais (o clube redirecionou) e o diff mexeu no mapa de rotas
    if (passo and r["url_na_falha"] and rota_trace and dmap
            and any(f.endswith("src/App.tsx") for f in dmap["compartilhados"])):
        aberto = re.sub(r"^[a-z]+://[^/]+", "", r["url_na_falha"]).split("?")[0] or "/"
        if aberto != rota_trace and aberto in ("/", "/login") and rota_trace not in ("/", "/login"):
            r["tela_sumiu"] = True
    if dmap is None:
        return {**r, "classe": "quebrou-fora-do-diff",
                "motivo": "quebrou nas tentativas todas e não há diff (replay da base): regressão candidata", "confianca": "media"}
    # 1) texto esperado pelo passo saiu no patch (e não voltou igual)
    textos = list(passo["textos"]) if passo else []
    textos += LOCATOR_STR_RE.findall(r["erro"])
    sumiu = [s for s in dict.fromkeys(textos) if s.lower() in patch_rem and s.lower() not in patch_add]
    if sumiu:
        tocou = bool(set(telas) & set(dmap["telas"])) or not telas or bool(dmap["compartilhados"])
        return {**r, "classe": "quebrou-no-diff", "confianca": "alta" if tocou else "media",
                "motivo": f"o diff tirou o texto que o passo espera: {', '.join(repr(s) for s in sumiu[:3])}"}
    # 2) a tela da falha é de arquivo tocado pelo diff
    tocadas = sorted(set(telas) & set(dmap["telas"]))
    if tocadas:
        return {**r, "classe": "quebrou-no-diff", "confianca": "media",
                "motivo": f"quebrou em tela que o diff mexe ({', '.join(tocadas)}); conferir no print se a mudança é a pretendida"}
    # 3) diff em peça compartilhada: tudo pode ter mudado; não dá pra separar
    if dmap["compartilhados"]:
        return {**r, "classe": "quebrou-no-diff", "confianca": "baixa", "triagem": True,
                "motivo": f"diff mexe em peça compartilhada ({', '.join(dmap['compartilhados'][:3])}): pode ser intencional; vai pra triagem"}
    return {**r, "classe": "quebrou-fora-do-diff", "confianca": "media" if telas else "baixa",
            "motivo": f"quebrou em {', '.join(telas) or rota or 'tela desconhecida'}, que o diff não toca: regressão candidata"}


def classificar(pasta: Path, diff: list[str] | None, patch: str, rotas: dict, indice: dict | None,
                sha_novo: str, alvo: str | None) -> dict:
    sel = ler_json(pasta / "selecao.json") or {"testes": []}
    passadas = sorted((pasta / "passadas").glob("passada-*.json"), key=lambda p: int(re.sub(r"\D", "", p.stem) or 0))
    lidas = [ler_passada(p) for p in passadas]
    cargas = []
    for p in passadas:
        c = pasta / "passadas" / p.name.replace("passada-", "carga-").replace(".json", ".txt")
        cargas.append(c.read_text().strip() if c.is_file() else "")
    dmap = mapa_diff(diff, rotas) if diff is not None else None
    rem, add = linhas_patch(patch or "")
    testes = []
    for t in sel["testes"]:
        nome = t["nome"]
        tentativas = []
        for i, pl in enumerate(lidas):
            if nome in pl:
                tentativas.append(pl[nome])
            elif i == 0:
                tentativas.append(None)
        tr = ler_json(pasta / "traces" / f"{nome}.json") or {}
        passos = resumo_trace(tr)["passos"] if tr else []
        estado = ((indice or {}).get("caminhos", {}).get(nome) or {}).get("estado") or t.get("estado")
        c = classificar_um(nome, tentativas, passos, dmap, rem, add, rotas, estado)
        c.update({"persona": t.get("persona"), "aparelho": t.get("aparelho"), "origem": t.get("ref")})
        testes.append(c)
    # muitos "fora do diff" com o mesmo erro de navegação = ambiente, não N regressões
    fora = [x for x in testes if x["classe"] == "quebrou-fora-do-diff"]
    if len(testes) >= 4 and len(fora) >= 0.8 * len(testes):
        assin = {re.sub(r"\d+", "#", (x.get("erro") or "")[:120]) for x in fora}
        if len(assin) == 1:
            for x in fora:
                x["classe"], x["motivo"] = "ambiente", "todos quebraram com o mesmo erro: clube local suspeito"
    resumo = {k: sum(1 for x in testes if x["classe"] == k) for k in
              ("passou", "instavel", "quebrou-no-diff", "quebrou-fora-do-diff", "ambiente", "nao-rodou")}
    return {"versao": 1, "sha_novo": sha_novo, "alvo": alvo, "gerado_em": agora(), "tentativas": len(lidas),
            "carga_por_tentativa": cargas, "diff": dmap, "resumo": resumo, "testes": testes}


# ---------------------------------------------------------------- saída

ROTULO = {"passou": "passou", "instavel": "instável (flaky)", "quebrou-no-diff": "quebrou pela mudança do diff",
          "quebrou-fora-do-diff": "quebrou fora do diff (candidato a regressão)", "ambiente": "ambiente",
          "nao-rodou": "não rodou"}


def resumo_md(cl: dict) -> str:
    r = cl["resumo"]
    L = [f"# Replay sem modelo: head {str(cl['sha_novo'])[:7]} ({cl.get('alvo') or 'base'})", "",
         f"{len(cl['testes'])} testes compilados, até {cl['tentativas']} tentativas por teste que falhou. "
         f"Passou {r['passou']}, instável {r['instavel']}, quebrou pelo diff {r['quebrou-no-diff']}, "
         f"quebrou fora do diff {r['quebrou-fora-do-diff']}, ambiente {r['ambiente']}, não rodou {r['nao-rodou']}.", ""]
    if cl.get("diff"):
        d = cl["diff"]
        L += [f"Diff: {d['arquivos']} arquivos; telas tocadas: {', '.join(d['telas']) or 'nenhuma'}"
              + (f"; peça compartilhada: {', '.join(d['compartilhados'][:4])}" if d["compartilhados"] else ""), ""]
    for classe in ("quebrou-fora-do-diff", "quebrou-no-diff", "instavel", "ambiente", "nao-rodou"):
        xs = [x for x in cl["testes"] if x["classe"] == classe]
        if not xs:
            continue
        L.append(f"## {ROTULO[classe]}")
        L.append("")
        for x in xs:
            L.append(f"- {x['nome']} ({x.get('aparelho') or '?'}){' [quarentena]' if x.get('quarentena') else ''}: "
                     f"{x['motivo']}. Passo {x.get('passo') or '?'} \"{x.get('intent') or ''}\""
                     f"{', tela ' + ', '.join(x['telas_na_falha']) if x.get('telas_na_falha') else ''}"
                     f"{', confiança ' + x['confianca'] if x.get('confianca') not in (None, '-') else ''}.")
            if x.get("erro"):
                L.append(f"  - erro: {x['erro'].splitlines()[0][:200]}")
        L.append("")
    corr = [(x["nome"], x["known_bugs"]["corrigidos"]) for x in cl["testes"] if x["known_bugs"]["corrigidos"]]
    if corr:
        L += ["## Known bugs que sumiram (bug fixed)", ""]
        L += [f"- {n}: {', '.join(ids)}" for n, ids in corr]
        L += ["", "Pra o replay voltar a falhar se o bug voltar: tirar \"observed\": \"failed\" do check no trace e `wat compile`.", ""]
    L += ["Triagem: cada item de \"fora do diff\" tem print em triagem/<nome>/. Nada vira achado sem olhar o print.", ""]
    return "\n".join(L)


def montar_triagem(pasta: Path, cl: dict) -> int:
    n = 0
    for x in cl["testes"]:
        if not (x["classe"] == "quebrou-fora-do-diff" or x.get("triagem")):
            continue
        d = pasta / "triagem" / x["nome"]
        d.mkdir(parents=True, exist_ok=True)
        for i, p in enumerate(x.get("prints") or []):
            src = Path(p) if Path(p).is_absolute() else pasta / p
            if src.is_file():
                shutil.copyfile(src, d / f"falha-{i + 1}{src.suffix or '.png'}")
        (d / "erro.txt").write_text(f"{x['motivo']}\npasso {x.get('passo')}: {x.get('intent')}\n"
                                    f"url: {x.get('url_na_falha')}\n\n{x.get('erro') or ''}\n", encoding="utf-8")
        n += 1
    return n


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--pasta", required=True)
    p.add_argument("--sha-novo", required=True)
    p.add_argument("--alvo")
    p.add_argument("--diff", help="arquivo com a lista de arquivos do diff (sem ele = replay da base)")
    p.add_argument("--patch", help="diff unificado (opcional, melhora o 'texto saiu no diff')")
    p.add_argument("--rotas", required=True, help="rotas.json das personas")
    p.add_argument("--indice", help="indice.json dos compilados (estado/quarentena)")
    a = p.parse_args(argv)
    pasta = Path(a.pasta)
    diff = None
    if a.diff:
        diff = [ln.strip() for ln in Path(a.diff).read_text(encoding="utf-8").splitlines() if ln.strip()]
    patch = Path(a.patch).read_text(encoding="utf-8", errors="replace") if a.patch else ""
    rotas = ler_json(Path(a.rotas)) or {"telas": []}
    indice = ler_json(Path(a.indice)) if a.indice else None
    cl = classificar(pasta, diff, patch, rotas, indice, a.sha_novo, a.alvo)
    escrever_json(pasta / "classificacao.json", cl)
    (pasta / "RESUMO.md").write_text(resumo_md(cl), encoding="utf-8")
    n = montar_triagem(pasta, cl)
    print(json.dumps({"resumo": cl["resumo"], "triagem": n}, ensure_ascii=False))
    if cl["resumo"]["ambiente"] and cl["resumo"]["ambiente"] == len(cl["testes"]):
        return 4
    return 1 if (cl["resumo"]["quebrou-fora-do-diff"] or n) else 0


if __name__ == "__main__":
    sys.exit(main())
