"""Página de status do Umbrel, sem acesso a arquivos nem à rede."""

from datetime import datetime
from html import escape
from zoneinfo import ZoneInfo

BRT = ZoneInfo("America/Sao_Paulo")
CONFIGURACAO = {
    "setup-precos-token": "necessário para começar",
    "ali-appkey": "para consultar o aliexpress",
    "ali-secret": "para consultar o aliexpress",
    "aviso-url": "opcional",
}


def data_iso(valor):
    try:
        data = datetime.fromisoformat(valor)
        return data.astimezone(BRT) if data.utcoffset() is not None else None
    except (TypeError, ValueError, OverflowError):
        return None


def horario(data):
    return data.strftime("%d/%m/%Y às %H:%M") if data else "ainda não registrada"


def renderizar(estado, faltam, *, proxima=None, instante=None, rodando=False, sha="", confirmacoes=""):
    instante = instante or datetime.now(BRT)
    prox = horario(proxima) if proxima else "ainda não agendada"
    if rodando:
        prox = "rodada em andamento"
    elif "setup-precos-token" in faltam and (proxima is None or proxima <= instante):
        prox = "assim que você configurar o token"

    pendencias = [f"{nome} ({CONFIGURACAO[nome]})" for nome in faltam if nome in CONFIGURACAO]
    codigo_rodada = estado.get("ultimo_codigo")
    falhas = estado.get("falhas_seguidas", 0)
    campos = {
        "última rodada": horario(data_iso(estado.get("ultima_rodada"))),
        "código da rodada": codigo_rodada if type(codigo_rodada) is int and codigo_rodada in range(7) else None,
        "falhas seguidas": falhas if type(falhas) is int and falhas >= 0 else 0,
        "próxima rodada": prox,
        "configuração": "falta configurar: " + ", ".join(pendencias) if pendencias else "arquivos presentes",
        "confirmações pendentes": confirmacoes or "nenhuma",
    }
    if (pausa := data_iso(estado.get("pausa_ate"))) and pausa > instante:
        campos["coleta pausada até"] = horario(pausa)
    tentativa = data_iso(estado.get("ultimo_aviso"))
    enviado = data_iso(estado.get("ultimo_aviso_enviado"))
    if enviado and (tentativa is None or enviado >= tentativa):
        campos["aviso externo"] = f"aviso enviado em {horario(enviado)}"
    elif tentativa:
        campos["aviso externo"] = f"envio não confirmado em {horario(tentativa)}"

    itens = "\n".join(f"<dt>{rotulo}</dt><dd>{escape(str(valor) if valor is not None else 'ainda não registrado')}</dd>"
                      for rotulo, valor in campos.items())
    codigo = escape(sha[:7] or "ainda não disponível")
    resumo = escape(str(estado.get("resumo") or "nenhuma rodada registrada"))
    return f'''<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="refresh" content="30">
<title>preços do setup</title>
<style>
:root {{ color-scheme: dark; }}
body {{ margin: 0; background: #111; color: #f5f5f5; font: 16px/1.5 system-ui, sans-serif;
        overflow-wrap: anywhere; font-variant-numeric: tabular-nums; }}
main {{ max-width: 40rem; margin: 0 auto; padding: 24px 16px 32px; }}
h1 {{ margin: 0; font-size: 28px; text-wrap: balance; }}
header p {{ margin: 4px 0 0; color: #ccc; }}
dl {{ margin: 24px 0; }}
dt {{ color: #E8FC72; margin-top: 12px; font-weight: 600; }}
dd {{ margin: 0; }}
h2 {{ font-size: 16px; margin: 0 0 8px; }}
pre {{ margin: 0; padding: 12px; border: 1px solid #353535; background: #1b1b1b;
       font: inherit; white-space: pre-wrap; overflow-wrap: anywhere; }}
</style>
</head>
<body>
<main>
<header>
<h1>preços do setup</h1>
<p>horário de são paulo</p>
<p>código: {codigo}</p>
</header>
<dl>
{itens}
</dl>
<h2>resumo da rodada</h2>
<pre>{resumo}</pre>
</main>
</body>
</html>
'''
