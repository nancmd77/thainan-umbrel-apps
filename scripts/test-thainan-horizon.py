#!/usr/bin/env python3
"""Testes sem rede do thainan-horizon: publicar.py (hoje.json, página, histórico) e arquivos do app.

Uso: python3 scripts/test-thainan-horizon.py
"""
import json
import os
import re
import sys
import tempfile
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

import yaml

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(RAIZ, "thainan-horizon")
FIX = os.path.join(RAIZ, "scripts", "fixtures-horizon")
sys.path.insert(0, os.path.join(APP, "app"))
import publicar  # noqa: E402

BRT = ZoneInfo("America/Sao_Paulo")


class Publicar(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="horizon-teste-")
        self.doc = publicar.publicar(os.path.join(FIX, "resultado.json"), os.path.join(FIX, "summary.md"), self.tmp, 7.0,
                                     agora=datetime(2027, 1, 2, 8, 35, tzinfo=BRT))
        self.por_repo = {i["titulo"]: i for i in self.doc["itens"]}

    def test_limiar_e_campos(self):
        sp = self.por_repo["obra/superpowers"]
        self.assertTrue(sp["util"])
        self.assertEqual(sp["nota"], 9.0)
        self.assertEqual(sp["onde"], "skill_hark")
        self.assertEqual(sp["tipo_instalacao"], "skill")
        self.assertTrue(sp["ja_tem"])
        self.assertEqual(sp["repo"], "obra/superpowers")
        gpu = self.por_repo["physicsdolphin/nv-uefi-unlocker"]
        self.assertFalse(gpu["util"])  # erro a evitar: desbloqueador de GPU não é útil
        self.assertEqual(gpu["onde"], "nenhum")
        self.assertEqual(self.doc["resumo"]["uteis"], sum(1 for i in self.doc["itens"] if i["util"]))

    def test_fontes(self):
        fontes = {i["fonte"] for i in self.doc["itens"]}
        self.assertTrue({"github-trending", "hackernews", "skill-leaderboard"} <= fontes)
        hn = next(i for i in self.doc["itens"] if i["fonte"] == "hackernews")
        self.assertIsNone(hn["repo"])
        self.assertIn("news.ycombinator.com", hn["hn_link"] or "")
        sk = next(i for i in self.doc["itens"] if i["fonte"] == "skill-leaderboard")
        self.assertIsInstance(sk["skill_rank"], int)

    def test_ordem_por_nota(self):
        notas = [i["nota"] for i in self.doc["itens"]]
        self.assertEqual(notas, sorted(notas, reverse=True))

    def test_arquivos_e_tokens(self):
        for f in ("hoje.json", "hoje.md", "index.html", "dias/horizon-2027-01-02.json", "dias/horizon-2027-01-02.md"):
            self.assertTrue(os.path.exists(os.path.join(self.tmp, f)), f)
        self.assertEqual(json.load(open(os.path.join(self.tmp, "hoje.json")))["dia"], "2027-01-02")
        self.assertEqual(self.doc["resumo"]["tokens"], "312.9k")
        self.assertFalse([f for f in os.listdir(self.tmp) if f.endswith(".tmp")])

    def test_pagina_escapa_html(self):
        h = open(os.path.join(self.tmp, "index.html"), encoding="utf-8").read()
        self.assertNotIn("<script>", h)
        self.assertNotIn('href="javascript:', h)
        self.assertIn('<a id="item-repos-stack-1"></a>', h)
        self.assertIn('href="#item-repos-stack-1"', h)
        self.assertNotIn("「", h)

    def test_historico_limitado(self):
        dias = os.path.join(self.tmp, "dias")
        for n in range(40):
            open(os.path.join(dias, f"horizon-2026-10-{n % 28 + 1:02d}.json"), "w").write("{}")
        publicar.publicar(os.path.join(FIX, "resultado.json"), "", self.tmp, 7.0,
                          agora=datetime(2027, 1, 3, 8, 35, tzinfo=BRT))
        datas = {n[8:18] for n in os.listdir(dias)}
        self.assertLessEqual(len(datas), publicar.DIAS_HISTORICO)
        self.assertIn("2027-01-03", datas)


class Pacote(unittest.TestCase):
    def test_compose_e_manifesto(self):
        comp = yaml.safe_load(open(os.path.join(APP, "docker-compose.yml")))
        man = yaml.safe_load(open(os.path.join(APP, "umbrel-app.yml")))
        env = comp["services"]["horizon"]["environment"]
        self.assertEqual(man["id"], "thainan-horizon")
        self.assertIn("thainan-cliproxyapi", man["dependencies"])
        self.assertEqual(env["HORIZON_APP_VERSAO"], man["version"])
        self.assertEqual(env["CLIPROXY_API_KEY"], "${APP_THAINAN_CLIPROXYAPI_API_KEY}")
        self.assertRegex(str(env["REF"]), r"^[0-9a-f]{40}$")
        self.assertRegex(str(env["HORIZON_COMMIT"]), r"^[0-9a-f]{40}$")
        self.assertIn("@sha256:", comp["services"]["horizon"]["image"])
        self.assertIn("@sha256:", comp["services"]["web"]["image"])
        self.assertEqual(comp["services"]["app_proxy"]["environment"]["APP_PORT"], 8080)
        cmd = comp["services"]["horizon"]["command"][0]
        for f in re.search(r"for f in (.*?); do", cmd).group(1).split():
            self.assertTrue(os.path.exists(os.path.join(APP, "app", f)), f)

    def test_config_fontes(self):
        c = json.load(open(os.path.join(APP, "app", "config.json")))
        self.assertEqual(c["sources"]["rss"], [])  # selfh.st saiu
        self.assertEqual(c["processing"]["profile_settings"]["repos-stack"]["threshold"], 7.0)
        self.assertTrue(c["sources"]["hackernews"]["enabled"])
        periodos = {s.get("since") for s in c["sources"]["github"] if not s.get("language")}
        self.assertEqual(periodos, {"daily", "weekly", "monthly"})
        self.assertEqual(c["ai"]["base_url"], "${CLIPROXY_BASE_URL}")

    def test_sem_segredo_no_pacote(self):
        for raiz, _, arqs in os.walk(APP):
            for a in arqs:
                if a.endswith((".png", ".pyc")):
                    continue
                t = open(os.path.join(raiz, a), encoding="utf-8").read()
                self.assertNotRegex(t, r"sk-[A-Za-z0-9]{20,}|Bearer [A-Za-z0-9]{20,}", a)


if __name__ == "__main__":
    unittest.main(verbosity=2)
