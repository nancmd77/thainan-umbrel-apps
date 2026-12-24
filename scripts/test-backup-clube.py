"""Teste isolado: requer PyYAML e rclone no PATH; usa dois remotes locais."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml


COMPOSE = Path(__file__).resolve().parents[1] / 'thainan-backup-clube/docker-compose.yml'
SERVICE = yaml.safe_load(COMPOSE.read_text())['services']['backup']
RODADA, AGENDA = SERVICE['command'][0].replace('$$', '$').split('\nset -- ', 1)


class BackupClubeTest(unittest.TestCase):
    def test_agenda(self):
        relogio = '''
        passo=0
        date() {
            case "$passo" in
                0) echo '2026-12-24 0427 1000' ;;
                1) echo '2026-12-24 0429 1119' ;;
                2) echo '2026-12-24 0429 1120' ;;
                3) echo '2026-12-24 0430 1180' ;;
                4) echo '2026-12-24 0431 1240' ;;
                5) echo '2026-12-25 0430 87580' ;;
                *) echo '2026-12-25 0431 87640' ;;
            esac
        }
        rodada() { printf '%s %s\\n' "$1" "$(date)"; }
        sleep() { passo=$((passo + 1)); [ "$passo" -lt 7 ] || exit 0; }
        '''
        saida = subprocess.check_output([*SERVICE['entrypoint'], relogio + '\nset -- ' + AGENDA], text=True)
        self.assertEqual(saida.splitlines(), [
            'inicial 2026-12-24 0429 1120', 'diária 2026-12-24 0430 1180', 'diária 2026-12-25 0430 87580',
        ])

    def test_incremental_sem_exclusao_e_falha_por_bucket(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data = root / 'data'
            origem = root / 'origem'
            drive = root / 'drive'
            destino = drive / 'Backup do clube'
            data.mkdir()
            for bucket, arquivo, conteudo in [('arquivos', 'foto', b'123'), ('backups', 'dump', b'12345')]:
                (origem / bucket).mkdir(parents=True)
                (origem / bucket / arquivo).write_bytes(conteudo)
            (destino / 'arquivos').mkdir(parents=True)
            sobra = destino / 'arquivos' / 'so-no-drive'
            sobra.write_text('manter')
            conf = data / 'rclone.conf'
            conf.write_text(f'[minioclube]\ntype = alias\nremote = {origem}\n'
                            f'[backupclube]\ntype = alias\nremote = {drive}\n')
            conf.chmod(0o400)
            script = (RODADA.replace('/data/', f'{data}/')
                      .replace('/config/rclone/rclone.conf', str(conf)) + '\nrodada teste\n')

            def rodada():
                subprocess.run([*SERVICE['entrypoint'], script], check=True,
                               env={**os.environ, **SERVICE['environment'], 'TMPDIR': directory})
                return json.loads((data / 'ultimo.json').read_text())

            logs = data / 'logs'
            logs.mkdir()
            antigo = logs / 'backup-2000-01-01.log'
            antigo.touch()
            os.utime(antigo, (946684800, 946684800))
            status = rodada()
            self.assertEqual((status['ok'], status['buckets'], status['bytes']), (True, 2, 8))
            self.assertEqual((destino / 'backups' / 'dump').read_bytes(), b'12345')
            self.assertEqual(sobra.read_text(), 'manter')
            self.assertFalse(antigo.exists())
            self.assertEqual(rodada()['bytes'], 0)

            (destino / 'arquivos').rename(destino / 'arquivos-anteriores')
            (destino / 'arquivos').touch()  # Impede a cópia do primeiro bucket.
            (origem / 'backups' / 'outro').write_bytes(b'12')
            status = rodada()
            self.assertEqual((status['ok'], status['buckets'], status['bytes']), (False, 2, 2))
            self.assertEqual((destino / 'backups' / 'outro').read_bytes(), b'12')


if __name__ == '__main__':
    unittest.main()
