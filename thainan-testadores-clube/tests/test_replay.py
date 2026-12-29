import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
import classifica
import compilados


class DiffCompartilhado(unittest.TestCase):
    def test_falha_em_tela_fora_do_diff_com_mudanca_compartilhada(self):
        rotas = {"telas": [{"id": "inicio", "rota": "/", "arquivos": ["clube-app/src/pages/Inicio"]}]}
        arquivos = ["server/api.ts", "supabase/migrations/x.sql", "package.json", "package-lock.json",
                    "npm-shrinkwrap.json", "pnpm-lock.yaml", "yarn.lock", "bun.lock", "bun.lockb",
                    "vite.config.ts", "tailwind.config.js", "postcss.config.cjs", "index.html", "public/logo.svg"]
        falha = {"status": "failed", "erro": "elemento ausente", "url": "http://localhost:8080/"}
        for arquivo in arquivos:
            with self.subTest(arquivo=arquivo):
                caminho = "clube-app/" + arquivo
                mapa = classifica.mapa_diff([caminho], rotas)
                self.assertEqual(mapa["compartilhados"], [caminho])
                resultado = classifica.classificar_um("inicio", [falha] * 3, [], mapa, "", "", rotas, None)
                self.assertEqual(resultado["classe"], "quebrou-no-diff")

    def test_e2e_e_fora_da_app_nao_mapeiam_tela(self):
        mapa = classifica.mapa_diff(["clube-app/e2e/spec.ts", "server/api.ts", "package.json"], {})
        self.assertEqual((mapa["telas"], mapa["compartilhados"], mapa["sem_tela"]), ([], [], []))


class Montagem(unittest.TestCase):
    def test_limpa_so_as_subpastas_sem_seguir_links(self):
        with tempfile.TemporaryDirectory() as tmp:
            raiz = Path(tmp)
            saida, fora = raiz / "saida", raiz / "fora"
            for pasta in (saida / "tests", saida / "traces", fora / "tests"):
                pasta.mkdir(parents=True)
                (pasta / "antigo").touch()
            (saida / "tests/link").symlink_to(fora)
            (saida / "fixtures").symlink_to(fora)
            (saida / "outro.txt").touch()
            link = raiz / "link"
            link.symlink_to(fora)
            with patch.object(compilados, "RAIZ", raiz / "catalogo"):
                args = ["montar", "--sha-novo", "a" * 40, "--para"]
                self.assertEqual(compilados.main([*args, str(link)]), 2)
                self.assertEqual(compilados.main([*args, str(link / "sub")]), 2)
                self.assertEqual(compilados.main([*args, str(saida)]), 5)
            self.assertEqual(sorted(p.name for p in saida.iterdir()), ["outro.txt", "selecao.json"])
            self.assertTrue((fora / "tests/antigo").is_file())
            self.assertFalse((fora / "sub").exists())

    def test_sem_tentativas_nao_aprova(self):
        with tempfile.TemporaryDirectory() as tmp:
            raiz = Path(tmp)
            classificacao = raiz / "classificacao.json"
            classificacao.write_text(json.dumps({"testes": [{"nome": "inicio", "tentativas": []}]}))
            with patch.object(compilados, "RAIZ", raiz):
                with compilados.indice_travado() as ind:
                    ind["caminhos"]["inicio"] = {"estado": "estagio"}
                saida = io.StringIO()
                with redirect_stdout(saida):
                    self.assertEqual(compilados.main(["estabilizar", "--classificacao", str(classificacao)]), 0)
                self.assertIn("inicio: sem tentativas registradas", saida.getvalue())
                self.assertEqual(compilados.ler_json(raiz / "indice.json")["caminhos"]["inicio"], {"estado": "estagio"})
