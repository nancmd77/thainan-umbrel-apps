#!/usr/bin/env python3
"""Monta o texto "What the user wants checked" de uma persona do clube pro web-agent-testers.

Junta a missão da persona (missao-<id>.md), o esperado comum (esperado.md), a lista de não é bug
(nao-e-bug.md) e, no modo foco no diff, as telas que a PR tocou, na ordem de prioridade da persona
(rotas.json). Só lê arquivos desta pasta; não chama rede nem git.

Uso:
  python3 monta_foco.py --persona visitante                       # rodada cheia (sem diff)
  python3 monta_foco.py --persona membro --pr 248 --sha abc123 \\
      --arquivos clube-app/src/pages/Setup.tsx clube-app/src/index.css
  git diff --name-only BASE...HEAD > diff.txt
  python3 monta_foco.py --persona admin --arquivos-de diff.txt
  python3 monta_foco.py --persona visitante --rotas /setup /mercado/abc
  python3 monta_foco.py --persona visitante --arquivos-de diff.txt --json   # só as telas, pra esteira

Saída: o texto no stdout (ou JSON com --json). Código 0 sempre que montou; 3 SÓ quando todo arquivo do diff
é "sem_usuario" em rotas.json (docs, .github, testes, bio): a esteira pode pular. Servidor, banco, robôs,
config e src sem tela NÃO pulam: viram volta curta + telas que consomem (backend) ou "indeterminado"
(volta curta nas 3 personas). No --json, "compartilhado" é true também nesses casos (cobertura parcial).
2 em erro de uso.
"""
import argparse
import json
import re
import sys
from pathlib import Path

AQUI = Path(__file__).resolve().parent
PERSONAS = ("visitante", "membro", "admin")
APARELHO = {"visitante": "celular 390x844", "membro": "desktop 1440x900", "admin": "celular 390x844"}
# o que, na base, a persona não alcança por papel: vira um passo de "tentar entrar e ser barrado"
SO_ADMIN = re.compile(r"^admin-")


def carregar():
    rotas = json.loads((AQUI / "rotas.json").read_text(encoding="utf-8"))
    return rotas, {t["id"]: t for t in rotas["telas"]}


def rota_para_tela(rota, telas):
    """A tela de uma rota (/mercado/123 -> mercado). Rotas antigas que redirecionam caem no destino."""
    r = "/" + rota.strip().lstrip("/")
    r = r.split("?")[0].split("#")[0].rstrip("/") or "/"
    apelidos = {"/feed": "/comunidade", "/explore": "/comunidade", "/ofertas": "/radar-precos", "/assinar": "/upgrade",
                "/assinatura/retorno": "/upgrade", "/signup": "/login", "/forgot-password": "/login",
                "/reset-password": "/login", "/confirmar-idade": "/login", "/confirm-email": "/login",
                "/privacidade": "/termos", "/contato": "/termos", "/settings": "/profile", "/regras": "/termos",
                "/admin/categories": "/admin/content", "/admin/subscriptions": "/admin/users", "/admin/backups": "/admin/site-settings"}
    for de, para in apelidos.items():
        if r == de or r.startswith(de + "/"):
            r = para
            break
    if r.startswith("/post/"):
        r = "/comunidade"
    if r.startswith("/profile/"):
        r = "/profile"
    if r.startswith("/messages/"):
        r = "/messages"
    melhor = None
    for t in telas.values():
        base = t["rota"]
        if r == base or (base != "/" and r.startswith(base + "/")):
            if melhor is None or len(base) > len(melhor["rota"]):
                melhor = t
    return melhor["id"] if melhor else None


def _sem_usuario(a, ff):
    su = ff.get("sem_usuario", {})
    return (any(a.startswith(p) for p in su.get("prefixos", [])) or any(c in a for c in su.get("contem", []))
            or any(a.endswith(x) for x in su.get("sufixos", [])))


def classificar(arquivos, rotas, telas):
    """Classe de cada arquivo do diff (pedido do neo, loja #90, 29/12 04:06):
    sem_usuario (docs, CI, testes, bio) -> tela/compartilhado (mapa) -> backend com palavra mapeada (telas que
    consomem) -> backend_geral (casca do servidor) -> indeterminado (qualquer outra coisa, inclusive src sem tela).
    Devolve dict com tocadas, compart, backend {arquivo: [telas]}, geral, indeterminados, sem_usuario."""
    ff = rotas.get("fora_do_front", {})
    r = {"tocadas": [], "compart": False, "backend": {}, "geral": [], "indeterminados": [], "sem_usuario": []}
    for a in arquivos:
        a = a.strip()
        if not a:
            continue
        if _sem_usuario(a, ff):
            r["sem_usuario"].append(a)
            continue
        casou = False
        for t in rotas["telas"]:
            if any(a.startswith(p) for p in t["arquivos"]):
                casou = True
                if t["id"] not in r["tocadas"]:
                    r["tocadas"].append(t["id"])
        if any(a.startswith(p) for p in rotas["compartilhados"]["prefixos"]):
            casou = r["compart"] = True
        if casou:
            continue
        baixo = a.lower()
        alvo = []
        if any(a.startswith(p) for p in ff.get("backend_areas", [])):
            for regra in ff.get("backend", []):
                if any(w in baixo for w in regra["palavras"]):
                    alvo += [t for t in regra["telas"] if t in telas and t not in alvo]
        if alvo:
            r["backend"][a] = alvo
            for t in alvo:
                if t not in r["tocadas"]:
                    r["tocadas"].append(t)
        elif any(a.startswith(p) for p in ff.get("backend_geral", [])):
            r["geral"].append(a)
        else:
            r["indeterminados"].append(a)
    return r


def arquivos_para_telas(arquivos, rotas, telas):
    """Compatível com a versão antiga: (ids de tela tocados, se tocou compartilhado, arquivos sem tela)."""
    c = classificar(arquivos, rotas, telas)
    return c["tocadas"], c["compart"], c["indeterminados"]


def ordenar(persona, ids, rotas, telas):
    prio = rotas["prioridade_por_persona"][persona]
    fora = [i for i in ids if i not in prio]
    return [i for i in prio if i in ids] + fora


def bloco_foco(persona, tocadas, compart, rotas, telas, pr, sha, cls=None):
    cls = cls or {"backend": {}, "geral": [], "indeterminados": []}
    linhas = ["## FOCO DESTA RODADA (modo foco no diff)"]
    if pr or sha:
        linhas.append(f"PR #{pr or '?'}, head {sha or '?'}. Estas telas mudaram nesta PR; o resto do clube é contexto.")
    linhas.append("Regra de tempo: gaste pelo menos 2/3 dos seus passos nas telas abaixo, nesta ordem. Faça primeiro os "
                  "caminhos da sua missão que passam por elas; adapte o caminho se a tela tocada não estiver nele "
                  "(entre por ela pelo menu, como a persona faria). Só depois, se sobrar, o resto da missão.")
    n = 0
    barrar = []
    for tid in ordenar(persona, tocadas, rotas, telas):
        t = telas[tid]
        papel = t["papel"].get(persona, "")
        if not papel or papel.startswith("não testar"):
            continue
        if persona != "admin" and SO_ADMIN.match(tid):
            barrar.append(t)
            continue
        n += 1
        linhas.append(f"{n}. {t['nome']} ({t['rota']}): {papel}.")
    if barrar:
        n += 1
        rotas_b = ", ".join(t["rota"] for t in barrar)
        linhas.append(f"{n}. acesso indevido: a PR mexe em telas do admin ({rotas_b}). Abra cada uma direto pela "
                      "barra (`wat goto`). Esperado: o clube te devolve pro início ou pro login, sem mostrar nada do "
                      "painel. Se abrir o painel ou mostrar dado de membro, é P0. Um caminho curto só pra isso.")
    fundo = bool(cls["backend"] or cls["geral"] or cls["indeterminados"])
    if compart or fundo:
        n += 1
        alcance = [t for t in (telas[i] for i in rotas["prioridade_por_persona"][persona])
                   if not (persona != "admin" and SO_ADMIN.match(t["id"]))]
        nomes = ", ".join(f"{t['nome']} ({t['rota']})" for t in alcance)
        if compart:
            linhas.append(f"{n}. a PR mexe em peça compartilhada (menu, layout, estilos, componentes comuns ou a casca do app): "
                          f"antes do resto, faça a volta pelo menu e dê UMA olhada em cada tela que você alcança: {nomes}. "
                          "Em cada uma: rolagem lateral, título no eixo, menu, botão entrar/avatar, rodapé certo pra tela, "
                          "nada cortado. Um caminho `volta-pelo-menu` só pra isso.")
        else:
            linhas.append(f"{n}. a PR mexe no servidor ou no banco (fora das telas). Faça uma volta CURTA pelo menu, "
                          f"uma olhada rápida por tela: {nomes}. Em cada uma só confira se carregou: sem mensagem de erro, "
                          "sem 'carregando' sem fim (mais de 15 s), sem lista vazia onde devia ter dado do seed, sem tela em "
                          "branco. Um caminho `volta-curta` só pra isso.")
        if cls["backend"]:
            usam = sorted({t for v in cls["backend"].values() for t in v})
            linhas.append("   Servidor/banco mudou em: " + "; ".join(f"{a.split('/')[-1]} (usado por {', '.join(v)})"
                          for a, v in list(cls["backend"].items())[:6]) + ". Essas telas entram na lista acima com o papel de sempre"
                          + (", e é nelas que o erro aparece primeiro." if usam else "."))
        if cls["indeterminados"]:
            linhas.append("   IMPACTO INDETERMINADO: a PR muda " + ", ".join(a.split('/')[-1] for a in cls["indeterminados"][:6])
                          + (" e outros" if len(cls["indeterminados"]) > 6 else "") + ", que o mapa não liga a nenhuma tela. "
                          "Não dá pra saber onde aparece: a volta curta acima vale por todas as telas, não pule nenhuma.")
    if n == 0:
        linhas.append("Nenhuma tela tocada alcança esta persona: faça só o caminho principal da missão (o primeiro).")
    return "\n".join(linhas)


def montar(persona, foco, extra):
    missao = (AQUI / f"missao-{persona}.md").read_text(encoding="utf-8").strip()
    esperado = (AQUI / "esperado.md").read_text(encoding="utf-8").strip()
    naobug = (AQUI / "nao-e-bug.md").read_text(encoding="utf-8").strip()
    partes = [
        f"Você é a persona `{persona}` ({APARELHO[persona]}) testando o clube local. Relatório em português do Brasil.",
        "Ordem de leitura: (1) foco desta rodada, se houver; (2) sua missão; (3) o que é esperado; (4) o que NÃO é bug. "
        "Antes de pôr um problema no relatório, confira a lista de não é bug e o print. Para cada problema: tela, "
        "passos, print, gravidade P0-P3 e se você tem certeza ou é suspeita.",
    ]
    if extra:
        partes.append("## Pedido extra desta rodada\n" + extra.strip())
    if foco:
        partes.append(foco)
    partes += [missao, esperado, naobug]
    return "\n\n".join(partes) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--persona", required=True, choices=PERSONAS)
    ap.add_argument("--arquivos", nargs="*", default=[], help="arquivos mudados na PR (caminho a partir da raiz do repo)")
    ap.add_argument("--arquivos-de", help="arquivo com um caminho por linha (git diff --name-only)")
    ap.add_argument("--rotas", nargs="*", default=[], help="rotas tocadas, ex. /setup /mercado/123")
    ap.add_argument("--pr", default="")
    ap.add_argument("--sha", default="")
    ap.add_argument("--extra", default="", help="pedido extra em texto livre (ex. o que a central quer conferir)")
    ap.add_argument("--json", action="store_true", help="só as telas tocadas, em JSON, sem o texto")
    a = ap.parse_args(argv)
    rotas, telas = carregar()
    arquivos = list(a.arquivos)
    if a.arquivos_de:
        arquivos += Path(a.arquivos_de).read_text(encoding="utf-8").splitlines()
    cls = classificar(arquivos, rotas, telas)
    tocadas, compart, soltos = cls["tocadas"], cls["compart"], cls["indeterminados"]
    rotas_sem_tela = []
    for r in a.rotas:
        tid = rota_para_tela(r, telas)
        if tid and tid not in tocadas:
            tocadas.append(tid)
        elif not tid:
            rotas_sem_tela.append(r)
    tem_diff = bool(arquivos or a.rotas)
    if a.json:
        indet = bool(cls["indeterminados"])
        print(json.dumps({"persona": a.persona, "telas": ordenar(a.persona, tocadas, rotas, telas),
                          # backend/indeterminado = impacto compartilhado: a esteira marca cobertura parcial
                          "compartilhado": compart or bool(cls["backend"] or cls["geral"]) or indet,
                          "compartilhado_front": compart, "indeterminado": indet,
                          "backend": cls["backend"], "backend_geral": cls["geral"], "sem_usuario": cls["sem_usuario"],
                          "arquivos_sem_tela": soltos, "rotas_sem_tela": rotas_sem_tela}, ensure_ascii=False, indent=1))
    else:
        foco = bloco_foco(a.persona, tocadas, compart, rotas, telas, a.pr, a.sha, cls) if tem_diff else ""
        sys.stdout.write(montar(a.persona, foco, a.extra))
    if soltos or rotas_sem_tela:
        print(f"monta_foco: sem tela mapeada: {len(soltos)} arquivo(s), {len(rotas_sem_tela)} rota(s)"
              f"{': ' + ', '.join((soltos + rotas_sem_tela)[:8]) if soltos or rotas_sem_tela else ''}", file=sys.stderr)
    # 3 (pular) SÓ quando todo arquivo do diff é sem_usuario (docs, CI, testes, bio). Backend, casca do servidor,
    # src sem tela e qualquer caminho desconhecido rodam (volta curta), nunca pulam.
    nada = not (tocadas or compart or cls["backend"] or cls["geral"] or cls["indeterminados"])
    return 3 if tem_diff and nada else 0


if __name__ == "__main__":
    sys.exit(main())
