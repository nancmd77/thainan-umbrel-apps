"""Uma rodada do robô: python -m precos_setup.rodar [--itens id1,id2] [--sem-enviar]."""

import argparse
import json
import os
import time
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from . import coleta, envio, estado, rede, validade

ITENS = Path(__file__).resolve().parents[1] / "itens.json"
SUCESSO, ERRO, BLOQUEIO, PAUSADO, SUSPEITO, FALHA_GRAVACAO, INDETERMINADO = range(7)
FALHAS = {ERRO, BLOQUEIO, SUSPEITO, FALHA_GRAVACAO, INDETERMINADO}
DIA = timedelta(hours=24)


def contagem(anterior, codigo):
    return 0 if codigo == SUCESSO else anterior + int(codigo in FALHAS)


def rodada(data, selecionados=None, *, simular=False, falha=None, inicio_anterior=None, salvar=True):
    partida, relogio = validade.agora(), time.monotonic()
    inicio = validade.ler_data(inicio_anterior) or partida
    tempo_anterior = max(0, (partida - inicio).total_seconds())
    codigo, bloqueios, total, enviados = SUCESSO, 0, 0, 0
    indeterminados = None
    precos, lidos = [], []
    cliente = None
    arquivo_confirmar = data / "confirmar.json"
    usadas = {}
    try:
        est = estado.carregar(data)
    except (OSError, ValueError):
        salvar = False
        est = {"falhas_seguidas": 0, "pausa_ate": None, "ultimo_aviso": None}
        falha = "não foi possível ler o estado local"

    try:
        if falha:
            codigo = ERRO
            print(falha, flush=True)
        else:
            cadastro = json.loads(ITENS.read_text(encoding="utf-8"))
            itens = [i for i in cadastro["itens"] if selecionados is None or i["id"] in selecionados]
            ids = {i["id"] for i in itens}
            total = len(itens)
            if selecionados is not None and selecionados != ids:
                raise ValueError("id não cadastrado")
            pausa = validade.ler_data(est["pausa_ate"])
            if pausa and inicio < pausa:
                codigo = PAUSADO
                print("coleta pausada", flush=True)
            else:
                est["pausa_ate"] = None
                cliente = rede.Cliente()
                leituras = coleta.coletar(data, itens, set(cadastro["afiliadas"]), est["referencias"],
                                           cliente=cliente, simular=simular)
                for item, obtidos in zip(itens, leituras, strict=True):
                    if obtidos:
                        lidos.append(item["id"])
                        precos.extend(obtidos)
                base = len(ids.intersection(est["itens_lidos"]))
                if not lidos and cliente.limitadas and cliente.limitadas == cliente.tentadas:
                    # Sem leituras, limite em todas as fontes é falha para o aviso, não pausa global.
                    codigo = ERRO
                    print("limite de chamadas em todas as fontes", flush=True)
                # Com leituras aproveitáveis, a fonte limitada explica a queda de cobertura.
                elif not (cliente.limitadas and lidos) and len(lidos) * 5 < base * 3:
                    codigo = SUSPEITO
                    print(f"cobertura abaixo de 60% da referência ({base} itens lidos)", flush=True)
                elif not lidos and cliente.limitadas:
                    codigo = ERRO
                    print("nenhuma leitura com fonte limitada", flush=True)
    except rede.Bloqueio as exc:
        codigo, bloqueios = BLOQUEIO, 1
        est["pausa_ate"] = validade.iso(validade.agora() + DIA)
        print(exc, flush=True)  # Mensagem fixa da fonte, sem URL ou corpo remoto.
    except rede.ErroFonte as exc:
        codigo = ERRO
        print(exc, flush=True)
    except Exception as exc:
        codigo = ERRO
        print(f"erro de script ({type(exc).__name__})", flush=True)

    limites = sorted(cliente.limitadas) if cliente is not None else []
    fontes_limitadas = f" ({', '.join(limites)})" if limites else ""

    def resumo(n):
        resultado = f"; resultado indeterminado em {indeterminados}" if indeterminados is not None else ""
        return (f"itens lidos {len(lidos)}/{total}; preços enviados {n}{resultado}; "
                f"bloqueios {bloqueios}; limites {len(limites)}{fontes_limitadas}; "
                f"tempo {int(tempo_anterior + time.monotonic() - relogio)} s")

    if simular:
        print(resumo(0), flush=True)
        return codigo

    confirmacoes = {}
    try:
        confirmacoes = estado.ler_confirmacoes(arquivo_confirmar)
    except (OSError, ValueError):
        if codigo == SUCESSO:
            codigo = ERRO
        print("não foi possível ler confirmar.json", flush=True)
    else:
        est["confirmacoes_pendentes"] = confirmacoes
        if any(isinstance(lojas, list) and lojas for lojas in confirmacoes.values()):
            print("confirmar.json: informe o preço aprovado em centavos no lugar da lista de lojas", flush=True)
        for preco in precos:
            loja = preco["loja"]
            lojas = confirmacoes.get(preco["item_id"], {})
            if loja in lojas:
                preco["em_revisao"] = not isinstance(lojas, dict) or lojas[loja] != preco["preco_centavos"]

    # Uma rodada lógica, com ids distintos se o catálogo crescer além de um lote.
    rid = uuid4().hex
    anteriores = est["falhas_seguidas"]
    aviso_url = estado.ler_segredo(data / "segredos/aviso-url")
    clube = envio.Clube(data, (*coleta.chaves_ali(data), aviso_url))

    def reportar(id_lote, cod, lote):
        return clube.enviar({
            "id": id_lote, "inicio": validade.iso(inicio), "fim": validade.iso(validade.agora()),
            "codigo": cod, "falhas_seguidas": min(1000, contagem(anteriores, cod)),
            "resumo": resumo(enviados + len(lote)),
        }, lote)

    def reportar_falha(sufixo):
        try:
            reportar(f"{rid}:{sufixo}", codigo, [])
        except (envio.ErroGravacao, envio.RespostaIndeterminada) as exc:
            print(f"reporte {sufixo}: {exc}", flush=True)

    ignorados = 0
    lotes = envio.lotes(precos if codigo == SUCESSO else [])
    for i, lote in enumerate(lotes, 1):
        try:
            aplicados = reportar(f"{rid}:{i}" if len(lotes) > 1 else rid, codigo, lote)
        except envio.RespostaIndeterminada as exc:
            codigo = INDETERMINADO
            indeterminados = len(lote)
            enviados += indeterminados
            print(exc, flush=True)
            reportar_falha("indeterminado")
            break
        except envio.ErroGravacao as exc:
            print(exc, flush=True)
            if codigo == SUCESSO:
                codigo = FALHA_GRAVACAO
                reportar_falha("falha")
            break
        for preco in lote:
            item, loja = preco["item_id"], preco["loja"]
            if (item, loja) not in aplicados:
                ignorados += 1
                continue
            if not preco["em_revisao"]:
                valor = preco["preco_centavos"]
                est["referencias"].setdefault(item, {})[loja] = valor
                if loja in confirmacoes.get(item, ()):
                    usadas.setdefault(item, {})[loja] = valor
        enviados += len(lote)

    if ignorados:
        print(f"{ignorados} cotações ignoradas pelo clube por serem mais antigas", flush=True)

    if usadas:
        try:
            est["confirmacoes_pendentes"] = estado.consumir_confirmacoes(arquivo_confirmar, usadas)
        except (OSError, ValueError):
            print("não foi possível atualizar confirmar.json", flush=True)
            if codigo != INDETERMINADO:
                codigo = ERRO
                reportar_falha("confirmar")

    fim = validade.agora()
    linha = resumo(enviados)
    est.update(ultima_rodada=validade.iso(fim), ultimo_codigo=codigo,
               falhas_seguidas=contagem(anteriores, codigo), resumo=linha, limites=limites)
    if codigo == SUCESSO and selecionados is None and not limites:
        est["itens_lidos"] = lidos
    ultimo_aviso = validade.ler_data(est["ultimo_aviso"])
    avisa = (aviso_url and codigo in FALHAS and est["falhas_seguidas"] == 2
             and (ultimo_aviso is None or fim - ultimo_aviso >= DIA))
    if salvar:
        if avisa:
            est["ultimo_aviso"] = validade.iso(fim)
        try:
            estado.gravar_json(data / "estado.json", est)
        except OSError:
            print("não foi possível gravar o estado local", flush=True)
            if codigo != INDETERMINADO:
                codigo = ERRO
                reportar_falha("estado")
        else:
            if avisa:
                if envio.avisar(aviso_url, f"robô do setup: falhou 2 vezes seguidas, código {codigo}, {linha}"):
                    est["ultimo_aviso_enviado"] = validade.iso(validade.agora())
                    try:
                        estado.gravar_json(data / "estado.json", est)
                    except OSError:
                        print("não foi possível registrar o envio do aviso", flush=True)
                else:
                    print("não foi possível entregar o aviso externo", flush=True)
    print(linha, flush=True)
    return codigo


class Argumentos(argparse.ArgumentParser):
    def error(self, message):
        self.exit(ERRO, "argumentos inválidos; use --help\n")


def main(argv=None):
    p = Argumentos(description=__doc__)
    p.add_argument("--itens", help="ids separados por vírgula")
    p.add_argument("--sem-enviar", action="store_true", help="consulta sem gravar nem avisar")
    p.add_argument("--falha-agendador", choices=("rodada excedeu 40 minutos", "falha ao iniciar a rodada"),
                   help=argparse.SUPPRESS)
    p.add_argument("--inicio-agendador", help=argparse.SUPPRESS)
    args = p.parse_args(argv)
    parametros = {"falha": args.falha_agendador, "inicio_anterior": args.inicio_agendador}
    selecionados = {i.strip() for i in args.itens.split(",")} if args.itens is not None else None
    data = Path(os.environ.get("DATA_DIR", "/data"))
    if args.sem_enviar:
        return rodada(data, selecionados, simular=True, **parametros)
    try:
        with estado.trava(data):
            return rodada(data, selecionados, **parametros)
    except OSError:
        # Não faça coleta nem altere o estado sem a trava; ainda tente reportar.
        return rodada(data, selecionados, falha="não foi possível acessar o estado local", salvar=False)


if __name__ == "__main__":
    raise SystemExit(main())
