#!/usr/bin/env python3
"""Fala WebDriver BiDi com o Camoufox (como o plugin Gemini-Web2API Plus faz): abre sessão, navega para uma
página local com acentos e tira print pelo próprio navegador. Uso: test_cliproxyapi_desk_bidi.py <ws://...> <pasta>"""
import asyncio, base64, json, sys, urllib.parse

import websockets

PAGINA = ("<!doctype html><meta charset=utf-8><title>teste desk</title>"
          "<body style='font:32px sans-serif;background:#fff;color:#111'>"
          "<h1 id=t>Login isolado: ação, coração, pão</h1><p>Camoufox no CLIProxyAPI</p>")


async def main(ws_url: str, pasta: str) -> None:
    u = urllib.parse.urlparse(ws_url)
    if u.path in ("", "/"):
        ws_url = ws_url.rstrip("/") + "/session"
    async with websockets.connect(ws_url, max_size=64 * 1024 * 1024) as ws:
        n = 0

        async def cmd(method, params):
            nonlocal n
            n += 1
            await ws.send(json.dumps({"id": n, "method": method, "params": params}))
            while True:
                msg = json.loads(await asyncio.wait_for(ws.recv(), 60))
                if msg.get("id") == n:
                    if msg.get("type") == "error":
                        raise RuntimeError(f"{method}: {msg}")
                    return msg["result"]

        s = await cmd("session.new", {"capabilities": {}})
        print("sessão:", s.get("capabilities", {}).get("browserName"), s.get("capabilities", {}).get("browserVersion"))
        tree = await cmd("browsingContext.getTree", {})
        ctx = tree["contexts"][0]["context"]
        url = "data:text/html;charset=utf-8," + urllib.parse.quote(PAGINA)
        await cmd("browsingContext.navigate", {"context": ctx, "url": url, "wait": "complete"})
        r = await cmd("script.evaluate", {"expression": "document.getElementById('t').textContent + '|' + "
                                          "document.fonts.check('32px sans-serif') + '|' + navigator.userAgent",
                                          "target": {"context": ctx}, "awaitPromise": False})
        val = r["result"]["value"]
        print("página:", val)
        assert val.startswith("Login isolado: ação, coração, pão|"), val
        shot = await cmd("browsingContext.captureScreenshot", {"context": ctx})
        with open(f"{pasta}/bidi-print.png", "wb") as f:
            f.write(base64.b64decode(shot["data"]))
        print("print BiDi salvo")
        try:
            await cmd("session.end", {})
        except Exception:
            pass


asyncio.run(main(sys.argv[1], sys.argv[2]))
