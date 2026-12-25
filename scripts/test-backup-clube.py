"""Testes fora do Docker. PyYAML é obrigatório; rclone habilita o teste com remotes locais."""

from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tarfile
import tempfile
import time
import unittest
from zoneinfo import ZoneInfo

import yaml


APP = Path(__file__).resolve().parents[1] / 'thainan-backup-clube'
COMPOSE = yaml.safe_load((APP / 'docker-compose.yml').read_text())
SERVICES = COMPOSE['services']
SCRIPTS = {name: service['command'][0].replace('$$', '$') for name, service in SERVICES.items()}
COMPONENTES = ('front', 'backend', 'pgdump15', 'minio')
PUBLICA = 'age1' + 'a' * 58
SENHA_FICTICIA = 'ficticia $literal # dentro das aspas'
CHAVE_FICTICIA = 'IDENTIDADE-FICTICIA-NAO-PROPAGAR'
DIA = '2026-12-24'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def datar(path, dias):
    instante = time.time() - dias * 86400
    os.utime(path, (instante, instante))


class BackupClubeTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.data = self.root / 'data'
        self.clube = self.root / 'clube'
        self.tmp = self.root / 'tmp'
        self.bin = self.root / 'bin'
        for path in (self.data / 'logs', self.tmp, self.bin):
            path.mkdir(parents=True)
        self.env = {**os.environ, 'TMPDIR': str(self.tmp), 'PATH': f'{self.bin}:{os.environ["PATH"]}'}

    def script(self, nome):
        script = SCRIPTS[nome].rsplit('\nagenda ', 1)[0]
        caminhos = {'/config/rclone/rclone.conf': self.data / 'rclone.conf',
                    '/clube': self.clube, '/data': self.data}
        return re.sub(r'/config/rclone/rclone\.conf|/clube(?=/)|(?<!/clube)/data(?=/)',
                      lambda match: str(caminhos[match[0]]), script)

    def shell(self, nome, script, **env):
        return subprocess.run([*SERVICES[nome]['entrypoint'], script], text=True, capture_output=True,
                              check=True, timeout=30, env={**self.env, **SERVICES[nome]['environment'], **env}).stdout

    def stub(self, nome, script, diretorio=None):
        path = (diretorio or self.bin) / nome
        path.write_text('#!/bin/sh\nset -eu\n' + script)
        path.chmod(0o755)
        return path

    def test_agendas(self):
        for nome, hora, atraso in [('pacote', '0410', 60), ('backup', '0430', 120)]:
            with self.subTest(nome=nome):
                script = SCRIPTS[nome].split('\nagenda() {', 1)[1]
                relogio = f'''
                passo=0
                date() {{
                    case "$passo" in
                        0) echo '{DIA} 0400 1000' ;;
                        1) echo '{DIA} 0401 {999 + atraso}' ;;
                        2) echo '{DIA} 0402 {1000 + atraso}' ;;
                        3) echo '{DIA} {hora} 1180' ;;
                        4) echo '{DIA} {hora} 1185' ;;
                        5) echo '2026-12-25 {hora} 87580' ;;
                    esac
                }}
                rodada() {{ printf '%s %s\\n' "$1" "$(date)"; }}
                sleep() {{ passo=$((passo + 1)); [ "$passo" -lt 6 ] || exit 0; }}
                '''
                saida = self.shell(nome, relogio + '\nagenda() {' + script)
                self.assertEqual(saida.splitlines(), [
                    f'inicial {DIA} 0402 {1000 + atraso}', f'diária {DIA} {hora} 1180',
                    f'diária 2026-12-25 {hora} 87580',
                ])

    def pacote_json(self, ok, fim, dia=DIA):
        (self.data / 'pacote.json').write_text(json.dumps({
            'data': dia, 'inicio': f'{dia}T04:10:00-0300', 'fim': fim.strftime('%Y-%m-%dT%H:%M:%SZ'), 'ok': ok,
            'arquivo': f'clube-config-{dia}.tar.age', 'bytes': 3, 'tabelas_com_dados': 1, 'erro': '',
        }, separators=(',', ':')) + '\n')

    def test_estado_do_pacote(self):
        agora = datetime.now(timezone.utc)
        for status, erro in [(None, 'pacote_ausente'), ((True, 27), 'pacote_velho'),
                             ((False, 1), 'pacote_falhou'), ((True, 25), '')]:
            with self.subTest(status=status):
                if status is not None:
                    ok, horas = status
                    self.pacote_json(ok, agora - timedelta(hours=horas))
                saida = self.shell('backup', self.script('backup') + '\nler_pacote; printf "%s:%s" "$pacote_ok" "$pacote_erro"')
                self.assertEqual(saida, f'{str(not erro).lower()}:{erro}')

    def test_rodada_inicial_espera_pacote_novo(self):
        self.pacote_json(True, datetime.now(timezone.utc) - timedelta(hours=1))
        antigo = self.data / 'antigo.json'
        (self.data / 'pacote.json').rename(antigo)
        self.pacote_json(False, datetime.now(timezone.utc))
        novo = self.data / 'novo.json'
        (self.data / 'pacote.json').rename(novo)
        antigo.rename(self.data / 'pacote.json')
        script = self.script('backup') + f'''
        sleep() {{ printf 'esperou\\n'; mv {novo} {self.data / 'pacote.json'}; }}
        esperar_pacote inicial
        printf '%s:%s\\n' "$pacote_ok" "$pacote_erro"
        '''
        self.assertEqual(self.shell('backup', script).splitlines(), ['esperou', 'false:pacote_falhou'])

    def test_compose_e_sigilo(self):
        self.assertEqual(yaml.safe_load((APP / 'umbrel-app.yml').read_text())['version'], '0.2.2')
        for nome, script in SCRIPTS.items():
            with self.subTest(nome=nome):
                subprocess.run(['/bin/sh', '-n'], input=script, text=True, check=True)
                self.assertNotRegex(SERVICES[nome]['command'][0], r'(?<!\$)\$(?!\$)')
                self.assertNotIn('/scripts', str(SERVICES[nome]))
                self.assertNotRegex(script, r'(?m)\bset\s+-\w*x|\bsh\s+-\w*x')
                self.assertNotRegex(script, r'(?im)\b(?:echo|printf|cat|tee|head|tail)\b[^\n]*(?:password|\.agekey|\$\{?chave\b)')
        self.assertNotIn('/clube', str(SERVICES['backup']['volumes']))
        self.assertNotIn('/clube/data/db/', SCRIPTS['pacote'])
        self.assertNotIn('/clube/data/minio/', SCRIPTS['pacote'])

    @unittest.skipUnless(shutil.which('rclone'), 'requer rclone para testar dois remotes locais reais')
    def test_incremental_retencao_e_status_inclusive_em_falha(self):
        origem = self.root / 'origem'
        drive = self.root / 'drive'
        destino = drive / 'Backup do clube'
        for bucket, arquivo, conteudo in [('arquivos', 'foto', b'123'), ('backups', 'dump', b'12345')]:
            (origem / bucket).mkdir(parents=True)
            (origem / bucket / arquivo).write_bytes(conteudo)
        (destino / 'arquivos').mkdir(parents=True)
        sobra = destino / 'arquivos' / 'so-no-drive'
        sobra.write_text('manter')
        conf = self.data / 'rclone.conf'
        conf.write_text(f'[minioclube]\ntype = alias\nremote = {origem}\n'
                        f'[backupclube]\ntype = alias\nremote = {drive}\n')
        conf.chmod(0o400)
        (self.data / 'chave').mkdir()
        destinatario = self.data / 'chave/destinatario.txt'
        destinatario.write_text(PUBLICA + '\n')
        (self.data / 'chave/clube-backup.agekey').write_text(CHAVE_FICTICIA)
        config = self.data / 'saida/config'
        (config / 'diario').mkdir(parents=True)
        (config / 'artefatos').mkdir()
        arquivo = f'clube-config-{DIA}.tar.age'
        (config / 'diario' / arquivo).write_bytes(b'abc')
        nomes = [f'{nome}-{"a" * 16}.tar.gz.age' for nome in COMPONENTES]
        (self.data / 'artefatos-atuais.txt').write_text('\n'.join(nomes) + '\n')
        for nome in nomes:
            path = config / 'artefatos' / nome
            path.write_text(nome)
            datar(path, 70)
        for nome in ('.minio-id', 'debug.txt', 'front-incompleto.tar.gz.age.tmp'):
            (config / 'artefatos' / nome).write_text('somente local')
        remoto = destino / 'config'
        (remoto / 'diario').mkdir(parents=True)
        (remoto / 'artefatos').mkdir()
        apagar = [remoto / 'artefatos/minio-0123456789abcdef.tar.gz.age']
        manter = [remoto / 'diario/nao-e-pacote.tar.age', remoto / 'artefatos/front-outra-coisa.tar.gz.age']
        for path in apagar + manter:
            path.touch()
            datar(path, 200)
        velho = (datetime.now(ZoneInfo('America/Sao_Paulo')).date() - timedelta(days=200)).isoformat()
        (self.data / 'artefatos-vistos.txt').write_text(f'{apagar[0].name} {velho}\n')
        self.pacote_json(True, datetime.now(timezone.utc))

        def rodada():
            self.shell('backup', self.script('backup') + '\nrodada teste')
            status = (self.data / 'ultimo.json').read_bytes()
            self.assertEqual((destino / 'status.json').read_bytes(), status)
            self.assertEqual(list(self.tmp.iterdir()), [])
            return json.loads(status)

        antigo = self.data / 'logs/backup-2000-01-01.log'
        antigo.touch()
        datar(antigo, 31)
        status = rodada()
        self.assertEqual((status['ok'], status['buckets'], status['bytes']), (True, 2, 8))
        self.assertEqual(status['pacote'], {'ok': True, 'data': DIA, 'arquivo': arquivo})
        self.assertTrue(status['config_enviado'])
        self.assertIn(PUBLICA, (remoto / 'LEIA-ME.txt').read_text())
        self.assertEqual((remoto / 'diario' / arquivo).read_bytes(), b'abc')
        self.assertEqual({p.name for p in (remoto / 'artefatos').iterdir()}, set(nomes) | {manter[1].name})
        self.assertTrue(all(path.exists() for path in manter))
        self.assertFalse(any(path.exists() for path in apagar))
        self.assertEqual((destino / 'backups/dump').read_bytes(), b'12345')
        # Espelho: o que só existia no Drive vai para removidos/<dia>/<bucket>, não some na hora.
        self.assertFalse(sobra.exists())
        hoje = datetime.now(ZoneInfo('America/Sao_Paulo')).strftime('%Y-%m-%d')
        self.assertEqual((destino / 'removidos' / hoje / 'arquivos/so-no-drive').read_text(), 'manter')
        self.assertFalse(antigo.exists())
        self.assertEqual(rodada()['bytes'], 0)
        self.assertEqual(conf.stat().st_mode & 0o777, 0o400)

        leia_me = remoto / 'LEIA-ME.txt'
        for tamanho in (1000, 1957, 4000):
            with self.subTest(tamanho_pq=tamanho):
                publica_pq = 'age1pq1' + 'a' * (tamanho - 7)
                destinatario.write_text(publica_pq + '\n')
                status = rodada()
                self.assertTrue(status['ok'], status)
                self.assertTrue(status['config_enviado'])
                self.assertEqual(leia_me.read_text().splitlines()[-1], f'Chave pública: {publica_pq}')

        ultimo_leia_me = leia_me.read_text()
        for nome, invalido in [('PQ truncada', 'age1pq1' + 'a' * 55 + '\n'),
                               ('PQ curta', 'age1pq1' + 'a' * 992 + '\n'),
                               ('PQ longa', 'age1pq1' + 'a' * 3994 + '\n'),
                               ('caractere inválido', publica_pq[:-1] + '!\n'),
                               ('NUL no fim', PUBLICA + '\0'),
                               ('linha vazia extra', PUBLICA + '\n\n'),
                               ('segunda linha inválida', PUBLICA + '\ninvalida\n')]:
            with self.subTest(invalido=nome):
                destinatario.write_text(invalido)
                status = rodada()
                self.assertFalse(status['ok'])
                self.assertFalse(status['config_enviado'])
                self.assertEqual(status['erros'], ['config_destinatario'])
                self.assertEqual(leia_me.read_text(), ultimo_leia_me)
        destinatario.write_text(PUBLICA + '\n')

        (destino / 'arquivos').rename(destino / 'arquivos-anteriores')
        (destino / 'arquivos').touch()  # Impede a cópia do primeiro bucket.
        (origem / 'backups/outro').write_bytes(b'12')
        self.pacote_json(False, datetime.now(timezone.utc))
        status = rodada()
        self.assertEqual((status['ok'], status['buckets'], status['bytes']), (False, 2, 2))
        self.assertIn('bucket_copia', status['erros'])
        self.assertIn('pacote_falhou', status['erros'])
        self.assertEqual((destino / 'backups/outro').read_bytes(), b'12')
        self.assertFalse(any(CHAVE_FICTICIA.encode() in p.read_bytes() for p in destino.rglob('*') if p.is_file()))

        self.pacote_json(True, datetime.now(timezone.utc))
        (config / 'diario' / arquivo).unlink()
        status = rodada()
        self.assertFalse(status['config_enviado'])
        self.assertIn('pacote_arquivo_ausente', status['erros'])

    def preparar_retencao(self):
        fuso = ZoneInfo('America/Sao_Paulo')
        self.hoje = datetime.now(fuso).date()
        r = type('R', (), {})()
        r.dia = lambda atras: (self.hoje - timedelta(days=atras)).isoformat()
        r.corte = r.dia(90)
        r.origem = self.root / 'origem'
        r.destino = self.root / 'drive' / 'Backup do clube'
        r.dumps_origem = r.origem / 'roost-backups/backups'
        r.dumps_origem.mkdir(parents=True)
        (r.dumps_origem / f'backup-{r.dia(0)}T06-30-00-000Z.sql.gz').write_bytes(b'novo')
        (r.origem / 'roost-uploads').mkdir(parents=True)
        (r.origem / 'roost-uploads/foto').write_bytes(b'f')
        conf = self.data / 'rclone.conf'
        conf.write_text(f'[minioclube]\ntype = alias\nremote = {r.origem}\n'
                        f'[backupclube]\ntype = alias\nremote = {self.root / "drive"}\n')
        (self.data / 'chave').mkdir()
        (self.data / 'chave/destinatario.txt').write_text(PUBLICA + '\n')
        r.config = self.data / 'saida/config'
        (r.config / 'diario').mkdir(parents=True)
        (r.config / 'artefatos').mkdir()
        r.arquivo = f'clube-config-{r.dia(1)}.tar.age'
        (r.config / 'diario' / r.arquivo).write_bytes(b'abc')
        r.atuais = [f'{nome}-{"a" * 16}.tar.gz.age' for nome in COMPONENTES]
        (self.data / 'artefatos-atuais.txt').write_text('\n'.join(r.atuais) + '\n')
        for nome in r.atuais:
            (r.config / 'artefatos' / nome).write_text(nome)
        r.remoto = r.destino / 'config'
        (r.remoto / 'diario').mkdir(parents=True)
        (r.remoto / 'artefatos').mkdir()
        r.dumps = r.destino / 'roost-backups/backups'
        r.dumps.mkdir(parents=True)
        r.status_json = r.destino / 'status.json'
        r.status_json.write_text('{}')
        self.pacote_json(True, datetime.now(timezone.utc), r.dia(1))
        return r

    def rodar(self):
        self.shell('backup', self.script('backup') + '\nrodada teste')
        return json.loads((self.data / 'ultimo.json').read_text())

    def artefato_remoto(self, r, nome, dias=200):
        path = r.remoto / 'artefatos' / nome
        path.write_text(nome)
        datar(path, dias)
        return path

    @unittest.skipUnless(shutil.which('rclone'), 'requer rclone para testar dois remotes locais reais')
    def test_retencao_90_dias_minimo_7(self):
        r = self.preparar_retencao()
        dia, corte = r.dia, r.corte
        velho = r.dumps_origem / f'backup-{dia(120)}T06-30-00-000Z.sql.gz'
        velho.write_bytes(b'velho')
        datar(velho, 120)
        # Diário: 9 pacotes, vários com mais de 90 dias.
        diarios = {r.arquivo} | {f'clube-config-{dia(n)}.tar.age' for n in (2, 3, 100, 101, 102, 103, 104, 200)}
        for nome in diarios - {r.arquivo}:
            (r.remoto / 'diario' / nome).write_bytes(b'x')
        (r.remoto / 'diario/nao-e-pacote.tar.age').write_bytes(b'x')
        ordenados = sorted(diarios, reverse=True)
        esperados = {n for i, n in enumerate(ordenados) if i < 7 or n[13:23] >= corte}
        # Dumps no Drive: 5 antigos + o novo = 6 (< 7), nada sai mesmo com 95 e 96 dias.
        for n in (1, 2, 3, 95, 96):
            (r.dumps / f'backup-{dia(n)}T06-30-00-000Z.sql.gz').write_bytes(b'd')
        # Artefatos fora do pacote atual: visto há 30 dias fica, visto há 120 sai, sem histórico e velho sai.
        recente, antigo = f'front-{"b" * 16}.tar.gz.age', f'backend-{"c" * 16}.tar.gz.age'
        sem_historico = f'minio-{"d" * 16}.tar.gz.age'
        for nome in (recente, antigo, sem_historico):
            self.artefato_remoto(r, nome)
        # O anterior que o servidor ainda guarda fica no Drive, mesmo velho e sem histórico.
        anterior = f'pgdump15-{"e" * 16}.tar.gz.age'
        (r.config / 'artefatos' / anterior).write_text(anterior)
        self.artefato_remoto(r, anterior)
        (self.data / 'artefatos-vistos.txt').write_text(f'{recente} {dia(30)}\n{antigo} {dia(120)}\n')
        # Removidos: pasta de 100 dias sai, a de 10 fica.
        for n in (100, 10):
            pasta = r.destino / 'removidos' / dia(n) / 'roost-uploads'
            pasta.mkdir(parents=True)
            (pasta / 'x').write_text('x')

        status = self.rodar()
        self.assertTrue(status['ok'], status)
        self.assertEqual({p.name for p in (r.remoto / 'diario').iterdir()}, esperados | {'nao-e-pacote.tar.age'})
        self.assertIn(r.arquivo, esperados)
        self.assertEqual(len(esperados), 7)
        self.assertEqual(len(list(r.dumps.iterdir())), 6)
        self.assertFalse((r.dumps / velho.name).exists())
        self.assertEqual({p.name for p in (r.remoto / 'artefatos').iterdir()}, set(r.atuais) | {recente, anterior})
        self.assertFalse((r.destino / 'removidos' / dia(100)).exists())
        self.assertTrue((r.destino / 'removidos' / dia(10) / 'roost-uploads/x').exists())
        self.assertEqual(status['apagados'], (len(diarios) - 7) + 2 + 1)
        vistos = dict(l.split() for l in (self.data / 'artefatos-vistos.txt').read_text().splitlines())
        self.assertEqual(vistos, {**{n: dia(0) for n in r.atuais}, recente: dia(30)})
        self.assertEqual(json.loads(r.status_json.read_text())['ok'], True)

        # Dumps acima do mínimo: saem os que passam de 90 dias além dos 7 mais recentes.
        for n in (97, 98, 120):
            (r.dumps / f'backup-{dia(n)}T06-30-00-000Z.sql.gz').write_bytes(b'd')
        status = self.rodar()
        self.assertTrue(status['ok'], status)
        restantes = sorted(p.name for p in r.dumps.iterdir())
        self.assertEqual(len(restantes), 7)
        self.assertNotIn(f'backup-{dia(120)}T06-30-00-000Z.sql.gz', restantes)
        self.assertNotIn(f'backup-{dia(98)}T06-30-00-000Z.sql.gz', restantes)
        self.assertIn(f'backup-{dia(0)}T06-30-00-000Z.sql.gz', restantes)

        # Sem lixeira do Drive: o rclone recebe --drive-use-trash=false em toda exclusão.
        script = SCRIPTS['backup']
        for comando in ('deletefile', 'purge', 'delete "$remote/config/artefatos"'):
            trecho = script.split(comando, 1)[1].split('>/dev/null', 1)[0]
            self.assertIn('--drive-use-trash=false', trecho, comando)

    @unittest.skipUnless(shutil.which('rclone'), 'requer rclone para testar dois remotes locais reais')
    def test_retencao_falhas_seguras(self):
        r = self.preparar_retencao()
        dia = r.dia
        recente = f'front-{"b" * 16}.tar.gz.age'
        self.artefato_remoto(r, recente)
        historico = f'{recente} {dia(10)}\n'
        (self.data / 'artefatos-vistos.txt').write_text(historico)
        # awk do histórico falhando: erro, nada apagado e histórico intacto.
        awk_real = shutil.which('awk', path=self.env['PATH'])
        self.stub('awk', f'case "$*" in *visto*) exit 2 ;; esac\nexec {awk_real} "$@"\n')
        status = self.rodar()
        self.assertFalse(status['ok'])
        self.assertIn('retencao_lista', status['erros'])
        self.assertTrue((r.remoto / 'artefatos' / recente).exists())
        self.assertEqual((self.data / 'artefatos-vistos.txt').read_text(), historico)
        (self.bin / 'awk').unlink()

        # Sem histórico: tudo o que está no Drive conta como visto hoje, nada sai.
        (self.data / 'artefatos-vistos.txt').unlink()
        status = self.rodar()
        self.assertTrue(status['ok'], status)
        self.assertTrue((r.remoto / 'artefatos' / recente).exists())
        vistos = dict(l.split() for l in (self.data / 'artefatos-vistos.txt').read_text().splitlines())
        self.assertEqual(vistos[recente], dia(0))

        # Mínimo de 7 segurando pacotes velhos: o corte dos artefatos recua até o 7º pacote.
        for path in (r.remoto / 'diario').iterdir():
            path.unlink()
        (r.config / 'diario' / r.arquivo).unlink()
        velhos = [dia(n) for n in range(100, 107)]
        for d in velhos:
            (r.remoto / 'diario' / f'clube-config-{d}.tar.age').write_bytes(b'x')
        (r.config / 'diario' / f'clube-config-{velhos[0]}.tar.age').write_bytes(b'x')
        self.pacote_json(True, datetime.now(timezone.utc), velhos[0])
        usado = f'backend-{"c" * 16}.tar.gz.age'
        self.artefato_remoto(r, usado)
        (self.data / 'artefatos-vistos.txt').write_text(f'{usado} {dia(104)}\n')
        status = self.rodar()
        self.assertEqual(len(list((r.remoto / 'diario').iterdir())), 7)
        self.assertTrue((r.remoto / 'artefatos' / usado).exists())

        # Origem vazia com Drive cheio: não espelha, avisa e não move nada para removidos.
        (r.origem / 'roost-uploads/foto').unlink()
        (r.destino / 'roost-uploads').mkdir(exist_ok=True)
        (r.destino / 'roost-uploads/foto').write_bytes(b'f')
        status = self.rodar()
        self.assertIn('bucket_origem_vazia', status['erros'])
        self.assertTrue((r.destino / 'roost-uploads/foto').exists())

    def test_pacote_tar_manifesto_rotacao_cache_e_limpeza(self):
        clube_data = self.clube / 'data'
        for pasta in ('cfg/env', 'front/assets', 'backend', 'pgdump15', 'bin', 'done/rollback'):
            (clube_data / pasta).mkdir(parents=True)
        (clube_data / 'cfg/env/db.env').write_text(f"POSTGRES_PASSWORD='{SENHA_FICTICIA}'\n")
        (self.clube / 'docker-compose.yml').write_text('services:\n  db:\n    image: supabase/postgres:15.8.1.060\n')
        (self.clube / 'umbrel-app.yml').write_text('version: 1.2.3\n')
        (clube_data / 'front/index.html').write_text('<script src="assets/index-um.js"></script>')
        (clube_data / 'front/assets/index-um.js').write_text('js')
        (clube_data / 'backend/server.js').write_text('backend')
        (clube_data / 'pgdump15/VERSAO').write_text('15.20\n')
        (clube_data / 'done/front-novo.tgz').touch()
        velho = clube_data / 'done/front-velho.tgz'
        velho.touch()
        datar(velho, 4)
        (clube_data / 'done/rollback/front-ignorar.tgz').touch()
        (clube_data / 'done/backend-novo.tar.gz').touch()
        minio = self.stub('minio', "echo 'MinIO fictício'\n", clube_data / 'bin')
        cache_bin = self.data / 'bin'
        cache_bin.mkdir()
        age = self.stub('age', '''
            if [ "$1" = --version ]; then echo v1.4.0; exit; fi
            [ "$1" = -R ] && [ "$(basename "$2")" = destinatario.txt ]
            cat
        ''', cache_bin)
        keygen = self.stub('age-keygen', f'''
            case $1 in
                -o) printf '%s\\n' {shlex.quote(CHAVE_FICTICIA)} > "$2"; echo {shlex.quote(CHAVE_FICTICIA)} >&2 ;;
                -y) echo {PUBLICA} ;;
                *) exit 1 ;;
            esac
        ''', cache_bin)
        banco = f'''[ "$PGPASSWORD" = {shlex.quote(SENHA_FICTICIA)} ]
        printf '%s\\n' "$PGPASSWORD" >&2
        while [ "$#" -gt 0 ] && [ "$1" != -f ]; do shift; done
        '''
        self.stub('pg_dumpall', '[ "$1" = --globals-only ]\n' + banco + '''
            printf 'CREATE ROLE supabase_admin;\\nCREATE ROLE authenticator;\\n' > "$2"
        ''')
        self.stub('pg_dump', '[ "$1 $2 $3 $4" = "-Fc --create -d postgres" ]\n' + banco + 'echo dump > "$2"\n')
        self.stub('pg_restore', '''
            [ "$1" = -l ] && [ -s "$2" ]
            [ "${FALHAR_RESTORE:-0}" = 0 ] || exit 1
            printf '%s\\n' '1; 0 0 TABLE DATA auth users supabase_admin' '2; 0 0 ACL public FUNCTION anon' \\
                '3; 0 0 SCHEMA - auth supabase_admin' '4; 0 0 EXTENSION - vault supabase_admin'
        ''')
        self.stub('psql', f'''
            [ "$PGPASSWORD" = {shlex.quote(SENHA_FICTICIA)} ]
            case "$*" in *'SHOW server_version'*) echo 15.8 ;; *)
                cat > {self.root / 'contagens.sql'}
                printf '%s\\n' 'auth.users: 2' 'auth.identities: 2' 'storage.objects: 3' 'public.posts: 5' ;;
            esac
        ''')
        self.stub('date', f'''case "$*" in
            +%F) echo {DIA} ;;
            -u*) echo {DIA}T07:11:00Z ;;
            *) echo {DIA}T04:10:00-0300 ;;
        esac''')
        leituras = self.root / 'leituras-minio'
        self.stub('sha256sum', f'''
            if [ "$#" = 1 ] && [ "$1" = {minio} ]; then echo leitura >> {leituras}; fi
            exec {shlex.quote(shutil.which('sha256sum'))} "$@"
        ''')
        script = self.script('pacote')
        for path in (age, keygen):
            script, n = re.subn(rf'[0-9a-f]{{64}}(?=  {path.name}\x27)', sha(path), script)
            self.assertEqual(n, 1)
        diario = self.data / 'saida/config/diario'
        diario.mkdir(parents=True)
        for dia in range(1, 9):
            (diario / f'clube-config-2026-12-{dia:02d}.tar.age').touch()
        antigo = self.data / 'logs/pacote-2000-01-01.log'
        antigo.touch()
        datar(antigo, 31)

        def rodada(**env):
            self.shell('pacote', script + '\nrodada teste', **env)
            self.assertEqual(list(self.tmp.iterdir()), [])
            self.assertEqual(list(self.data.glob('.pacote.*')), [])
            return json.loads((self.data / 'pacote.json').read_text())

        status = rodada()
        self.assertTrue(status['ok'], status)
        self.assertEqual(status['tabelas_com_dados'], 1)
        self.assertEqual(len(list(diario.iterdir())), 7)
        self.assertFalse(antigo.exists())
        self.assertFalse((diario / 'clube-config-2026-12-02.tar.age').exists())
        self.assertEqual((self.data / 'chave/clube-backup.agekey').stat().st_mode & 0o777, 0o400)
        self.assertEqual((self.data / 'chave/destinatario.txt').read_text().strip(), PUBLICA)
        self.assertIn('count(*)', (self.root / 'contagens.sql').read_text())
        tar_path = diario / status['arquivo']
        self.assertEqual(tar_path.stat().st_size, status['bytes'])
        with tarfile.open(tar_path) as tar:
            base = f'clube-config-{DIA}/'
            files = {m.name.removeprefix(base): tar.extractfile(m).read() for m in tar if m.isfile()}
        self.assertEqual(set(files), {'db/globals.sql', 'db/postgres.dump', 'db/info.txt', 'cfg/env/db.env',
                                     'app/docker-compose.yml', 'app/umbrel-app.yml', 'VERSOES.txt', 'artefatos.txt',
                                     'LEIA-ME.txt', 'MANIFEST.sha256'})
        self.assertIn(SENHA_FICTICIA.encode(), files['cfg/env/db.env'])
        for trecho in (b'Postgres: 15.8', b'TABLE DATA: 1', b'ACL: 1', b'SCHEMA: 1', b'EXTENSION: 1',
                       b'auth.users: 2', b'auth.identities: 2', b'storage.objects: 3', b'public.posts: 5'):
            self.assertIn(trecho, files['db/info.txt'])
        for trecho in (b'front-novo.tgz', b'backend-novo.tar.gz', b'assets/index-um.js', b'MinIO fict',
                       b'db supabase/postgres:15.8.1.060', b'App: 1.2.3', b'15.20', b'rclone v1.76.1', b'v1.4.0'):
            self.assertIn(trecho, files['VERSOES.txt'])
        manifesto = {nome.removeprefix('./'): soma for soma, nome in
                     (linha.split('  ', 1) for linha in files['MANIFEST.sha256'].decode().splitlines())}
        self.assertEqual(manifesto, {nome: hashlib.sha256(conteudo).hexdigest()
                                     for nome, conteudo in files.items() if nome != 'MANIFEST.sha256'})
        artefatos = self.data / 'saida/config/artefatos'
        listado = (self.data / 'artefatos-atuais.txt').read_text().splitlines()
        self.assertEqual(len(listado), 4)
        originais = {}
        for linha in files['artefatos.txt'].decode().splitlines():
            nome, ident, arquivo, soma = linha.split()
            self.assertIn(arquivo, listado)
            self.assertEqual(soma, sha(artefatos / arquivo))
            with tarfile.open(artefatos / arquivo, 'r:gz') as tar:
                if nome == 'minio':
                    self.assertEqual(ident, sha(minio)[:16])
                    self.assertEqual(tar.getnames(), ['minio'])
                    self.assertEqual(tar.extractfile('minio').read(), minio.read_bytes())
                else:
                    self.assertIn(nome, tar.getnames())
            originais[nome] = arquivo
        self.assertEqual(set(originais), set(COMPONENTES))
        self.assertEqual(leituras.read_text().splitlines(), ['leitura'])
        inode = (artefatos / originais['minio']).stat().st_ino
        self.assertTrue(rodada()['ok'])
        self.assertEqual(leituras.read_text().splitlines(), ['leitura'])
        self.assertEqual((artefatos / originais['minio']).stat().st_ino, inode)
        for versao in ('segunda', 'terceira'):
            minio.write_text(f'#!/bin/sh\necho {versao}\n')
            (clube_data / 'backend/server.js').write_text(versao)
            self.assertTrue(rodada()['ok'])
        self.assertEqual(len(leituras.read_text().splitlines()), 3)
        for nome in ('minio', 'backend'):
            self.assertEqual(len(list(artefatos.glob(f'{nome}-*.tar.gz.age'))), 2)
            self.assertFalse((artefatos / originais[nome]).exists())
        antes = sha(tar_path)
        status = rodada(FALHAR_RESTORE='1')
        self.assertEqual((status['ok'], status['erro']), (False, 'dump_invalido'))
        self.assertEqual(sha(tar_path), antes)
        # Cache inválido: tenta baixar e não executa o binário adulterado.
        age_original = age.read_bytes()
        age.write_text('#!/bin/sh\nexit 0\n')
        self.stub('wget', f'echo tentou >> {self.root / "download"}; exit 1\n')
        status = rodada()
        self.assertEqual((status['ok'], status['erro']), (False, 'age'))
        self.assertEqual((self.root / 'download').read_text(), 'tentou\n')
        self.assertEqual(sha(tar_path), antes)
        age.write_bytes(age_original)
        self.assertTrue(rodada()['ok'])
        for arquivo in (self.data / 'pacote.json', self.data / f'logs/pacote-{DIA}.log'):
            self.assertNotIn(SENHA_FICTICIA, arquivo.read_text())
            self.assertNotIn(CHAVE_FICTICIA, arquivo.read_text())


if __name__ == '__main__':
    unittest.main()
