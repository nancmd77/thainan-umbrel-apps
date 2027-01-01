"""Executa uma rodada; o agendador do Umbrel impõe o prazo global."""

import argparse
import os
import re
import sqlite3
import time
from contextlib import closing, nullcontext
from pathlib import Path
from uuid import uuid4

from . import busca, datas, dedupe, envio, estado, filtro, ia, limpeza

OK, ERRO, SEM_POSTS, FALHA_BUSCA, FALHA_IA, FALHA_ENVIO, INDETERMINADO = range(7)
LOTE_SEM_INDICE = 7


class Falha(Exception):
    def __init__(self, codigo, motivo):
        super().__init__(motivo)
        self.codigo = codigo


def candidatos(resultados, banco, instante, contas):
    posts = {}
    for resultado in resultados:
        if not isinstance(resultado, dict) or not (post := limpeza.canonicalizar(resultado.get("url"))):
            continue
        publicado = (datas.do_x(post.post_id) if post.rede == "x"
                     else datas.do_threads(post.post_id, resultado, instante))
        # Um resultado sem data não pode esconder uma data real fora da janela.
        visto = banco.observar(post, publicado, instante)
        if not datas.recente(visto.postado_em, instante):
            posts.pop(post.chave, None)
            continue
        if publicado and not datas.recente(publicado, instante):
            continue
        titulo, trecho, links = limpeza.trechos(resultado, post.rede, com_links=True)
        sinais = filtro.avaliar(titulo, trecho)
        anterior = posts.get(post.chave)
        if anterior is None:
            posts[post.chave] = (post, visto, titulo, trecho, sinais, links)
        else:
            # As fontes variam no trecho. Preserva a melhor evidência e o alerta de qualquer fonte.
            p, _, t, tr, s, urls = anterior
            if (sinais is not None, len(trecho), len(titulo)) > (s is not None, len(tr), len(t)):
                p, t, tr, urls = post, titulo, trecho, links
                sinais, s = s, sinais
            if s and sinais and sinais.alerta_golpe and not s.alerta_golpe:
                s = filtro.Sinais(True, s.trecho_minimo)
            posts[post.chave] = (p, visto, t, tr, s, urls)
    contas["posts"] = len(posts)
    for post, visto, titulo, trecho, sinais, links in posts.values():
        if sinais and banco.preparar(post, visto, titulo, trecho, sinais):
            yield post, visto, titulo, trecho, sinais, links


def _opcoes_ia():
    formato = os.environ.get("IA_RESPONSE_FORMAT", "json_object")
    if formato not in ("json_object", "omitido"):
        raise Falha(ERRO, "IA_RESPONSE_FORMAT inválido")
    modelo = os.environ.get("MODELO", ia.MODELO)
    if not ia.MODELO_PERMITIDO.fullmatch(modelo):
        raise Falha(ERRO, "MODELO inválido; use coletor-team ou coletor-team(<esforço>)")
    return dict(base=os.environ.get("CLIPROXY_URL", ia.BASE), modelo=modelo, formato_json=formato == "json_object")


def _classificar(candidatas, banco, segredos, opcoes_ia, contas):
    vagas = []
    config = None
    tentadas = falhas_seguidas = indisponiveis_na_sequencia = 0
    for post, visto, titulo, trecho, sinais, links in candidatas:
        if config is None:
            chave = segredos["cliproxy-key"]
            if not chave:
                raise Falha(FALHA_IA, "falta configurar cliproxy-key")
            config = dict(opcoes_ia, chave=chave)
        tentadas += 1
        try:
            classificada = ia.classificar(titulo, trecho, post.rede, links_permitidos=links, **config)
        except (ia.TextoInseguro, ia.ForaDoEsquema) as exc:
            falhas_seguidas = indisponiveis_na_sequencia = 0
            contas["fora_do_esquema"] += isinstance(exc, ia.ForaDoEsquema)
            print(str(exc), flush=True)  # Só o motivo fixo, nunca a saída da IA.
            continue
        except ia.FalhaIA as exc:
            contas["falhas_ia"] += 1
            falhas_seguidas += 1
            indisponiveis_na_sequencia += isinstance(exc, ia.IAIndisponivel)
            print(str(exc), flush=True)
            if falhas_seguidas == 3:
                motivo = "ia indisponível" if indisponiveis_na_sequencia == falhas_seguidas else "ia sem resposta"
                raise Falha(FALHA_IA, f"{motivo} em 3 candidatos seguidos") from None
            continue
        falhas_seguidas = indisponiveis_na_sequencia = 0
        contas["classificadas"] += 1
        if classificada.pop("e_vaga") == "nao":
            banco.marcar([post.chave], dedupe.NAO_VAGA)
            continue
        classificada["alerta_golpe"] |= sinais.alerta_golpe
        vagas.append(dict(classificada, rede=post.rede, post_id=post.post_id, post_url=post.post_url,
                          postado_em=datas.iso(visto.postado_em), data_aproximada=visto.data_aproximada))
    contas["vagas"] = len(vagas)
    fora = contas["fora_do_esquema"]
    if fora >= 2 and fora * 2 > tentadas:
        raise Falha(FALHA_IA, "ia fora do esquema na maioria dos itens")
    falhas = fora + contas["falhas_ia"]
    if falhas >= 2 and falhas * 2 > tentadas:
        raise Falha(FALHA_IA, "ia falhou na maioria dos itens")
    return vagas


def _entregar(vagas, banco, token, rid, contas):
    base = os.environ.get("CLUBE_URL", envio.BASE)
    for lote, grupo in envio.lotes(rid, vagas):
        chaves = [(v["rede"], v["post_id"]) for v in grupo]
        try:
            novas, duplicadas = envio.enviar(base, token, lote, grupo)
        except envio.LoteRejeitado as exc:
            rejeitadas = [chaves[i] for i in exc.indices]
            banco.marcar(rejeitadas, dedupe.REJEITADO)
            contas["rejeitadas"] += len(rejeitadas)
            raise
        except envio.Indeterminado:
            contas["indeterminadas"] = len(grupo)
            raise
        banco.marcar(chaves, dedupe.CONFIRMADO)
        contas["novas"] += novas
        contas["duplicadas"] += duplicadas


def _pipeline(data, banco, cotas, segredos, simular, rid, contas):
    override = data / "consultas.json"
    consultas = busca.ler_consultas(override if override.exists() else busca.CONSULTAS)
    teto_firecrawl = busca.ler_firecrawl_por_rodada(os.environ.get("FIRECRAWL_POR_RODADA"))
    opcoes_ia = _opcoes_ia() if simular or segredos["vagas-token"] else None
    if not segredos["freellm-key"]:
        raise Falha(FALHA_BUSCA, "falta configurar freellm-key")
    coleta = busca.coletar(consultas, cotas, os.environ.get("FREELLM_URL", busca.BASE), segredos["freellm-key"],
                          firecrawl_por_rodada=teto_firecrawl)
    contas.update(respostas=coleta.respostas, erros_busca=coleta.erros)
    if not coleta.respostas:
        motivo = "buscas sem resposta válida dos motores" if coleta.erros else "sem saldo nas cotas de busca"
        raise Falha(FALHA_BUSCA, motivo)
    candidatas = list(candidatos(coleta.resultados, banco, datas.agora(), contas))
    if not contas["posts"]:
        raise Falha(SEM_POSTS, "nenhum post recente encontrado")
    if opcoes_ia is None:
        return "sem envio: falta configurar vagas-token"
    vagas = _classificar(candidatas, banco, segredos, opcoes_ia, contas)
    if simular:
        return "sem envio: simulação"
    _entregar(vagas, banco, segredos["vagas-token"], rid, contas)
    return ""


def rodada(data, *, simular=False, rid=None):
    inicio = time.monotonic()
    codigo, motivo = OK, ""
    rid = rid or uuid4().hex
    contas = dict(posts=0, respostas=0, erros_busca=0, classificadas=0, fora_do_esquema=0, falhas_ia=0, vagas=0, novas=0,
                  duplicadas=0, rejeitadas=0, indeterminadas=0)
    segredos = estado.ler_segredos(data)
    try:
        with closing(sqlite3.connect(data / "vagas.sqlite3", timeout=1)) as conexao, (
            closing(sqlite3.connect(":memory:")) if simular else nullcontext(conexao)
        ) as memoria:
            if simular and conexao.execute("SELECT 1 FROM sqlite_master WHERE name = 'posts'").fetchone():
                conexao.backup(memoria)
            banco = dedupe.Banco(memoria)
            banco.limpar(datas.agora())
            cotas = busca.Cotas(conexao, busca.ler_cotas(os.environ.get("COTAS")))
            motivo = _pipeline(data, banco, cotas, segredos, simular, rid, contas)
    except Falha as exc:
        codigo, motivo = exc.codigo, str(exc)
    except ia.FalhaIA as exc:
        codigo, motivo = FALHA_IA, str(exc)
    except envio.LoteSemIndice as exc:
        codigo, motivo = LOTE_SEM_INDICE, str(exc)
    except envio.FalhaEnvio as exc:
        codigo, motivo = FALHA_ENVIO, str(exc)
    except envio.Indeterminado as exc:
        codigo, motivo = INDETERMINADO, str(exc)
    except (OSError, ValueError, sqlite3.Error):
        codigo, motivo = ERRO, "falha de configuração ou de armazenamento local"
    resumo = (f"posts recentes {contas['posts']}; buscas válidas {contas['respostas']}; erros de busca {contas['erros_busca']}; "
              f"classificadas {contas['classificadas']}; fora do esquema {contas['fora_do_esquema']}; "
              f"falhas da ia {contas['falhas_ia']}; vagas {contas['vagas']}; novas {contas['novas']}; "
              f"duplicadas {contas['duplicadas']}; rejeitadas {contas['rejeitadas']}; indeterminadas {contas['indeterminadas']}; "
              f"tempo {int(time.monotonic() - inicio)} s" + (f"; {motivo}" if motivo else ""))
    resumo = estado.redigir(resumo, segredos.values())
    if not simular:
        estado.registrar(data, rid, codigo, resumo, segredos["aviso-url"])
    print(resumo, flush=True)
    return codigo


class Argumentos(argparse.ArgumentParser):
    def error(self, message):
        self.exit(ERRO, "argumentos inválidos; use --help\n")


def main(argv=None):
    parser = Argumentos(description=__doc__)
    parser.add_argument("--agora", action="store_true", help="executa uma rodada")
    parser.add_argument("--sem-enviar", action="store_true",
                        help="busca e classifica sem enviar, avisar ou gravar estado.json; "
                             "as buscas são reais e gastam a cota do dia")
    parser.add_argument("--rodada-id", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if not args.agora or (args.rodada_id is not None and not re.fullmatch(r"[a-f0-9]{32}", args.rodada_id)):
        parser.error("use --agora")
    data = Path(os.environ.get("DATA_DIR", "/data")).resolve()
    os.umask(0o077)
    try:
        data.mkdir(parents=True, exist_ok=True)
        with estado.trava(data):
            return rodada(data, simular=args.sem_enviar, rid=args.rodada_id)
    except (OSError, sqlite3.Error):
        print("rodada em andamento ou falha ao acessar o diretório de dados", flush=True)
    except Exception:
        print("erro interno na rodada", flush=True)
    return ERRO


if __name__ == "__main__":
    raise SystemExit(main())
