#!/usr/bin/env python3
"""Testes das regras do radar de notícias (thainan-radar-clube 0.4.2), sem rede e sem Nonve.

Regras aprovadas pelo nan em 31/12/2026 22:04 (cartão nancmd77/pagina-bio#403): só entra fato de até 72 h
(com data), manchete concreta, resumo com 2 ou 3 frases, fora dos temas sai. O filtro vale em dois lugares:
- radar.py: post novo fora das regras não entra no feed (aplicar_regras_novos) e o reenvio ao clube
  (_envia_clube) pula o que não cumpre;
- rota POST /api/publicar (acoes.py, embutido no docker-compose.yml): rejeita com motivo.

Sem o filtro (0.4.1) os testes de publicar, envio e feed falham: post de 100 h e resumo de 1 frase passam.

Uso: python3 scripts/test-thainan-radar-clube.py   (RADAR_APP_DIR troca a pasta do app, pra provar a falha na 0.4.1)
Precisa de: pyyaml rapidfuzz feedparser httpx (imports do radar.py).
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import types
import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import yaml

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.environ.get("RADAR_APP_DIR", os.path.join(RAIZ, "thainan-radar-clube"))
BRT = ZoneInfo("America/Sao_Paulo")
MARCA_INI = "# >>> regras-radar"
MARCA_FIM = "# <<< regras-radar"

TMP = tempfile.mkdtemp(prefix="radar-teste-")
os.environ["DATA_DIR"] = os.path.join(TMP, "acoes-data")
os.environ["RADAR_CLUBE_KEY_FILE"] = os.path.join(TMP, "sem-chave")  # publicar sem chave: gravado_sem_clube

sys.path.insert(0, APP)
import radar  # noqa: E402


def fonte_acoes():
    with open(os.path.join(APP, "docker-compose.yml"), encoding="utf-8") as f:
        comp = yaml.safe_load(f)
    cmd = comp["services"]["acoes"]["command"][0]
    ini = cmd.index("cat > /app/acoes.py <<'PY'\n") + len("cat > /app/acoes.py <<'PY'\n")
    fim = cmd.index("\nPY\n", ini)
    src = cmd[ini:fim]
    return src[:src.index('print(f"rotas em')]  # sem subir o servidor


ACOES_SRC = fonte_acoes()
acoes = types.ModuleType("acoes")
exec(compile(ACOES_SRC, "acoes.py", "exec"), acoes.__dict__)


def agora():
    return datetime.now(BRT)


def iso(d):
    return d.isoformat(timespec="minutes")


def post(**k):
    base = {
        "tema": "placas",
        "titulo": "nvidia libera driver 600.12 com correção de travamento no gta 6",
        "resumo": "a nvidia soltou o [driver 600.12](https://nvidia.com/drv?v=600.12). ele corrige o travamento "
                  "ao abrir o mapa. eu atualizaria hoje.",
        "data": iso(agora() - timedelta(hours=5)),
        "links": [{"url": "https://www.nvidia.com/en-us/geforce/news/driver-600-12/", "principal": True}],
    }
    base.update(k)
    return base


CASOS = [
    ("bom", {}, None),
    ("71 h", {"data": iso(agora() - timedelta(hours=71))}, None),
    ("100 h", {"data": iso(agora() - timedelta(hours=100))}, "72 h"),
    ("sem data", {"data": None}, "sem data"),
    ("data inválida", {"data": "ontem"}, "sem data"),
    ("futuro", {"data": iso(agora() + timedelta(hours=5))}, "futuro"),
    ("1 frase", {"resumo": "a nvidia soltou o driver 600.12 com correção."}, "1 frase"),
    ("4 frases", {"resumo": "um fato. dois fatos. três fatos. quatro fatos."}, "4 frase"),
    ("pergunta", {"titulo": "o driver 600.12 da nvidia resolve o gta 6?"}, "manchete vaga"),
    ("confira", {"titulo": "confira o que muda no driver 600.12 da nvidia"}, "manchete vaga"),
    ("reticências", {"titulo": "nvidia solta driver novo e o resultado..."}, "manchete vaga"),
    ("curta", {"titulo": "driver novo"}, "manchete vaga"),
    ("tema fora", {"tema": "outros"}, "tema fora"),
    ("link com pontos", {"resumo": "saiu o [patch 1.2.3](https://x.com/a?b=1.2.3&c=4). corrige o fps."}, None),
    ("abreviação", {"resumo": "o patch sai em 5 de jan. para PC."}, "1 frase"),
    ("aspas depois do ponto", {"resumo": "a nota diz “o patch saiu.” ele corrige o erro."}, None),
    ("versão não infla", {"titulo": "driver 600.12.34"}, "menos de 4 palavras"),
    ("tema não texto", {"tema": ["ia"]}, "tema fora"),
]


class Regras(unittest.TestCase):
    def test_bloco_igual_no_robo_e_na_rota(self):
        def bloco(txt):
            if MARCA_INI not in txt or MARCA_FIM not in txt:
                self.fail("bloco de regras ausente")
            return txt[txt.index(MARCA_INI):txt.index(MARCA_FIM)]
        with open(os.path.join(APP, "radar.py"), encoding="utf-8") as f:
            self.assertEqual(bloco(f.read()), bloco(ACOES_SRC))

    def test_casos_nos_dois(self):
        for mod in (radar, acoes):
            for nome, mudanca, esperado in CASOS:
                with self.subTest(mod=mod.__name__, caso=nome):
                    m = mod.regra_motivo(post(**mudanca), agora())
                    if esperado is None:
                        self.assertIsNone(m)
                    else:
                        self.assertIsNotNone(m)
                        self.assertIn(esperado, m)


class Publicar(unittest.TestCase):
    def test_rota_rejeita_fora_das_regras(self):
        ok = post()
        velho = post(titulo="amd solta adrenalin 26.1 com ganho de 8% no cyberpunk", tema="placas",
                     data=iso(agora() - timedelta(hours=100)),
                     links=[{"url": "https://www.amd.com/adrenalin-26-1"}])
        curto = post(titulo="steam ganha modo escuro novo no cliente beta de dezembro", tema="steam",
                     resumo="a valve lançou o modo escuro no beta.", links=[{"url": "https://store.steampowered.com/news/1"}])
        sem_data = post(titulo="discord muda limite de upload pra 50 mb em todas as contas", tema="discord",
                        data=None, links=[{"url": "https://discord.com/blog/upload"}])
        res = acoes.publicar([ok, velho, curto, sem_data])
        st = [r["status"] for r in res]
        self.assertEqual(st[0], "gravado_sem_clube")
        self.assertEqual(st[1:], ["rejeitado"] * 3, res)
        self.assertIn("72 h", res[1]["motivo"])
        self.assertIn("frase", res[2]["motivo"])
        self.assertIn("inválida", res[3]["motivo"])  # sem data já era rejeitado antes (data inválida)
        dia = agora().strftime("%Y-%m-%d")
        with open(os.path.join(os.environ["DATA_DIR"], "saida", f"radar-{dia}.json")) as f:
            feed = json.load(f)
        self.assertEqual([p["titulo"] for p in feed["posts"]], [ok["titulo"]])

    def test_atualizar_conta_a_data_ate_a_publicacao_original(self):
        # post publicado há 40 h de um fato de 100 h atrás (60 h antes da publicação): a correção passa
        pub = agora() - timedelta(hours=40)
        dia = pub.strftime("%Y-%m-%d")
        pid = f"{dia}-0a1b2c3d"
        antigo = dict(post(data=iso(agora() - timedelta(hours=100))), id=pid, posicao=1, publicado_em=pub.isoformat(),
                      oculto=False)
        saida = os.path.join(os.environ["DATA_DIR"], "saida")
        with open(os.path.join(saida, f"radar-{dia}.json"), "w") as f:
            json.dump({"dia": dia, "posts": [antigo]}, f)
        corr = dict(post(data=iso(agora() - timedelta(hours=100))), id=pid, atualizar=True)
        r = acoes.publicar([corr])[0]
        self.assertEqual(r["status"], "atualizado_sem_clube", r)
        ruim = dict(corr, resumo="só uma frase agora.")
        r = acoes.publicar([ruim])[0]
        self.assertEqual(r["status"], "rejeitado", r)
        self.assertIn("frase", r["motivo"])


class Robo(unittest.TestCase):
    def test_feed_descarta_post_novo_fora_das_regras(self):
        existente = post(titulo="post antigo do dia fica como está", resumo="um.")  # já publicado: não mexe
        saida = {"posts": [dict(existente, posicao=1),
                           post(data=iso(agora() - timedelta(hours=100))),
                           post(resumo="só uma frase."),
                           post()]}
        novos, fora = radar.aplicar_regras_novos(saida, 1, agora())
        self.assertEqual(fora, 2)
        self.assertEqual(len(novos), 1)
        self.assertEqual([p["posicao"] for p in saida["posts"]], [1, 2])
        self.assertEqual(saida["posts"][0]["titulo"], existente["titulo"])

    def test_envio_ao_clube_pula_fora_das_regras(self):
        pasta = tempfile.mkdtemp(dir=TMP)
        chave = os.path.join(pasta, "chave")
        with open(chave, "w") as f:
            f.write("chave-falsa-teste")
        os.environ["RADAR_CLUBE_KEY_FILE"] = chave
        os.environ["RADAR_CLUBE_URL"] = "http://clube.invalido/rest/v1"
        hoje = agora().date()
        dia = hoje.isoformat()
        pub_agora = agora().isoformat(timespec="seconds")
        posts = [
            dict(post(), id=f"{dia}-00000001", publicado_em=pub_agora),
            dict(post(data=iso(agora() - timedelta(hours=100))), id=f"{dia}-00000002", publicado_em=pub_agora),
            dict(post(resumo="uma frase só."), id=f"{dia}-00000003", publicado_em=pub_agora),
            # publicado há 50 h, fato 50 h antes disso: segue indo ao clube (ex.: esconder depois)
            dict(post(data=iso(agora() - timedelta(hours=100))), id=f"{dia}-00000004",
                 publicado_em=(agora() - timedelta(hours=50)).isoformat(timespec="seconds"), oculto=True),
            # fora das regras (1 frase) mas escondido: vai com oculto=true, pra sumir do clube se já estava lá
            dict(post(resumo="uma frase só."), id=f"{dia}-00000005", publicado_em=pub_agora, oculto=True),
        ]
        with open(os.path.join(pasta, f"radar-{dia}.json"), "w") as f:
            json.dump({"dia": dia, "posts": posts}, f)
        enviados = []

        class Resp:
            status = 201

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        class Opener:
            def open(self, req, timeout=None):
                enviados.extend(x["id"] for x in json.loads(req.data))
                return Resp()

        velho = radar.build_opener
        radar.build_opener = lambda *a, **k: Opener()
        try:
            import time as _t
            ok = radar._envia_clube(pasta, hoje, _t.monotonic() + 30)
        finally:
            radar.build_opener = velho
            os.environ["RADAR_CLUBE_KEY_FILE"] = os.path.join(TMP, "sem-chave")
        self.assertTrue(ok, "descarte pelas regras não é falha do envio")
        self.assertEqual(sorted(enviados), [f"{dia}-00000001", f"{dia}-00000004", f"{dia}-00000005"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
