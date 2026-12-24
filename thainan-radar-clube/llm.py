"""Chamada ao CLIProxyAPI do nan (OpenAI-compatível). A chave é lida do arquivo e nunca impressa."""
import json
import os
import re
import time

import httpx

BASE = os.environ.get("RADAR_LLM_BASE", "https://cliproxy.thainancaldeira.com.br/v1")
KEY_FILE = os.environ.get("RADAR_LLM_KEY_FILE", "/workspace/tools/cliproxy/.cliproxy-key")
MODELO_TRIAGEM = os.environ.get("RADAR_MODELO_TRIAGEM", "gpt-6.2-sol(low)")
MODELO_TEXTO = os.environ.get("RADAR_MODELO_TEXTO", "gpt-6.2-sol(low)")  # escolha do nan, 24/12/2026 (era claude-haiku-5-5)
# se o haiku não responder (no CLIProxy o Claude vem pelo Antigravity, com limite baixo), cai pro reserva e registra
MODELO_TEXTO_RESERVA = os.environ.get("RADAR_MODELO_TEXTO_RESERVA", "gpt-6.2-sol(medium)")
PROXY = os.environ.get("RADAR_PROXY", "socks5://localhost:1055")

_c = None
USO = {"chamadas": 0, "tokens_in": 0, "tokens_out": 0}


def _cli():
    global _c
    if _c is None:
        key = (os.environ.get("RADAR_LLM_KEY") or open(KEY_FILE).read()).strip()
        _c = httpx.Client(base_url=BASE, proxy=PROXY or None, timeout=180,
                          headers={"Authorization": f"Bearer {key}"})
    return _c


def _json_de(txt: str):
    txt = txt.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", txt, re.S)
    if m:
        txt = m.group(1)
    i = min([p for p in (txt.find("{"), txt.find("[")) if p >= 0], default=0)
    return json.loads(txt[i:])


# estado do modelo de texto nesta rodada: o teste de saúde roda 1x por rodada (de hora em hora), então o radar
# volta pro haiku sozinho na primeira rodada em que ele responder.
SAUDE = {"modelo": MODELO_TEXTO, "ok": None, "erro": None, "checado_em": None, "ativo": MODELO_TEXTO}


def checar_saude_texto() -> dict:
    """Chamada mínima ao modelo do nan (haiku). Se falhar, a rodada inteira escreve com o reserva."""
    from datetime import datetime, timezone
    SAUDE["checado_em"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    try:
        r = _cli().post("/chat/completions", json={
            "model": MODELO_TEXTO, "max_tokens": 20,
            "messages": [{"role": "user", "content": 'responda só {"ok": true}'}]}, timeout=60)
        if r.status_code != 200:
            raise RuntimeError(f"HTTP {r.status_code}: {r.text[:160]}")
        r.json()["choices"][0]["message"]["content"]
        SAUDE.update(ok=True, erro=None, ativo=MODELO_TEXTO)
    except Exception as e:  # noqa
        SAUDE.update(ok=False, erro=str(e)[:200], ativo=MODELO_TEXTO_RESERVA)
    return dict(SAUDE)


def texto_json(sistema: str, usuario: str):
    """Escrita dos posts: usa o modelo ativo (haiku se o teste de saúde passou); se falhar, cai pro reserva.
    Devolve (json, modelo_usado)."""
    if SAUDE["ativo"] == MODELO_TEXTO:
        try:
            return chat_json(sistema, usuario, modelo=MODELO_TEXTO, tentativas=2), MODELO_TEXTO
        except Exception as e:  # noqa
            SAUDE.update(ok=False, erro=str(e)[:200], ativo=MODELO_TEXTO_RESERVA)
    return chat_json(sistema, usuario, modelo=MODELO_TEXTO_RESERVA), MODELO_TEXTO_RESERVA


def chat_json(sistema: str, usuario: str, modelo: str | None = None, tentativas: int = 3):
    modelo = modelo or MODELO_TRIAGEM
    ultimo = None
    for t in range(tentativas):
        try:
            if t and ultimo is not None and "model_not_found" in str(getattr(ultimo, "corpo", "")):
                # alias "<modelo>-low" sumiu do CLIProxy (aconteceu em 23/12/2026): o sufixo entre parênteses sempre vale
                m = re.match(r"^(.*)-(minimal|low|medium|high|xhigh|max)$", modelo)
                if m:
                    modelo = f"{m.group(1)}({m.group(2)})"
            r = _cli().post("/chat/completions", json={
                "model": modelo,
                "messages": [{"role": "system", "content": sistema}, {"role": "user", "content": usuario}],
                "response_format": {"type": "json_object"},
            })
            if r.status_code >= 400:
                e = RuntimeError(f"HTTP {r.status_code} ({modelo}): {r.text[:160]}")
                e.corpo = r.text[:400]
                raise e
            js = r.json()
            u = js.get("usage") or {}
            USO["chamadas"] += 1
            USO["tokens_in"] += u.get("prompt_tokens", 0)
            USO["tokens_out"] += u.get("completion_tokens", 0)
            return _json_de(js["choices"][0]["message"]["content"])
        except Exception as e:  # noqa
            ultimo = e
            time.sleep(3 * (t + 1))
    raise RuntimeError(f"LLM falhou ({modelo}): {str(ultimo)[:200]}")
