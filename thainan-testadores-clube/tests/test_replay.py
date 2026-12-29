import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
import classifica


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
