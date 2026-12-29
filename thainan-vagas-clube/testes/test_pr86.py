import io, json, os, socket, sqlite3, subprocess, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from urllib.error import URLError

RAIZ = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(RAIZ / "robo"), str(RAIZ)]
from vagas_coletor import busca, datas, estado, rodar  # noqa: E402
import laco  # noqa: E402


class Resp(io.BytesIO):
    def __init__(self, codigo, corpo=b"", headers=None):
        super().__init__(corpo)
        self.codigo, self.headers = codigo, headers or {}
    def getcode(self):
        return self.codigo


def usadas(db):
    return dict(db.execute("SELECT motor, usadas FROM cotas").fetchall())


class Cotas(unittest.TestCase):
    def coletar(self, efeito):
        db = sqlite3.connect(":memory:")
        cotas = busca.Cotas(db, dict(busca.COTAS))
        with mock.patch.object(busca.rede, "urlopen", side_effect=efeito), mock.patch.object(busca.time, "sleep"):
            c = busca.coletar(["site:x.com vaga editor"], cotas, "http://freellm:3001/v1", "k")
        return usadas(db), c

    def test_conexao_recusada_devolve(self):
        u, c = self.coletar(URLError(ConnectionRefusedError()))
        self.assertEqual(sum(u.values()), 0)
        self.assertEqual(c.erros, 5)

    def test_429_devolve(self):
        u, _ = self.coletar(lambda *a, **k: Resp(429, headers={"Retry-After": "0"}))
        self.assertEqual(sum(u.values()), 0)

    def test_429_com_cota_esgotada_nao_espera_e_devolve(self):
        db = sqlite3.connect(":memory:")
        cotas = busca.Cotas(db, busca.ler_cotas('{"parallel-search":1}'))
        ok = json.dumps({"results": []}).encode()
        def responder(req, **_):
            if json.loads(req.data)["engine"] == "parallel-search":
                return Resp(429, headers={"Retry-After": "5"})
            return Resp(200, ok)
        with mock.patch.object(busca.rede, "urlopen", side_effect=responder), \
             mock.patch.object(busca.time, "sleep") as espera:
            busca.coletar(["site:x.com vaga editor"], cotas, "http://freellm:3001/v1", "k")
        espera.assert_not_called()
        self.assertEqual(usadas(db).get("parallel-search", 0), 0)

    def test_timeout_e_200_invalido_contam(self):
        u, _ = self.coletar(URLError(socket.timeout()))
        self.assertEqual(sum(u.values()), 5)
        u, _ = self.coletar(lambda *a, **k: Resp(200, b"nao json"))
        self.assertEqual(sum(u.values()), 5)

    def test_devolver_usa_dia_da_reserva(self):
        db = sqlite3.connect(":memory:")
        cotas = busca.Cotas(db, dict(busca.COTAS))
        antes = datas.agora().replace(hour=23, minute=59, second=59)
        self.assertTrue(cotas.reservar("exa-search", antes))
        cotas.devolver("exa-search", antes)
        self.assertEqual(usadas(db), {"exa-search": 0})

    def test_simulacao_conta_na_cota_real(self):
        # Fixa o comportamento: a simulação faz buscas reais, então gasta a cota do dia.
        with tempfile.TemporaryDirectory() as d:
            data = Path(d); (data / "segredos").mkdir()
            (data / "segredos" / "freellm-key").write_text("k")
            ok = json.dumps({"results": []}).encode()
            with mock.patch.object(busca.rede, "urlopen", side_effect=lambda *a, **k: Resp(200, ok)):
                rodar.rodada(data, simular=True)
            db = sqlite3.connect(data / "vagas.sqlite3")
            self.assertGreater(sum(usadas(db).values()), 0)
            self.assertFalse((data / "estado.json").exists())


class Laco(unittest.TestCase):
    def test_codigo_7_registrado_nao_chama_falha(self):
        with tempfile.TemporaryDirectory() as d:
            data = Path(d); (data / "segredos").mkdir()
            rid = "a" * 32
            chamadas = []
            def processo(args, data_, prazo, **kw):
                chamadas.append(args)
                if "--preparar" in args:
                    return SimpleNamespace(returncode=0)
                if "--falha" in args:
                    raise AssertionError("não deveria reportar falha")
                estado.registrar(data, rid, rodar.LOTE_SEM_INDICE, "lote recusado", "")
                return SimpleNamespace(returncode=7, stdout=b"lote recusado")
            with mock.patch.object(laco, "processo", processo), mock.patch.object(laco, "uuid4", return_value=SimpleNamespace(hex=rid)):
                self.assertEqual(laco._executar(data, False), 7)
            self.assertEqual(len(chamadas), 2)
            self.assertEqual(estado.ler(data)["falhas_seguidas"], 1)


class Cache(unittest.TestCase):
    def test_cache_gravado_com_fsync_e_sem_sobra(self):
        arquivos = {n: (b"[\"q\"]" if n.endswith(".json") else b"x = 1\n") for n in laco.ARQUIVOS}
        with tempfile.TemporaryDirectory() as d:
            data = Path(d); pasta = data / ".rodada-t"; pasta.mkdir()
            sha = "b" * 40
            real = os.fsync
            with mock.patch.object(laco, "baixar", return_value=arquivos), \
                 mock.patch.object(estado.os, "fsync", side_effect=real) as fs:
                laco.preparar(data, pasta, sha)
            self.assertGreaterEqual(fs.call_count, 2)  # pacote e VERSAO
            self.assertEqual(laco.ler_cache(data / "cache" / f"{sha}.zip"), arquivos)
            self.assertEqual(sorted(p.name for p in (data / "cache").iterdir()), sorted([f"{sha}.zip", "VERSAO"]))
            self.assertFalse((pasta / ".pacote.zip").exists())

    def test_cache_truncado_baixa_de_novo(self):
        arquivos = {n: (b"[\"q\"]" if n.endswith(".json") else b"x = 1\n") for n in laco.ARQUIVOS}
        with tempfile.TemporaryDirectory() as d:
            data = Path(d); pasta = data / ".rodada-t"; pasta.mkdir(); (data / "cache").mkdir()
            sha = "c" * 40
            (data / "cache" / f"{sha}.zip").write_bytes(b"")  # simula queda de energia sem fsync
            with mock.patch.object(laco, "baixar", return_value=arquivos) as b:
                laco.preparar(data, pasta, sha)
            b.assert_called_once()


if __name__ == "__main__":
    unittest.main()
