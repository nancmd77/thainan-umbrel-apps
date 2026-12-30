#!/usr/bin/env python3
"""Testes do modelo de IA do coletor (thainan-vagas-clube), sem rede.

- MODELO padrão é coletor-team(low) e MODELO_PERMITIDO só aceita coletor-team(<esforço>);
  clube-ia (que também atende contas fora do Team) e qualquer outro nome são recusados.
- Sem conta Team o CLIProxy responde 429/5xx: a classificação vira "ia indisponível",
  a rodada para em 3 candidatos seguidos e nenhum pedido sai com outro modelo.
Uso: python3 scripts/test-thainan-vagas-clube.py
"""
import io
import json
import os
import socket
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

ROBO = Path(__file__).resolve().parents[1] / "thainan-vagas-clube" / "robo"
sys.path.insert(0, str(ROBO))

from vagas_coletor import __version__, ia, rede, rodar  # noqa: E402


class Resposta(io.BytesIO):
    def __init__(self, corpo=b"", status=200):
        if isinstance(corpo, (dict, list)):
            corpo = json.dumps(corpo).encode()
        super().__init__(corpo)
        self.status = status
        self.headers = {}

    def getcode(self):
        return self.status


def http_erro(req, codigo):
    return HTTPError(req.full_url, codigo, "erro fictício", {}, Resposta(b'{"error":{"message":"ficticio"}}'))


class Post:
    rede = "x"


class Banco:
    def marcar(self, *_):
        raise AssertionError("nada deveria ser marcado sem classificação")


class SemRede(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(socket.socket, "connect", side_effect=AssertionError("rede no teste")))
        self.enterContext(patch.object(socket, "getaddrinfo", side_effect=AssertionError("DNS no teste")))


class ModeloTest(SemRede):
    def test_padrao_e_coletor_team_low(self):
        self.assertEqual(ia.MODELO, "coletor-team(low)")
        with patch.dict(os.environ, {}, clear=True):
            opcoes = rodar._opcoes_ia()
        self.assertEqual(opcoes["modelo"], "coletor-team(low)")
        self.assertEqual(opcoes["base"], "https://cliproxy.thainancaldeira.com.br/v1")

    def test_aceita_coletor_team_com_esforco(self):
        for modelo in ("coletor-team", "coletor-team(low)", "coletor-team(medium)", "coletor-team(high)"):
            with self.subTest(modelo=modelo), patch.dict(os.environ, {"MODELO": modelo}, clear=True):
                self.assertEqual(rodar._opcoes_ia()["modelo"], modelo)

    def test_recusa_clube_ia_e_outros_modelos(self):
        for modelo in ("clube-ia", "clube-ia(low)", "pi-team", "gpt-6.2-sol", "gpt-6.2-sol(low)",
                       "coletor-team(LOW)", "coletor-team(low", "coletor-team()", "coletor-team(low) ",
                       "x-coletor-team(low)", "coletor-team(low)x", "coletor-team(a-b)", ""):
            with self.subTest(modelo=modelo), patch.dict(os.environ, {"MODELO": modelo}, clear=True):
                with self.assertRaises(rodar.Falha) as erro:
                    rodar._opcoes_ia()
                self.assertEqual(erro.exception.codigo, rodar.ERRO)
                self.assertIn("use coletor-team ou coletor-team(<esforço>)", str(erro.exception))

    def test_compose_e_manifesto_na_mesma_versao(self):
        app = ROBO.parent
        compose = (app / "docker-compose.yml").read_text(encoding="utf-8")
        manifesto = (app / "umbrel-app.yml").read_text(encoding="utf-8")
        self.assertIn('MODELO: "coletor-team(low)"', compose)
        self.assertNotIn("clube-ia", compose)
        self.assertIn(f'version: "{__version__}"', manifesto)
        self.assertEqual(__version__, "0.2.2")


class SemTeamTest(SemRede):
    """Sem Team o alias não existe/está em cota: o proxy dá 429 ou 5xx e o coletor falha fechado."""

    def chamar(self, codigos):
        pedidos = []
        respostas = iter(codigos)

        def urlopen(req, timeout):
            pedidos.append((req.full_url, json.loads(req.data)["model"]))
            raise http_erro(req, next(respostas))

        return pedidos, patch.object(rede, "urlopen", side_effect=urlopen)

    def test_429_e_5xx_viram_ia_indisponivel_numa_chamada_so(self):
        for codigo in (429, 500, 502, 503, 504):
            pedidos, falso = self.chamar([codigo, codigo])
            with self.subTest(codigo=codigo), falso:
                with self.assertRaises(ia.IAIndisponivel):
                    ia.classificar("vaga", "preciso de editor", "x", base=ia.BASE, chave="ficticia",
                                   modelo=ia.MODELO)
                self.assertEqual(pedidos, [(ia.BASE + "/chat/completions", "coletor-team(low)")])

    def test_rodada_para_em_3_seguidos_sem_trocar_de_modelo(self):
        pedidos, falso = self.chamar([429, 503, 429, 503, 429])
        candidatas = [(Post(), None, "vaga", f"preciso de editor {i}", None, set()) for i in range(5)]
        contas = {"fora_do_esquema": 0, "falhas_ia": 0, "classificadas": 0}
        with patch.dict(os.environ, {}, clear=True), falso:
            with self.assertRaises(rodar.Falha) as erro:
                rodar._classificar(iter(candidatas), Banco(), {"cliproxy-key": "ficticia"}, rodar._opcoes_ia(), contas)
        self.assertEqual(erro.exception.codigo, rodar.FALHA_IA)
        self.assertEqual(str(erro.exception), "ia indisponível em 3 candidatos seguidos")
        self.assertEqual(len(pedidos), 3)
        self.assertEqual({p for p in pedidos}, {(ia.BASE + "/chat/completions", "coletor-team(low)")})
        self.assertEqual(contas["falhas_ia"], 3)
        self.assertEqual(contas["classificadas"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
