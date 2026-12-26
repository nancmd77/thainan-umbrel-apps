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
        self.chave_arquivos = self.data / 'chave/arquivos-crypt.conf'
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

    def pacote_json(self, ok, fim, dia=DIA, chave=''):
        status = {
            'data': dia, 'inicio': f'{dia}T04:10:00-0300', 'fim': fim.strftime('%Y-%m-%dT%H:%M:%SZ'), 'ok': ok,
            'arquivo': f'clube-config-{dia}.tar.age', 'bytes': 3, 'tabelas_com_dados': 1, 'erro': '',
        }
        if chave is not None:
            status['chave_arquivos'] = chave
        (self.data / 'pacote.json').write_text(json.dumps(status, separators=(',', ':')) + '\n')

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

    def test_hash_no_estado_do_pacote(self):
        script = self.script('backup') + '\nler_pacote; printf "%s:%s:%s" "$pacote_ok" "$pacote_erro" "$pacote_chave"'
        valido = 'Ab9' * 21 + '0'
        for sha_json, esperado in [(None, 'true::'), ('', 'true::'), (valido, f'true::{valido.lower()}'),
                                   ('0' * 63, 'false:pacote_invalido:'), ('0' * 65, 'false:pacote_invalido:'),
                                   ('g' * 64, 'false:pacote_invalido:'), (0, 'false:pacote_invalido:')]:
            with self.subTest(sha=sha_json):
                self.pacote_json(True, datetime.now(timezone.utc), chave=sha_json)
                self.assertEqual(self.shell('backup', script), esperado)
        status = self.data / 'pacote.json'
        self.pacote_json(True, datetime.now(timezone.utc), chave=valido)
        texto = status.read_text()
        for invalido in (texto + '{}\n', texto.replace('"bytes":3', '"bytes":"3"'),
                         texto.replace('.tar.age', '.tar.gz'), texto.replace('Z",', 'X",'),
                         texto.replace('"erro":""', '"erro":"\\n"'), texto.rstrip() + '\0\n'):
            status.write_text(invalido)
            self.assertEqual(self.shell('backup', script), 'false:pacote_invalido:')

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

    def test_rodada_diaria_espera_pacote_do_dia_ate_20_minutos(self):
        status = self.data / 'pacote.json'
        inicio = datetime.fromisoformat(f'{DIA}T07:10:00+00:00')
        ontem = (inicio.date() - timedelta(days=1)).isoformat()
        for nome, dia, fim in [('ontem', ontem, inicio + timedelta(minutes=1)),
                               ('no-inicio', DIA, inicio),
                               ('novo', DIA, inicio + timedelta(minutes=2))]:
            self.pacote_json(True, fim, dia)
            status.rename(self.data / f'{nome}.json')
        script = self.script('backup') + f'''
        dia={DIA} passou=0
        date() {{
            if [ "$*" = +%s ]; then echo "$(({int(inicio.timestamp())} + 1200 + passou))";
            else command date "$@"; fi
        }}
        sleep() {{
            [ "$1" = 5 ] && [ "$passou" -lt 1200 ] || exit 1
            passou=$((passou + 5))
            case "$PUBLICAR:$passou" in
                sim:5) cp {self.data / 'no-inicio.json'} {status} ;;
                sim:10) cp {self.data / 'novo.json'} {status} ;;
            esac
        }}
        cp {self.data / 'ontem.json'} {status}
        esperar_pacote diária
        printf '%s:%s:%s' "$passou" "$pacote_data" "$pacote_fim"
        '''
        self.assertEqual(self.shell('backup', script, PUBLICAR='sim'), f'10:{DIA}:{int(inicio.timestamp()) + 120}')
        self.assertEqual(self.shell('backup', script, PUBLICAR='não'), f'1200:{ontem}:{int(inicio.timestamp()) + 60}')

    def test_compose_e_sigilo(self):
        self.assertEqual(yaml.safe_load((APP / 'umbrel-app.yml').read_text())['version'], '0.3.0')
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
        r = self.preparar_retencao()
        destinatario = self.data / 'chave/destinatario.txt'
        (self.data / 'chave/clube-backup.agekey').write_text(CHAVE_FICTICIA)
        (r.config / 'artefatos/debug.txt').write_text('somente local')
        (r.config / 'artefatos/front-incompleto.tar.gz.age.tmp').write_text('somente local')
        (r.remoto / 'diario/nao-e-pacote.tar.age').touch()
        conf = self.data / 'rclone.conf'
        conf_original = conf.read_bytes()
        conf.chmod(0o400)
        foto = r.origem / 'roost-uploads/foto'
        pasta = foto.parent / 'album'
        pasta.mkdir()
        (pasta / 'outra.jpg').write_bytes(b'foto original')
        antigo = self.data / 'logs/backup-2000-01-01.log'
        antigo.touch()
        datar(antigo, 31)

        status = self.rodar()
        self.assertTrue(status['ok'], status)
        self.assertEqual(status['buckets'], 1)
        self.assertGreater(status['bytes'], 0)
        self.assertEqual(status['pacote'], {'ok': True, 'data': r.dia(0), 'arquivo': r.arquivo})
        self.assertTrue(status['config_enviado'])
        self.assertEqual((r.remoto / 'diario' / r.arquivo).read_bytes(), b'abc')
        self.assertTrue((r.remoto / 'diario/nao-e-pacote.tar.age').exists())
        self.assertEqual({p.name for p in (r.remoto / 'artefatos').iterdir()}, set(r.atuais))
        self.assertEqual(list(r.dumps.iterdir()), [])
        self.assertFalse((r.destino / 'roost-uploads').exists())
        self.assertFalse(antigo.exists())

        self.assertEqual(self.chave_arquivos.stat().st_mode & 0o777, 0o400)
        chave_original = sha(self.chave_arquivos)
        inode = self.chave_arquivos.stat().st_ino
        brutos = list((r.destino / 'arquivos-cifrados').rglob('*'))
        self.assertTrue(brutos)
        self.assertTrue({'roost-uploads', 'album', 'foto', 'outra.jpg'}.isdisjoint(p.name for p in brutos))
        self.assertEqual(len([p for p in brutos if p.is_file()]), 3)
        self.assertFalse(any(p.read_bytes() in (b'f', b'foto original') for p in brutos if p.is_file()))
        restaurado = self.root / 'restaurado'
        self.rclone('copy', 'arquivoscifrados:roost-uploads', restaurado)
        self.assertEqual(sha(restaurado / 'foto'), sha(foto))
        self.assertEqual(sha(restaurado / 'album/outra.jpg'), sha(pasta / 'outra.jpg'))
        self.rclone('cryptcheck', 'minioclube:roost-uploads', 'arquivoscifrados:roost-uploads')
        self.assertEqual(self.rodar()['bytes'], 0)
        self.assertTrue(sha(self.chave_arquivos) == chave_original and self.chave_arquivos.stat().st_ino == inode)
        self.assertTrue(conf.read_bytes() == conf_original, 'configuração montada foi alterada')
        self.assertEqual(conf.stat().st_mode & 0o777, 0o400)

        foto.unlink()
        status = self.rodar(hora='04:30:10')
        self.assertTrue(status['ok'], status)
        self.assertEqual(self.rclone('lsf', '-R', '--files-only', 'arquivoscifrados:roost-uploads'), 'album/outra.jpg\n')
        self.assertEqual(self.rclone('cat', f'arquivoscifrados:removidos/{r.dia(0)}/043010/roost-uploads/foto'), 'f')

        leia_me = r.remoto / 'LEIA-ME.txt'
        for trecho in (PUBLICA, 'config/diario', 'config/artefatos', 'arquivos-cifrados', 'removidos/<dia>', 'status.json',
                       'age -d -i clube-backup.agekey clube-config-AAAA-MM-DD.tar.age | tar -x',
                       'age -d -i clube-backup.agekey front-XXXX.tar.gz.age | tar -xz',
                       'rclone copy arquivoscifrados:roost-uploads ./clube-in/roost-uploads',
                       'mkdir -p ./clube-in/roost-backups', 'docs/RESTAURAR-CLUBE.md',
                       'as fotos novas daquele dia esperam o próximo pacote',
                       'roost-backups, roost-uploads e removidos na raiz de Backup do clube',
                       'depois de um espelho cifrado com ok=true no status.json e de um teste de restauração'):
            self.assertIn(trecho, leia_me.read_text())
        self.conferir_sigilo(r)
        for tamanho in (1000, 1957, 4000):
            with self.subTest(tamanho_pq=tamanho):
                publica_pq = 'age1pq1' + 'a' * (tamanho - 7)
                destinatario.write_text(publica_pq + '\n')
                status = self.rodar()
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
                status = self.rodar()
                self.assertFalse(status['ok'])
                self.assertFalse(status['config_enviado'])
                self.assertEqual(status['erros'], ['config_destinatario', 'arquivos_aguardando_pacote'])
                self.assertEqual(leia_me.read_text(), ultimo_leia_me)
        destinatario.write_text(PUBLICA + '\n')

        (r.config / 'diario' / r.arquivo).unlink()
        status = self.rodar()
        self.assertFalse(status['config_enviado'])
        self.assertIn('pacote_arquivo_ausente', status['erros'])
        self.assertIn('arquivos_aguardando_pacote', status['erros'])
        self.assertEqual(status['buckets'], 0)

    @unittest.skipUnless(shutil.which('rclone'), 'requer rclone para testar dois remotes locais reais')
    def test_chave_arquivos_ausente_ou_invalida(self):
        r = self.preparar_retencao(com_chave=False)
        bruto = r.destino / 'arquivos-cifrados/pasta/objeto'
        bruto.parent.mkdir(parents=True)
        bruto.write_bytes(b'objeto ja cifrado')
        diarios = {f'clube-config-{r.dia(n)}.tar.age' for n in range(100, 108)}
        for nome in diarios:
            (r.remoto / 'diario' / nome).write_bytes(b'pacote velho')

        status = self.rodar()
        self.assertFalse(status['ok'])
        self.assertEqual(status['erros'], ['arquivos_chave_ausente'])
        self.assertEqual((status['buckets'], status['apagados']), (0, 0))
        self.assertTrue(status['config_enviado'])
        self.assertEqual((r.remoto / 'diario' / r.arquivo).read_bytes(), b'abc')
        self.assertEqual({p.name for p in (r.remoto / 'diario').iterdir()}, diarios | {r.arquivo})
        vistos = dict(l.split() for l in (self.data / 'artefatos-vistos.txt').read_text().splitlines())
        self.assertEqual(vistos, {nome: r.dia(0) for nome in r.atuais})
        self.assertFalse(self.chave_arquivos.exists())
        self.assertEqual([p for p in bruto.parents[1].rglob('*') if p.is_file()], [bruto])
        self.assertEqual(bruto.read_bytes(), b'objeto ja cifrado')

        bruto.unlink()
        rclone = shlex.quote(shutil.which('rclone'))
        self.stub('rclone', 'if [ "$3" = lsf ] && [ "$6" = "backupclube:Backup do clube/arquivos-cifrados" ]; '
                            f'then echo {shlex.quote(CHAVE_FICTICIA)} >&2; exit 1; fi\nexec {rclone} "$@"\n')
        status = self.rodar()
        self.assertEqual(status['erros'], ['arquivos_chave_lista'])
        self.assertTrue(status['config_enviado'])
        self.assertFalse(self.chave_arquivos.exists())
        (self.bin / 'rclone').unlink()

        self.assertEqual(self.rodar()['erros'], ['arquivos_aguardando_pacote'])
        self.registrar_pacote_com_chave()
        self.assertTrue(self.rodar()['ok'])
        removido = f'arquivoscifrados:removidos/{r.dia(100)}/043000/roost-uploads/foto'
        self.rclone('copyto', r.origem / 'roost-uploads/foto', removido)
        (r.config / 'diario' / r.arquivo).write_bytes(b'pacote atualizado')
        secao = self.chave_arquivos.read_text()
        self.chave_arquivos.unlink()
        for nome, invalida in [('seção', secao.replace('[arquivoscifrados]', '[outro]')),
                               ('tipo', secao.replace('type = crypt', 'type = alias')),
                               ('destino', secao.replace('Backup do clube/arquivos-cifrados', 'outra pasta')),
                               ('nomes', secao.replace('filename_encryption = standard', 'filename_encryption = off')),
                               ('senha', re.sub(r'(?m)^password = .*$', 'password = ', secao)),
                               ('salt', re.sub(r'(?m)^password2 = .*$', 'password2 = ', secao)),
                               ('NUL', secao.replace('crypt\n', 'crypt\0\n')),
                               ('extra', secao + '[outra-secao]\ntype = local\n')]:
            with self.subTest(nome=nome):
                self.chave_arquivos.write_text(invalida)
                (r.origem / 'roost-uploads/nova').write_bytes(b'outra foto')
                status = self.rodar()
                self.assertFalse(status['ok'])
                self.assertEqual(status['erros'], ['arquivos_chave_invalida', 'config_pacote_mantido'])
                self.assertEqual((status['buckets'], status['apagados']), (0, 0))
                self.assertFalse(status['config_enviado'])
                self.assertEqual((r.remoto / 'diario' / r.arquivo).read_bytes(), b'abc')
                self.assertTrue(self.chave_arquivos.read_text() == invalida)
        self.chave_arquivos.write_text(secao)
        self.assertEqual(self.rclone('lsf', 'arquivoscifrados:roost-uploads'), 'foto\n')
        self.assertEqual(self.rclone('cat', removido), 'f')
        self.conferir_sigilo(r)

    @unittest.skipUnless(shutil.which('rclone'), 'requer rclone para testar remotes locais reais')
    def test_confere_pacote_enviado_com_ignore_existing(self):
        r = self.preparar_retencao(com_chave=False)
        bruto = r.destino / 'arquivos-cifrados/pasta/objeto'
        bruto.parent.mkdir(parents=True)
        bruto.touch()
        pacote = r.remoto / 'diario' / r.arquivo
        for antes in (None, b'', b'abc', b'xyz'):
            with self.subTest(remoto=antes):
                pacote.unlink(missing_ok=True)
                if antes is not None:
                    pacote.write_bytes(antes)
                status = self.rodar()
                divergente = antes == b'xyz'  # Mesmo tamanho que o pacote local.
                self.assertEqual(status['erros'], ['arquivos_chave_ausente'] +
                                 (['config_pacote_mantido'] if divergente else []))
                self.assertEqual(status['config_enviado'], not divergente)
                self.assertEqual((status['buckets'], status['apagados']), (0, 0))
                self.assertEqual(pacote.read_bytes(), antes if divergente else b'abc')

        # Um copyto que não gravou o arquivo não pode passar pela segunda conferência.
        pacote.write_bytes(b'')
        rclone = shlex.quote(shutil.which('rclone'))
        self.stub('rclone', f'''
            if [ "$3" = copyto ] && [ "$5" = 'backupclube:Backup do clube/config/diario/{r.arquivo}' ]; then exit 0; fi
            exec {rclone} "$@"
        ''')
        status = self.rodar()
        self.assertEqual(status['erros'], ['arquivos_chave_ausente', 'config_copia'])
        self.assertFalse(status['config_enviado'])
        self.assertEqual(pacote.read_bytes(), b'')

    @unittest.skipUnless(shutil.which('rclone'), 'requer rclone para testar remotes locais reais')
    def test_confere_diario_antigo_com_ignore_existing(self):
        r = self.preparar_retencao(com_chave=False)
        bruto = r.destino / 'arquivos-cifrados/pasta/objeto'
        bruto.parent.mkdir(parents=True)
        bruto.touch()
        local = self.diario_local(r, r.dia(6), conteudo=b'pacote de seis dias')
        remoto = r.remoto / 'diario' / local.name
        remoto.touch()
        status = self.rodar()
        self.assertEqual(remoto.read_bytes(), local.read_bytes())
        self.assertTrue(status['config_enviado'], status)

        self.pacote_json(False, datetime.now(timezone.utc), r.dia(0))
        remoto.write_bytes(b'pacote remoto preservado')
        status = self.rodar()
        self.assertEqual(status['erros'], ['arquivos_chave_ausente', 'config_pacote_mantido', 'pacote_falhou'])
        self.assertFalse(status['config_enviado'])
        self.assertEqual(remoto.read_bytes(), b'pacote remoto preservado')

    @unittest.skipUnless(shutil.which('rclone'), 'requer rclone para testar remotes locais reais')
    def test_secao_crypt_duplicada_recusada(self):
        r = self.preparar_retencao()
        conf = self.data / 'rclone.conf'
        original = conf.read_text()
        for secao in ('[arquivoscifrados]', ' \t[ arquivoscifrados ]\t', '\ufeff[arquivoscifrados]'):
            with self.subTest(secao=secao):
                # BOM só é reconhecível no começo do arquivo.
                conf.write_text(f'{secao}\ntype = crypt\nno_data_encryption = true\n\n{original}')
                status = self.rodar()
                self.assertEqual(status['erros'], ['arquivos_secao_duplicada'])
                self.assertTrue(status['config_enviado'])
                self.assertEqual((status['buckets'], status['apagados']), (0, 0))
                self.assertFalse((r.destino / 'arquivos-cifrados').exists())

    @unittest.skipUnless(shutil.which('rclone'), 'requer rclone para testar remotes locais reais')
    def test_espelho_aguarda_pacote_do_dia_com_chave_enviado_na_rodada(self):
        r = self.preparar_retencao(com_chave=False)
        status = self.rodar()
        self.assertEqual(status['erros'], ['arquivos_aguardando_pacote'])
        self.assertEqual(status['buckets'], 0)
        self.assertTrue(status['config_enviado'])
        self.assertTrue(self.chave_arquivos.is_file())
        self.assertFalse((r.destino / 'arquivos-cifrados').exists())

        ontem = self.diario_local(r, r.dia(1), conteudo=b'antecessor').name
        for caso, dia, chave, ok in [('outro dia', r.dia(1), sha(self.chave_arquivos), True),
                                     ('outra chave', r.dia(0), '0' * 64, True),
                                     ('pacote falhou', r.dia(0), sha(self.chave_arquivos), False)]:
            with self.subTest(caso=caso):
                self.pacote_json(ok, datetime.now(timezone.utc), dia, chave)
                status = self.rodar()
                self.assertIn('arquivos_aguardando_pacote', status['erros'])
                self.assertEqual(status['buckets'], 0)
                self.assertTrue(status['config_enviado'])
                self.assertFalse((r.destino / 'arquivos-cifrados').exists())

        self.registrar_pacote_com_chave()
        (r.config / 'diario' / r.arquivo).write_bytes(b'novo pacote')
        rclone = shlex.quote(shutil.which('rclone'))
        self.stub('rclone', f'[ "$3" != copy ] || exit 1\nexec {rclone} "$@"\n')
        status = self.rodar()
        self.assertEqual(status['erros'], ['config_copia', 'arquivos_aguardando_pacote'])
        self.assertEqual(status['buckets'], 0)
        self.assertFalse(status['config_enviado'])
        self.assertFalse((r.destino / 'arquivos-cifrados').exists())

        local, remoto = (shlex.quote(str(p / 'diario' / r.arquivo)) for p in (r.config, r.remoto))
        lock = shlex.quote(str(self.data / '.pacote.lock'))
        self.stub('rclone', f'''
            case $3 in
                copy) exec 5>>{lock}; if flock -xn 5; then exit 1; fi; exec 5>&- ;;
                sync) cmp {local} {remoto} ;;
            esac
            exec {rclone} "$@"
        ''')
        status = self.rodar()
        self.assertTrue(status['ok'], status)
        self.assertEqual(status['buckets'], 1)
        self.assertEqual(self.rclone('cat', 'arquivoscifrados:roost-uploads/foto'), 'f')

    @unittest.skipUnless(shutil.which('rclone'), 'requer rclone para testar remotes locais reais')
    def test_sha_divergente_bloqueia_as_duas_retencoes(self):
        r = self.preparar_retencao()
        self.assertTrue(self.rodar()['ok'])
        diarios = [r.remoto / 'diario' / f'clube-config-{r.dia(n)}.tar.age' for n in range(100, 107)]
        for diario in diarios:
            diario.write_bytes(b'pacote velho')
        removido = f'arquivoscifrados:removidos/{r.dia(100)}/043000/roost-uploads/foto'
        self.rclone('copyto', r.origem / 'roost-uploads/foto', removido)
        self.pacote_json(True, datetime.now(timezone.utc), r.dia(0), '0' * 64)

        status = self.rodar()
        self.assertEqual(status['erros'], ['arquivos_aguardando_pacote'])
        self.assertTrue(status['config_enviado'])
        self.assertEqual((status['buckets'], status['apagados']), (0, 0))
        self.assertTrue(all(p.exists() for p in diarios))
        self.assertEqual(self.rclone('cat', removido), 'f')

        self.registrar_pacote_com_chave()
        self.assertEqual(self.rodar()['apagados'], 2)
        self.assertFalse(diarios[-1].exists())

    @unittest.skipUnless(shutil.which('rclone'), 'requer rclone para testar remotes locais reais')
    def test_sentinela_bloqueia_chave_divergente_ou_conteudo_incorreto(self):
        r = self.preparar_retencao()
        bruto = r.destino / 'arquivos-cifrados'
        rclone = shlex.quote(shutil.which('rclone'))
        self.stub('rclone', f'''
            if [ "$3" = copyto ] && [ "$5" = arquivoscifrados:sentinela.txt ]; then exit 1; fi
            exec {rclone} "$@"
        ''')
        self.assertEqual(self.rodar()['erros'], ['arquivos_chave_divergente'])
        self.assertFalse(bruto.exists())
        (self.bin / 'rclone').unlink()
        self.assertTrue(self.rodar()['ok'])
        sentinela = 'arquivoscifrados:sentinela.txt'
        esperado = 'backup-do-clube-arquivos-cifrados'
        self.assertEqual(self.rclone('cat', sentinela), esperado)
        foto = r.origem / 'roost-uploads/foto'
        self.rclone('copyto', foto, f'arquivoscifrados:removidos/{r.dia(100)}/040000/roost-uploads/velha')
        foto.write_bytes(b'foto nova que nao deve ser enviada')
        artefato = self.artefato_remoto(r, f'front-{"b" * 16}.tar.gz.age')
        leia_me = r.remoto / 'LEIA-ME.txt'
        artefato_atual = r.remoto / 'artefatos' / r.atuais[0]
        artefato_original = artefato_atual.read_bytes()
        datar(artefato_atual, 200)
        historico = self.data / 'artefatos-vistos.txt'
        historico.write_text(''.join(f'{nome} {r.dia(120)}\n' for nome in r.atuais))
        (r.config / 'artefatos' / artefato_atual.name).write_bytes(b'nao deve substituir o artefato bom')
        for n in range(100, 107):
            (r.remoto / 'diario' / f'clube-config-{r.dia(n)}.tar.age').write_bytes(b'pacote velho')
        (r.config / 'diario' / r.arquivo).write_bytes(b'nao deve substituir o pacote bom')
        publico_novo = 'age1' + 'b' * 58
        leia_me_original = leia_me.read_text()
        (self.data / 'chave/destinatario.txt').write_text(publico_novo + '\n')

        def verificar_bloqueio():
            self.hoje += timedelta(days=1)
            self.registrar_pacote_com_chave()
            novo_pacote = self.diario_local(r, r.dia(0), conteudo=b'pacote de dia novo').name
            diarios_antes = {p.name: p.read_bytes() for p in (r.remoto / 'diario').iterdir()}
            antes = {p.relative_to(bruto): sha(p) for p in bruto.rglob('*') if p.is_file()}
            status = self.rodar(hora='04:30:00')
            self.assertFalse(status['ok'])
            self.assertEqual(status['erros'], ['arquivos_chave_divergente', 'config_pacote_mantido'])
            self.assertFalse(status['config_enviado'])
            self.assertEqual((status['buckets'], status['apagados']), (0, 0))
            self.assertEqual({p.name: p.read_bytes() for p in (r.remoto / 'diario').iterdir()},
                             {**diarios_antes, novo_pacote: b'pacote de dia novo'})
            self.assertEqual(artefato_atual.read_bytes(), artefato_original)
            self.assertEqual(dict(l.split() for l in historico.read_text().splitlines()),
                             {nome: r.dia(0) for nome in r.atuais})
            self.assertEqual(leia_me.read_text(), leia_me_original)
            self.assertEqual({p.relative_to(bruto): sha(p) for p in bruto.rglob('*') if p.is_file()}, antes)
            self.assertTrue(artefato.is_file())

        original = self.root / 'chave-original'
        self.chave_arquivos.rename(original)
        self.gerar_chave_arquivos()
        self.assertNotEqual(sha(original), sha(self.chave_arquivos))
        verificar_bloqueio()  # SHA correto do pacote não prova que é a mesma chave do remoto.
        original.replace(self.chave_arquivos)
        self.stub('rclone', f'''
            if [ "$3" = cat ] && [ "$4" = {sentinela} ]; then exit 1; fi
            exec {rclone} "$@"
        ''')
        verificar_bloqueio()  # Falha de leitura com a chave e a sentinela intactas.
        (self.bin / 'rclone').unlink()
        invalida = self.root / 'sentinela-invalida'
        invalida.write_text(esperado + '\n')
        self.rclone('copyto', invalida, sentinela, '--ignore-times')
        verificar_bloqueio()
        self.rclone('deletefile', sentinela)
        verificar_bloqueio()  # Remoto com fotos, mas sem sentinela, não é uma estreia.

        # O front usado durante o bloqueio já não está no servidor, mas seu pacote fica.
        pacote_mantido = r.remoto / 'diario' / f'clube-config-{r.dia(0)}.tar.age'
        (r.config / 'artefatos' / artefato_atual.name).unlink()
        r.atuais[0] = f'front-{"c" * 16}.tar.gz.age'
        (r.config / 'artefatos' / r.atuais[0]).write_text(r.atuais[0])
        (self.data / 'artefatos-atuais.txt').write_text('\n'.join(r.atuais) + '\n')
        self.hoje += timedelta(days=1)
        self.registrar_pacote_com_chave()
        self.diario_local(r, r.dia(0), conteudo=b'pacote de dia novo')
        invalida.write_text(esperado)
        self.rclone('copyto', invalida, sentinela)
        status = self.rodar(hora='04:30:00')
        self.assertTrue(status['ok'], status)
        self.assertEqual(len(list((r.remoto / 'diario').iterdir())), 7)
        self.assertTrue(pacote_mantido.is_file())
        self.assertEqual(artefato_atual.read_bytes(), artefato_original)
        self.assertFalse(artefato.exists())

    @unittest.skipUnless(shutil.which('rclone'), 'requer rclone para testar remotes locais reais')
    def test_removidos_preservam_duas_versoes_no_mesmo_dia(self):
        r = self.preparar_retencao()
        origem = r.origem / 'roost-uploads'
        (origem / 'manter').touch()
        foto = origem / 'foto'
        for hora, conteudo in [('04:31:00', 'primeira'), ('04:32:00', 'segunda')]:
            foto.write_text(conteudo)
            self.assertTrue(self.rodar(hora=hora)['ok'])
            foto.unlink()
            self.assertTrue(self.rodar(hora=hora[:-2] + '10')['ok'])
        for hora, conteudo in [('043110', 'primeira'), ('043210', 'segunda')]:
            self.assertEqual(self.rclone('cat', f'arquivoscifrados:removidos/{r.dia(0)}/{hora}/roost-uploads/foto'),
                             conteudo)

    @unittest.skipUnless(shutil.which('rclone'), 'requer rclone para testar remotes locais reais')
    def test_minio_degradado_nao_libera_retencao_de_removidos(self):
        r = self.preparar_retencao()
        self.assertTrue(self.rodar()['ok'])
        uploads = r.origem / 'roost-uploads'
        velho = f'arquivoscifrados:removidos/{r.dia(100)}'
        arquivo = f'{velho}/040000/roost-uploads/foto'
        self.rclone('copyto', uploads / 'foto', arquivo)

        def espera_retencao_bloqueada(erro, buckets):
            status = self.rodar()
            self.assertIn(erro, status['erros'])
            self.assertEqual((status['buckets'], status['apagados']), (buckets, 0))
            self.assertEqual(self.rclone('cat', arquivo), 'f')
            self.conferir_sigilo(r)

        opcional = uploads.rename(r.origem / 'roost-uploads-teste')
        espera_retencao_bloqueada('bucket_ausente', 1)
        opcional.rename(uploads)
        rclone = shlex.quote(shutil.which('rclone'))
        for comando, erro in [('lsd', 'minio_lista'), ('sync', 'bucket_copia'), ('cryptcheck', 'bucket_conferencia')]:
            with self.subTest(comando=comando):
                self.stub('rclone', f'if [ "$3" = {comando} ]; then echo {shlex.quote(CHAVE_FICTICIA)} >&2; exit 1; fi\n'
                                    f'exec {rclone} "$@"\n')
                espera_retencao_bloqueada(erro, int(comando != 'lsd'))
        (self.bin / 'rclone').unlink()
        (uploads / 'foto').unlink()
        espera_retencao_bloqueada('bucket_origem_vazia', 1)
        (uploads / 'foto').write_bytes(b'f')
        status = self.rodar()
        self.assertTrue(status['ok'], status)
        self.assertEqual(status['apagados'], 1)

    @unittest.skipUnless(shutil.which('rclone'), 'requer rclone para gerar chave crypt')
    def test_publicacao_da_chave_nao_sobrescreve_outra_rodada(self):
        self.preparar_retencao()
        outra = self.chave_arquivos.rename(self.root / 'chave-da-outra-rodada')
        original = sha(outra)
        self.stub('ln', 'exit 1\n')
        self.assertEqual(self.rodar()['erros'], ['arquivos_chave_geracao'])
        self.assertFalse(self.chave_arquivos.exists())
        ln = shlex.quote(shutil.which('ln'))
        self.stub('ln', f'''
            for destino do :; done
            {ln} {shlex.quote(str(outra))} "$destino"
            exec {ln} "$@"
        ''')
        status = self.rodar()
        self.assertTrue(status['ok'], status)
        self.assertEqual(sha(self.chave_arquivos), original)
        self.assertEqual(self.chave_arquivos.stat().st_ino, outra.stat().st_ino)

    def preparar_retencao(self, com_chave=True):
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
        r.usos = self.data / 'saida/usos'
        r.usos.mkdir()
        r.atuais = [f'{nome}-{"a" * 16}.tar.gz.age' for nome in COMPONENTES]
        r.arquivo = self.diario_local(r, r.dia(0)).name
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
        self.pacote_json(True, datetime.now(timezone.utc), r.dia(0))
        if com_chave:
            self.gerar_chave_arquivos()
            self.registrar_pacote_com_chave()
        return r

    def diario_local(self, r, dia, usos=None, conteudo=b'abc'):
        base = f'clube-config-{dia}'
        (r.usos / f'{base}.txt').write_text('\n'.join(r.atuais if usos is None else usos) + '\n')
        pacote = r.config / 'diario' / f'{base}.tar.age'
        pacote.write_bytes(conteudo)
        return pacote

    def gerar_chave_arquivos(self):
        self.shell('backup', self.script('backup') + f'\ntmp={shlex.quote(str(self.data))}; gerar_chave_arquivos')

    def registrar_pacote_com_chave(self, dia=None):
        self.pacote_json(True, datetime.now(timezone.utc), dia or self.hoje.isoformat(), sha(self.chave_arquivos))

    def rodar(self, hora=None, agora=None):
        script = self.script('backup')
        if agora is not None:
            script += f'''
            date() {{
                case "$*" in
                    '+%FT%T%z') echo '{agora:%FT%T%z}' ;;
                    +%s) echo {int(agora.timestamp())} ;;
                    *) command date "$@" ;;
                esac
            }}
            '''
        elif hora:
            script += f'''
            date() {{
                if [ "$*" = '+%FT%T%z' ]; then echo '{self.hoje}T{hora}-0300'; else command date "$@"; fi
            }}
            '''
        self.assertEqual(self.shell('backup', script + '\nrodada teste'), '', 'saída inesperada da rodada')
        status = (self.data / 'ultimo.json').read_bytes()
        self.assertTrue((self.root / 'drive/Backup do clube/status.json').read_bytes() == status, 'status remoto difere')
        self.assertEqual(list(self.tmp.iterdir()), [])
        self.assertEqual(list(self.chave_arquivos.parent.glob('arquivos-crypt.conf.*')), [])
        return json.loads(status)

    def rclone(self, *args):
        conf = self.root / 'restaurar.conf'
        conf.touch(mode=0o600, exist_ok=True)
        conf.write_bytes((self.data / 'rclone.conf').read_bytes() + b'\n' + self.chave_arquivos.read_bytes())
        return subprocess.run(['rclone', '--config', conf, *args], text=True, capture_output=True,
                              check=True, timeout=30, env=self.env).stdout

    def conferir_sigilo(self, r):
        credenciais = re.findall(r'(?m)^password2? = (\S+)$', self.chave_arquivos.read_text())
        self.assertEqual(len(set(credenciais)), 2)
        for path in [*r.destino.rglob('*'), *self.data.glob('logs/*.log'), self.data / 'ultimo.json']:
            if path.is_file():
                conteudo = path.read_bytes()
                self.assertFalse(any(segredo.encode() in conteudo for segredo in [*credenciais, CHAVE_FICTICIA]),
                                 f'credencial exposta em {path.name}')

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
        # Dumps antigos no Drive ficam intocados mesmo com mais de 90 dias e mais de 7 arquivos.
        for n in (1, 2, 3, 95, 96, 97, 98, 120):
            (r.dumps / f'backup-{dia(n)}T06-30-00-000Z.sql.gz').write_bytes(b'd')
        dumps_antes = {p.name: sha(p) for p in r.dumps.iterdir()}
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
        # Removidos do crypt: só sai a pasta anterior ao corte. A pasta antiga em claro fica.
        primeiro = self.rodar()
        self.assertTrue(primeiro['ok'], primeiro)
        for n in (100, 90, 10):
            self.rclone('copyto', r.origem / 'roost-uploads/foto', f'arquivoscifrados:removidos/{dia(n)}/043000/roost-uploads/x')
        claro = r.destino / 'removidos' / dia(100) / 'roost-uploads/x'
        claro.parent.mkdir(parents=True)
        claro.write_text('manter')

        status = self.rodar()
        self.assertTrue(status['ok'], status)
        self.assertEqual({p.name for p in (r.remoto / 'diario').iterdir()}, esperados | {'nao-e-pacote.tar.age'})
        self.assertIn(r.arquivo, esperados)
        self.assertEqual(len(esperados), 7)
        self.assertEqual({p.name: sha(p) for p in r.dumps.iterdir()}, dumps_antes)
        self.assertEqual({p.name for p in (r.remoto / 'artefatos').iterdir()}, set(r.atuais) | {recente, anterior})
        self.assertEqual(set(self.rclone('lsf', '--dirs-only', 'arquivoscifrados:removidos').splitlines()),
                         {f'{dia(90)}/', f'{dia(10)}/'})
        self.assertEqual(claro.read_text(), 'manter')
        self.assertEqual(primeiro['apagados'], (len(diarios) - 7) + 2)
        self.assertEqual(status['apagados'], 1)
        self.assertEqual(self.rclone('cat', 'arquivoscifrados:sentinela.txt'), 'backup-do-clube-arquivos-cifrados')
        vistos = dict(l.split() for l in (self.data / 'artefatos-vistos.txt').read_text().splitlines())
        self.assertEqual(vistos, {**{n: dia(0) for n in r.atuais}, recente: dia(30)})
        self.assertEqual(json.loads(r.status_json.read_text())['ok'], True)

        # Sem lixeira do Drive: o rclone recebe --drive-use-trash=false em toda exclusão.
        script = SCRIPTS['backup']
        for comando in ('deletefile', 'purge', 'delete "$remote/config/artefatos"'):
            trecho = script.split(comando, 1)[1].split('>/dev/null', 1)[0]
            self.assertIn('--drive-use-trash=false', trecho, comando)

    @unittest.skipUnless(shutil.which('rclone'), 'requer rclone para testar dois remotes locais reais')
    def test_retencao_preserva_artefato_quando_leia_me_falha(self):
        self.verificar_retencao_apos_falha_config(parcial=False)

    @unittest.skipUnless(shutil.which('rclone'), 'requer rclone para testar dois remotes locais reais')
    def test_retencao_preserva_artefato_quando_copia_config_falha_parcialmente(self):
        self.verificar_retencao_apos_falha_config(parcial=True)

    def verificar_retencao_apos_falha_config(self, parcial):
        r = self.preparar_retencao()
        nome = r.atuais[0]
        local = r.config / 'artefatos' / nome
        remoto = r.remoto / 'artefatos' / nome
        datar(local, 200)
        descartavel = self.artefato_remoto(r, f'front-{"b" * 16}.tar.gz.age')
        historico = self.data / 'artefatos-vistos.txt'
        historico.write_text(f'{nome} {r.dia(120)}\n')
        rclone = shlex.quote(shutil.which('rclone'))
        stub = self.stub('rclone', f'''
            if [ {int(parcial)} = 1 ] && [ "$3" = copy ] && [ "$5" = 'backupclube:Backup do clube/config' ]; then
                {rclone} "$1" "$2" copy "$4" "$5" --include '/diario/{r.arquivo}' --include '/artefatos/{nome}' || exit 2
                exit 1
            fi
            if [ "$3" = copyto ] && [ "$5" = 'backupclube:Backup do clube/config/LEIA-ME.txt' ]; then exit 1; fi
            exec {rclone} "$@"
        ''')
        status = self.rodar()
        self.assertFalse(status['config_enviado'])
        self.assertEqual(status['erros'], ['config_copia' if parcial else 'config_leia_me', 'arquivos_aguardando_pacote'])
        self.assertEqual((status['buckets'], status['apagados']), (0, 0))
        self.assertTrue((r.remoto / 'diario' / r.arquivo).is_file())
        self.assertTrue(remoto.is_file())
        if parcial:
            self.assertFalse((r.remoto / 'artefatos' / r.atuais[-1]).exists())
        self.assertCountEqual(historico.read_text().splitlines(), [f'{n} {r.dia(0)}' for n in r.atuais])
        self.assertTrue(descartavel.is_file())

        stub.unlink()
        local.unlink()
        r.atuais[0] = f'front-{"c" * 16}.tar.gz.age'
        (r.config / 'artefatos' / r.atuais[0]).write_text(r.atuais[0])
        (self.data / 'artefatos-atuais.txt').write_text('\n'.join(r.atuais) + '\n')
        self.hoje += timedelta(days=1)
        self.registrar_pacote_com_chave()
        self.diario_local(r, r.dia(0), conteudo=b'pacote de dia novo')
        status = self.rodar(hora='04:30:00')
        self.assertTrue(status['ok'], status)
        self.assertTrue((r.remoto / 'diario' / r.arquivo).is_file())
        self.assertTrue(remoto.is_file())
        self.assertFalse(descartavel.exists())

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
        velhos = [dia(n) for n in range(100, 107)]
        for d in velhos:
            (r.remoto / 'diario' / f'clube-config-{d}.tar.age').write_bytes(b'x')
        usado = f'backend-{"c" * 16}.tar.gz.age'
        self.artefato_remoto(r, usado)
        (self.data / 'artefatos-vistos.txt').write_text(f'{recente} {dia(0)}\n{usado} {dia(104)}\n')
        status = self.rodar()
        self.assertTrue(status['ok'], status)
        self.assertEqual(status['apagados'], 1)
        self.assertEqual({p.name for p in (r.remoto / 'diario').iterdir()},
                         {r.arquivo} | {f'clube-config-{d}.tar.age' for d in velhos[:6]})
        self.assertTrue((r.remoto / 'artefatos' / usado).exists())

        # Origem vazia com Drive cheio: não espelha, avisa e não move nada para removidos.
        (r.origem / 'roost-uploads/foto').unlink()
        status = self.rodar()
        self.assertIn('bucket_origem_vazia', status['erros'])
        self.assertEqual(self.rclone('cat', 'arquivoscifrados:roost-uploads/foto'), 'f')

    def preparar_pacote(self, dia=DIA):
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
            +%F) echo {dia} ;;
            -u*) echo {dia}T07:11:00Z ;;
            *) echo {dia}T04:10:00-0300 ;;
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
        return script, age, minio, leituras

    def rodar_pacote(self, script, **env):
        self.shell('pacote', script + '\nrodada teste', **env)
        self.assertEqual(list(self.tmp.iterdir()), [])
        self.assertEqual(list(self.data.glob('.pacote.??????')), [])
        return json.loads((self.data / 'pacote.json').read_text())

    def test_pacote_tar_manifesto_rotacao_cache_e_limpeza(self):
        script, age, minio, leituras = self.preparar_pacote()
        clube_data = self.clube / 'data'
        diario = self.data / 'saida/config/diario'
        diario.mkdir(parents=True)
        usos = self.data / 'saida/usos'
        usos.mkdir()
        for dia in range(1, 9):
            base_antiga = f'clube-config-2026-12-{dia:02d}'
            (diario / f'{base_antiga}.tar.age').touch()
            (usos / f'{base_antiga}.txt').write_text(''.join(f'{nome}-{"0" * 16}.tar.gz.age\n' for nome in COMPONENTES))
        antigo = self.data / 'logs/pacote-2000-01-01.log'
        antigo.touch()
        datar(antigo, 31)

        def rodada(**env):
            return self.rodar_pacote(script, **env)

        status = rodada()
        self.assertTrue(status['ok'], status)
        self.assertEqual(status['tabelas_com_dados'], 1)
        self.assertEqual(status['chave_arquivos'], '')
        self.assertEqual(len(list(diario.iterdir())), 7)
        self.assertFalse(antigo.exists())
        self.assertFalse((diario / 'clube-config-2026-12-02.tar.age').exists())
        self.assertEqual({p.name for p in usos.iterdir()}, {p.name.removesuffix('.tar.age') + '.txt' for p in diario.iterdir()})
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
        atuais = self.data / 'artefatos-atuais.txt'
        uso = usos / f'clube-config-{DIA}.txt'
        self.assertEqual(uso.read_bytes(), atuais.read_bytes())
        listado = atuais.read_text().splitlines()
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
        credencial_ficticia = 'OBSCURED-FICTICIO-NAO-PROPAGAR'
        chave_crypt = ('[arquivoscifrados]\n'
                      'type = crypt\n'
                      'remote = backupclube:Backup do clube/arquivos-cifrados\n'
                      'filename_encryption = standard\n'
                      'directory_name_encryption = true\n'
                      f'password = {credencial_ficticia}\npassword2 = {credencial_ficticia}2\n').encode()
        self.chave_arquivos.write_bytes(chave_crypt)
        self.chave_arquivos.chmod(0o400)
        status = rodada()
        self.assertTrue(status['ok'], status)
        with tarfile.open(tar_path) as tar:
            membro = tar.getmember(base + 'chave/arquivos-crypt.conf')
            self.assertEqual(membro.mode & 0o777, 0o400)
            copia_chave = tar.extractfile(membro).read()
            self.assertTrue(copia_chave == chave_crypt)
            self.assertEqual(status['chave_arquivos'], hashlib.sha256(copia_chave).hexdigest())
            manifesto = tar.extractfile(base + 'MANIFEST.sha256').read().decode()
            self.assertIn(f'{hashlib.sha256(chave_crypt).hexdigest()}  ./chave/arquivos-crypt.conf', manifesto.splitlines())
            leia_me = tar.extractfile(base + 'LEIA-ME.txt').read().decode()
            self.assertTrue('chave/arquivos-crypt.conf: seção rclone crypt' in leia_me)
            self.assertFalse(credencial_ficticia in leia_me)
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
            self.assertFalse(any(segredo in arquivo.read_text() for segredo in
                                 (SENHA_FICTICIA, CHAVE_FICTICIA, credencial_ficticia)))

        # A promoção do .age e a escrita do estado usam o mesmo lock da cópia.
        # Se a escrita falhar, não deixe o estado anterior atestar o novo pacote.
        mv = shlex.quote(shutil.which('mv'))
        lock = shlex.quote(str(self.data / '.pacote.lock'))
        self.stub('mv', f'''
            for destino do :; done
            case $destino in
                */usos/*.txt|*/diario/*.tar.age)
                    exec 5>>{lock}; if flock -sn 5; then exit 1; fi; exec 5>&- ;;
            esac
            case $destino in
                */diario/*.tar.age)
                    grep -q '^front-' {uso} && ! cmp -s {uso} {atuais} || exit 1
                    [ "${{FALHAR_PUBLICACAO:-0}}" = 0 ] || exit 1 ;;
                */pacote.json) exit 1 ;;
            esac
            exec {mv} "$@"
        ''')
        antes = sha(tar_path)
        (clube_data / 'front/assets/index-um.js').write_text('front novo')
        self.shell('pacote', script + '\nrodada teste', FALHAR_PUBLICACAO='1')
        self.assertEqual(sha(tar_path), antes)
        marcador = uso.with_suffix('.incompleto')
        self.assertTrue(marcador.is_file())
        self.shell('pacote', script + '\nrodada teste')
        self.assertNotEqual(sha(tar_path), antes)
        self.assertEqual(uso.read_bytes(), atuais.read_bytes())
        self.assertFalse(marcador.exists())
        self.assertFalse((self.data / 'pacote.json').exists())

    @unittest.skipUnless(shutil.which('rclone'), 'requer rclone para testar dois remotes locais reais')
    def test_retencao_de_artefato_usado_so_por_pacote_atrasado(self):
        r = self.preparar_retencao()
        pacote_original = r.config / 'diario' / r.arquivo
        pacote_original.unlink()
        (r.usos / (pacote_original.name.removesuffix('.tar.age') + '.txt')).unlink()
        self.hoje -= timedelta(days=100)
        historico = self.data / 'artefatos-vistos.txt'
        front_a = f'front-{"b" * 16}.tar.gz.age'
        frente = self.artefato_remoto(r, front_a, dias=400)
        frente_local = r.config / 'artefatos' / front_a
        shutil.copy2(frente, frente_local)
        historico.write_text(f'{front_a} {r.dia(89)}\n{r.atuais[1]} {r.dia(-1)}\n')
        atrasado = self.diario_local(r, r.dia(2), [front_a, *r.atuais[1:]], b'pacote de D-2')
        anterior = self.diario_local(r, r.dia(1), conteudo=b'pacote de D-1')
        self.diario_local(r, r.dia(0))
        atrasado_remoto, anterior_remoto = (r.remoto / 'diario' / p.name for p in (atrasado, anterior))

        def enviar():
            agora = datetime.combine(self.hoje, datetime.min.time(), ZoneInfo('America/Sao_Paulo')) + timedelta(hours=4, minutes=30)
            self.pacote_json(True, agora.astimezone(timezone.utc), r.dia(0), sha(self.chave_arquivos))
            status = self.rodar(agora=agora)
            self.assertTrue(status['ok'], status)

        enviar()
        dia_envio = r.dia(0)
        vistos = dict(l.split() for l in historico.read_text().splitlines())
        self.assertEqual(vistos[front_a], dia_envio)
        self.assertEqual(vistos[r.atuais[1]], r.dia(-1))  # max com a data já registrada
        self.assertEqual(atrasado_remoto.read_bytes(), b'pacote de D-2')
        self.assertEqual(anterior_remoto.read_bytes(), b'pacote de D-1')
        self.assertFalse((r.destino / 'usos').exists())
        self.assertFalse((r.remoto / 'usos').exists())

        # Rotação local: D-2 já só existe no Drive. Seu registro antigo teria mais de 90 dias.
        for pacote in (atrasado, anterior):
            pacote.unlink()
            (r.usos / (pacote.name.removesuffix('.tar.age') + '.txt')).unlink()
        frente_local.unlink()
        for _ in range(6):
            self.hoje += timedelta(days=1)
            self.diario_local(r, r.dia(0))
        enviar()
        self.assertTrue(atrasado_remoto.exists())
        self.assertTrue(frente.exists())
        self.assertIn(f'{front_a} {dia_envio}', historico.read_text().splitlines())

        self.hoje += timedelta(days=89)
        self.diario_local(r, r.dia(0))
        enviar()
        self.assertFalse(atrasado_remoto.exists())
        self.assertFalse(frente.exists())

    @unittest.skipUnless(shutil.which('rclone'), 'requer rclone para testar dois remotes locais reais')
    def test_pacote_falhou_mas_registra_pacotes_locais_enviados(self):
        r = self.preparar_retencao()
        front = f'front-{"b" * 16}.tar.gz.age'
        (r.config / 'artefatos' / front).write_text('front anterior')
        anterior = self.diario_local(r, r.dia(1), [front, *r.atuais[1:]])
        (self.data / 'artefatos-atuais.txt').unlink()
        self.pacote_json(False, datetime.now(timezone.utc), r.dia(0))
        status = self.rodar()
        self.assertEqual(status['erros'], ['arquivos_aguardando_pacote', 'pacote_falhou'])
        self.assertTrue(status['config_enviado'])
        self.assertEqual(status['apagados'], 0)
        self.assertTrue((r.remoto / 'diario' / anterior.name).is_file())
        self.assertTrue((r.remoto / 'artefatos' / front).is_file())
        self.assertIn(f'{front} {r.dia(0)}', (self.data / 'artefatos-vistos.txt').read_text().splitlines())

    @unittest.skipUnless(shutil.which('rclone'), 'requer rclone para testar dois remotes locais reais')
    def test_lista_de_uso_invalida_bloqueia_exclusao_de_artefatos(self):
        r = self.preparar_retencao()
        antigo = self.artefato_remoto(r, f'front-{"b" * 16}.tar.gz.age')
        (self.data / 'artefatos-vistos.txt').write_text(f'{antigo.name} {r.dia(120)}\n')
        base = f'clube-config-{r.dia(1)}'
        self.diario_local(r, r.dia(1))
        uso = r.usos / f'{base}.txt'
        front = antigo.name
        for linhas in ([front, *r.atuais], [front, *r.atuais[1:3]], [front, *r.atuais[1:3], front],
                       [front, *r.atuais[1:3], 'minio-g' + 'a' * 15 + '.tar.gz.age'],
                       [front, *r.atuais[1:3], r.atuais[3] + '\0'], [front, *r.atuais[1:], '']):
            with self.subTest(linhas=linhas):
                uso.write_text('\n'.join(linhas) + '\n')
                status = self.rodar()
                self.assertEqual(status['erros'], ['retencao_lista'])
                self.assertTrue(status['config_enviado'])
                self.assertEqual(status['apagados'], 0)
                self.assertTrue(antigo.exists())
                self.assertIn(f'{front} {r.dia(0)}', (self.data / 'artefatos-vistos.txt').read_text().splitlines())

    @unittest.skipUnless(shutil.which('rclone'), 'requer rclone para testar dois remotes locais reais')
    def test_diario_legado_protege_artefatos_mesmo_apos_rotacao_local(self):
        r = self.preparar_retencao()
        remoto = self.artefato_remoto(r, f'front-{"b" * 16}.tar.gz.age')
        local = r.config / 'artefatos' / f'backend-{"c" * 16}.tar.gz.age'
        local.write_bytes(b'artefato local')
        datar(local, 200)
        self.artefato_remoto(r, f'minio-{"b" * 17}.tar.gz.age')
        (r.config / 'artefatos' / f'outro-{"c" * 16}.tar.gz.age').touch()
        historico = self.data / 'artefatos-vistos.txt'
        historico.write_text(f'{remoto.name} {r.dia(120)}\n')
        legado = r.config / 'diario' / f'clube-config-{r.dia(1)}.tar.age'
        legado.write_bytes(b'pacote legado')
        pacote = self.diario_local(r, r.dia(2), [remoto.name, *r.atuais[1:]])
        marcador = r.usos / (pacote.name.removesuffix('.tar.age') + '.incompleto')
        marcador.touch()
        diarios = [r.remoto / 'diario' / f'clube-config-{r.dia(n)}.tar.age' for n in range(100, 107)]
        for diario in diarios:
            diario.write_bytes(b'pacote remoto velho')

        status = self.rodar()
        self.assertTrue(status['ok'], status)
        self.assertTrue(status['config_enviado'])
        self.assertEqual((status['buckets'], status['apagados']), (1, 3))
        self.assertTrue(remoto.exists())
        self.assertFalse(diarios[-1].exists())
        legado_remoto = r.remoto / 'diario' / legado.name
        self.assertTrue(legado_remoto.exists())
        self.assertEqual(self.rclone('cat', 'arquivoscifrados:roost-uploads/foto'), 'f')
        vistos = dict(l.split() for l in historico.read_text().splitlines())
        self.assertEqual(vistos, {nome: r.dia(0) for nome in (*r.atuais, remoto.name, local.name)})
        log = (self.data / 'logs' / f'backup-{r.dia(0)}.log').read_text()
        self.assertEqual(log.count('retenção de artefatos suspensa'), 1)

        registro = self.data / 'legados.txt'
        self.assertCountEqual(registro.read_text().splitlines(), [r.dia(1), r.dia(2)])
        legado.unlink()
        pacote.unlink()
        local.unlink()
        local_enviado = r.remoto / 'artefatos' / local.name

        def enviar():
            agora = datetime.fromisoformat(f'{r.dia(0)}T04:30:00-03:00')
            self.pacote_json(True, agora.astimezone(timezone.utc), r.dia(0), sha(self.chave_arquivos))
            status = self.rodar(agora=agora)
            self.assertTrue(status['ok'], status)

        for _ in range(6):
            self.hoje += timedelta(days=1)
            self.diario_local(r, r.dia(0))
        enviar()
        self.assertTrue(legado_remoto.exists())
        self.assertTrue(remoto.exists())
        self.assertTrue(local_enviado.exists())

        for dias in (84, 1):
            self.hoje += timedelta(days=dias)
            self.diario_local(r, r.dia(0))
            enviar()
            self.assertFalse(legado_remoto.exists())
            self.assertTrue(remoto.exists())
            self.assertTrue(local_enviado.exists())
        self.assertEqual(registro.read_text(), '')

        self.hoje += timedelta(days=91)
        for n in range(7):
            self.diario_local(r, r.dia(n))
        enviar()
        self.assertFalse(remoto.exists())
        self.assertFalse(local_enviado.exists())

    @unittest.skipUnless(shutil.which('rclone'), 'requer rclone para testar remotes locais reais')
    def test_legado_continua_protegido_quando_ultima_listagem_local_falha(self):
        r = self.preparar_retencao()
        artefato = self.artefato_remoto(r, f'front-{"b" * 16}.tar.gz.age')
        historico = self.data / 'artefatos-vistos.txt'
        historico.write_text(f'{artefato.name} {r.dia(120)}\n')
        dia_legado = r.dia(6)
        legado = r.config / 'diario' / f'clube-config-{dia_legado}.tar.age'
        legado.write_bytes(b'pacote legado')
        rclone = shlex.quote(shutil.which('rclone'))
        stub = self.stub('rclone', f'''
            if [ "$3:${{4-}}" = 'lsf:backupclube:Backup do clube/config/artefatos' ]; then exit 1; fi
            exec {rclone} "$@"
        ''')
        status = self.rodar()
        self.assertEqual(status['erros'], ['retencao_lista'])
        self.assertEqual(status['apagados'], 0)
        registro = self.data / 'legados.txt'
        persistido = registro.read_text() if registro.exists() else None
        self.assertTrue((r.remoto / 'diario' / legado.name).exists())

        legado.unlink()  # Saiu da janela de sete dias no servidor.
        self.hoje += timedelta(days=1)
        self.diario_local(r, r.dia(0))
        self.registrar_pacote_com_chave()
        stub.unlink()
        status = self.rodar(hora='04:30:00')
        self.assertTrue(status['ok'], status)
        self.assertTrue(artefato.exists())
        self.assertTrue((r.remoto / 'diario' / legado.name).exists())
        self.assertEqual(persistido, dia_legado + '\n')
        self.assertEqual(registro.read_text(), persistido)
        self.assertIn(f'{artefato.name} {r.dia(0)}', historico.read_text().splitlines())

    @unittest.skipUnless(shutil.which('rclone'), 'requer rclone para testar remotes locais reais')
    def test_diario_legado_falha_ao_listar_artefatos_no_drive(self):
        r = self.preparar_retencao()
        antigo = self.artefato_remoto(r, f'front-{"b" * 16}.tar.gz.age')
        historico = self.data / 'artefatos-vistos.txt'
        antes = f'{antigo.name} {r.dia(120)}\n'
        historico.write_text(antes)
        (r.config / 'diario' / f'clube-config-{r.dia(1)}.tar.age').touch()
        rclone = shlex.quote(shutil.which('rclone'))
        self.stub('rclone', f'''
            case "$3:${{4-}}" in
                'lsf:backupclube:Backup do clube/config/artefatos') echo {CHAVE_FICTICIA} >&2; exit 1 ;;
                'delete:backupclube:Backup do clube/config/artefatos') touch {self.root / 'tentou-excluir'}; exit 1 ;;
            esac
            exec {rclone} "$@"
        ''')
        status = self.rodar()
        self.assertEqual(status['erros'], ['retencao_lista'])
        self.assertTrue(status['config_enviado'])
        self.assertEqual(status['apagados'], 0)
        self.assertFalse((self.root / 'tentou-excluir').exists())
        self.assertTrue(antigo.exists())
        self.assertEqual(historico.read_text(), antes)
        self.conferir_sigilo(r)

    def test_rotacao_local_preserva_usos_dos_diarios_retidos(self):
        r = self.preparar_retencao(com_chave=False)
        protegido, anterior, descartavel = [r.config / 'artefatos' / f'front-{n * 16}.tar.gz.age' for n in 'bcd']
        for caminho in (protegido, anterior, descartavel):
            caminho.write_bytes(b'artefato')
        atual = self.data / 'artefatos-atuais.txt'
        atual.write_text('\n'.join([anterior.name, *r.atuais[1:]]) + '\n')
        (self.tmp / 'artefatos-atuais.txt').write_text('\n'.join(r.atuais) + '\n')
        for n in range(1, 6):
            self.diario_local(r, r.dia(n))
        pacote = self.diario_local(r, r.dia(6), [protegido.name, *r.atuais[1:]])
        uso = r.usos / (pacote.name.removesuffix('.tar.age') + '.txt')
        script = self.script('pacote') + '\ntmp="$TMPDIR"; pendente="$tmp"; rotacionar'

        self.shell('pacote', script)
        self.assertTrue(anterior.exists())
        self.assertTrue(protegido.exists())
        self.assertFalse(descartavel.exists())
        self.assertTrue(pacote.exists())
        self.assertTrue(uso.exists())

        self.diario_local(r, r.dia(-1))
        self.shell('pacote', script)
        self.assertTrue(anterior.exists())
        self.assertFalse(protegido.exists())
        self.assertFalse(pacote.exists())
        self.assertFalse(uso.exists())

    def test_rotacao_local_nao_apaga_artefatos_com_lista_nao_confiavel(self):
        r = self.preparar_retencao(com_chave=False)
        protegido, anterior, outro = [r.config / 'artefatos' / f'front-{n * 16}.tar.gz.age' for n in 'bcd']
        (self.data / 'artefatos-atuais.txt').write_text('\n'.join([anterior.name, *r.atuais[1:]]) + '\n')
        (self.tmp / 'artefatos-atuais.txt').write_text('\n'.join(r.atuais) + '\n')
        nomes = [protegido.name, *r.atuais[1:]]
        self.diario_local(r, r.dia(1), nomes)
        uso = r.usos / f'clube-config-{r.dia(1)}.txt'
        marcador = uso.with_suffix('.incompleto')
        valida = uso.read_text()
        for caso, lista in [('ausente', None), ('vazia', ''), ('truncada', '\n'.join(nomes[:3]) + '\n'),
                            ('repetida', '\n'.join([*nomes[:3], nomes[0]]) + '\n'),
                            ('hex inválido', valida.replace('minio-a', 'minio-g')),
                            ('NUL no fim da linha', valida.replace('.age\n', '.age\0\n', 1)),
                            ('linha extra', valida + '\n'), ('marcador', valida)]:
            with self.subTest(caso=caso):
                for artefato in (protegido, anterior, outro):
                    artefato.write_bytes(b'artefato')
                if lista is None:
                    uso.unlink()
                else:
                    uso.write_text(lista)
                if caso == 'marcador':
                    marcador.touch()
                self.shell('pacote', self.script('pacote') + '\ntmp="$TMPDIR"; pendente="$tmp"; rotacionar')
                self.assertTrue(all(p.exists() for p in (protegido, anterior, outro)))

    @unittest.skipUnless(shutil.which('rclone'), 'requer rclone para testar o envio do pacote')
    def test_pacote_sem_chave_preserva_pacote_do_dia_com_chave_no_local_e_no_drive(self):
        r = self.preparar_retencao()
        script, _, _, _ = self.preparar_pacote(r.dia(0))
        date_stub = (self.bin / 'date').rename(self.root / 'data-pacote')
        script += f'\ndate() {{ {shlex.quote(str(date_stub))} "$@"; }}\n'
        agora = datetime.fromisoformat(f'{r.dia(0)}T04:30:00-03:00')
        local = r.config / 'diario' / r.arquivo
        remoto = r.remoto / 'diario' / r.arquivo
        status = self.rodar_pacote(script)
        self.assertTrue(status['ok'], status)
        self.assertEqual(status['chave_arquivos'], sha(self.chave_arquivos))
        original = sha(local)
        self.assertTrue(self.rodar(agora=agora)['ok'])
        self.assertEqual(sha(remoto), original)

        chave = self.chave_arquivos.rename(self.root / 'chave-original')
        self.chave_arquivos.mkdir()
        estado = self.data / 'pacote.json'
        estado_original = estado.read_text()
        for caso, anterior in [('com chave', estado_original), ('ausente', None),
                               ('inválido', estado_original + '{}\n'),
                               ('sem campo de chave', estado_original.split(',"chave_arquivos"')[0] + '}\n'),
                               ('outro dia', estado_original.replace(r.dia(0), r.dia(1))),
                               ('outro arquivo', estado_original.replace(r.arquivo, f'clube-config-{r.dia(1)}.tar.age')),
                               ('falhou', estado_original.replace('"ok":true', '"ok":false'))]:
            with self.subTest(caso=caso):
                if anterior is None:
                    estado.unlink()
                else:
                    estado.write_text(anterior)
                status = self.rodar_pacote(script)
                if caso == 'com chave':
                    # A chave volta antes do backup: a cópia usa --checksum, sem --ignore-existing.
                    self.chave_arquivos.rmdir()
                    chave.rename(self.chave_arquivos)
                    backup = self.rodar(agora=agora)
                    self.chave_arquivos.rename(chave)
                    self.chave_arquivos.mkdir()
                    self.assertTrue(backup['config_enviado'], backup)
                    self.assertEqual(sha(remoto), original)
                    self.assertEqual(backup['erros'], ['arquivos_aguardando_pacote', 'pacote_falhou'])
                self.assertEqual(sha(local), original)
                self.assertEqual((status['ok'], status['erro']), (False, 'pacote_sem_chave_mantido'))

    @unittest.skipUnless(shutil.which('rclone'), 'requer rclone para testar o envio do pacote')
    def test_pacote_sem_chave_de_fotos_quando_copia_ou_sha_falha(self):
        r = self.preparar_retencao(com_chave=False)
        script, _, _, _ = self.preparar_pacote(r.dia(0))
        agora = datetime.fromisoformat(f'{r.dia(0)}T04:30:00-03:00')
        tar_path = r.config / 'diario' / r.arquivo
        tar_path.unlink()
        for caso in ('cp', 'sha', 'diretório'):
            with self.subTest(caso=caso):
                if caso == 'diretório':
                    self.chave_arquivos.mkdir()
                else:
                    self.chave_arquivos.write_bytes(b'chave ficticia')
                if caso == 'cp':
                    cp = shlex.quote(shutil.which('cp'))
                    self.stub('cp', f'''
                        case "$1" in */arquivos-crypt.conf) printf parcial > "$2"; exit 1 ;; esac
                        exec {cp} "$@"
                    ''')
                elif caso == 'sha':
                    sha_real = shlex.quote(shutil.which('sha256sum'))
                    self.stub('sha256sum', f'''
                        case "$1" in */chave/arquivos-crypt.conf) exit 1 ;; esac
                        exec {sha_real} "$@"
                    ''')
                status = self.rodar_pacote(script)
                self.assertTrue(status['ok'], status)
                self.assertEqual(status['chave_arquivos'], '')
                with tarfile.open(tar_path) as tar:
                    base = f'clube-config-{r.dia(0)}/'
                    self.assertIn(base + 'db/postgres.dump', tar.getnames())
                    self.assertFalse(any(n.startswith(base + 'chave') for n in tar.getnames()))
                    self.assertNotIn(b'./chave/', tar.extractfile(base + 'MANIFEST.sha256').read())
                if caso != 'diretório':
                    self.chave_arquivos.unlink()
                    (self.bin / ('cp' if caso == 'cp' else 'sha256sum')).unlink()

        (self.bin / 'date').unlink()
        backup = self.rodar(agora=agora)
        self.assertEqual(backup['erros'], ['arquivos_chave_invalida'])
        self.assertTrue(backup['pacote']['ok'])
        self.assertTrue(backup['config_enviado'])
        self.assertEqual(backup['buckets'], 0)
        self.assertFalse((r.destino / 'arquivos-cifrados').exists())
        self.assertEqual(sha(r.remoto / 'diario' / r.arquivo), sha(tar_path))


if __name__ == '__main__':
    unittest.main()
