"""Página estática para o proxy do Umbrel. Nunca mostra posts nem segredos."""

import re
from html import escape

from . import datas

PENDENCIAS = {
    "freellm-key": "necessária para buscar",
    "cliproxy-key": "necessária para classificar",
    "vagas-token": "necessário para enviar ao clube",
    "aviso-url": "opcional",
}


def horario(instante):
    return instante.astimezone(datas.SAO_PAULO).strftime("%d/%m/%Y às %H:%M") if instante else "ainda não registrada"


def renderizar(estado, faltam, *, proxima=None, rodando=False, sha=""):
    codigo = estado.get("ultimo_codigo")
    falhas = estado.get("falhas_seguidas")
    pendencias = ", ".join(f"{n} ({PENDENCIAS[n]})" for n in PENDENCIAS if n in faltam)
    campos = {
        "última rodada": horario(datas.ler_data(estado.get("ultima_rodada"))),
        "código da rodada": codigo if type(codigo) is int and 0 <= codigo <= 7 else "ainda não registrado",
        "falhas seguidas": falhas if type(falhas) is int and falhas >= 0 else 0,
        "próxima rodada": "rodada em andamento" if rodando else horario(proxima),
        "configuração": f"falta configurar: {pendencias}" if pendencias else "arquivos presentes",
    }
    if "vagas-token" in faltam:
        campos["envio ao clube"] = "desligado, só coleta"
    tentativa = datas.ler_data(estado.get("ultimo_aviso"))
    enviado = datas.ler_data(estado.get("ultimo_aviso_enviado"))
    if enviado and (tentativa is None or enviado >= tentativa):
        campos["aviso externo"] = f"aviso enviado em {horario(enviado)}"
    elif tentativa:
        campos["aviso externo"] = f"envio não confirmado em {horario(tentativa)}"
    itens = "\n".join(f"<dt>{rotulo}</dt><dd>{escape(str(valor))}</dd>" for rotulo, valor in campos.items())
    resumo = estado.get("resumo")
    resumo = escape(resumo[:500] if isinstance(resumo, str) and resumo else "nenhuma rodada registrada")
    versao = sha[:7] if re.fullmatch(r"[0-9a-f]{40}", sha) else "ainda não disponível"
    return f'''<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<meta http-equiv="refresh" content="30">
<title>coletor de vagas</title>
<style>
:root {{ color-scheme: dark; }}
body {{ margin: 0; background: #111; color: #f5f5f5; font: 1rem/1.5 "Alte Haas Grotesk", "TikTok Sans", system-ui, sans-serif;
        overflow-wrap: anywhere; font-variant-numeric: tabular-nums; }}
main {{ max-width: 40rem; margin: 0 auto; padding: 24px 16px 32px; }}
h1 {{ margin: 0; font-size: 1.75rem; }}
p {{ margin: 4px 0 0; color: #ccc; }}
dl {{ margin: 24px 0; }}
dt {{ margin-top: 12px; color: #E8FC72; font-weight: 600; }}
dd {{ margin: 0; }}
h2 {{ font-size: 1rem; margin: 0 0 8px; }}
section p {{ margin: 0; padding: 12px; border: 1px solid #353535; background: #1b1b1b; text-transform: lowercase; }}
</style>
</head>
<body>
<main>
<header>
<h1>coletor de vagas</h1>
<p>horário de são paulo</p>
<p>último código preparado: {versao}</p>
</header>
<dl>
{itens}
</dl>
<section>
<h2>resumo da rodada</h2>
<p>{resumo}</p>
</section>
</main>
</body>
</html>
'''
