"""Testes do robô do thainan-nod sem rede e sem push real.

detect com a API do GitHub simulada; apply e .github/scripts/thainan_nod_publish.sh contra um repositório bare
local que faz papel de origin (REMOTE). Rodar: python3 scripts/test-thainan-nod.py
"""

import importlib.util
import io
import os
from contextlib import redirect_stdout
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
PUBLISH = ROOT / '.github/scripts/thainan_nod_publish.sh'
GIT_ENV = {
    'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t', 'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@t',
    'GIT_CONFIG_GLOBAL': '/dev/null', 'GIT_CONFIG_NOSYSTEM': '1', 'GIT_TERMINAL_PROMPT': '0',
}
DIG = {n: 'sha256:' + c * 64 for n, c in zip(('SERVER', 'BROWSER', 'WORKSPACE', 'RUNTIME'), 'abcd')}
COMMIT = '1' * 40


def carregar_robo():
    spec = importlib.util.spec_from_file_location('thainan_nod', ROOT / '.github/scripts/thainan_nod.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def git(cwd, *args, check=True):
    env = {**os.environ, **GIT_ENV}
    for k in ('GH_TOKEN', 'GITHUB_ACTIONS'):
        env.pop(k, None)
    return subprocess.run(['git', *args], cwd=cwd, env=env, check=check, capture_output=True, text=True)


def rel(tag, draft=False, pre=False):
    return {'tag_name': tag, 'draft': draft, 'prerelease': pre, 'html_url': f'https://example.invalid/{tag}'}


class Detect(unittest.TestCase):
    def rodar(self, releases, tags_usadas=(), cur_tag='nod-v0.11.4', env=None):
        robo = carregar_robo()
        with tempfile.TemporaryDirectory() as d:
            shutil.copytree(ROOT / 'thainan-nod', Path(d) / 'thainan-nod')
            (Path(d) / 'thainan-nod/image/UPSTREAM_TAG').write_text(cur_tag + '\n')
            out = Path(d) / 'out'

            def api(path):
                if '/releases?' in path:
                    return releases
                if path.startswith('/repos/n8n-io/nod/commits/'):
                    return {'sha': COMMIT}
                if '/git/matching-refs/tags/' in path:
                    pref = path.rsplit('/', 1)[1]
                    return [{'ref': f'refs/tags/{t}'} for t in tags_usadas if t.startswith(pref)]
                raise AssertionError(f'chamada inesperada {path}')

            velho = os.getcwd()
            os.chdir(d)
            try:
                with patch.object(robo, 'api', side_effect=api), \
                        patch.dict(os.environ, {'GITHUB_OUTPUT': str(out), 'FORCE': 'false', 'TAG': '', **(env or {})}), \
                        redirect_stdout(io.StringIO()):
                    robo.detect()
            finally:
                os.chdir(velho)
            return dict(l.split('=', 1) for l in out.read_text().splitlines())

    def test_sem_release_nova_nao_segue(self):
        o = self.rodar([rel('nod-v0.11.4'), rel('nod-v0.12.0', pre=True), rel('nod-v0.13.0', draft=True)])
        self.assertEqual(o['changed'], 'false')
        self.assertNotIn('commit', o)

    def test_release_mais_velha_nao_volta(self):
        o = self.rodar([rel('nod-v0.11.3')])
        self.assertEqual(o['changed'], 'false')

    def test_release_nova(self):
        o = self.rodar([rel('nod-v0.11.4'), rel('nod-v0.11.5')])
        self.assertEqual((o['changed'], o['version'], o['commit']), ('true', '0.11.5', COMMIT))

    def test_tag_da_loja_existente_pula_para_rN(self):
        o = self.rodar([rel('nod-v0.11.5')], tags_usadas=('thainan-nod-v0.11.5', 'thainan-nod-v0.11.5-r1'))
        self.assertEqual(o['version'], '0.11.5-r2')


class Publish(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        semente = t / 'semente'
        shutil.copytree(ROOT / 'thainan-nod', semente / 'thainan-nod')
        shutil.copytree(ROOT / '.github/scripts', semente / '.github/scripts')
        git(semente, 'init', '-q', '-b', 'main')
        git(semente, 'add', '-A')
        git(semente, 'commit', '-qm', 'base')
        self.store_sha = git(semente, 'rev-parse', 'HEAD').stdout.strip()
        self.remote = t / 'origin.git'
        git(t, 'clone', '-q', '--bare', str(semente), str(self.remote))
        self.wt = t / 'wt'
        git(t, 'clone', '-q', str(self.remote), str(self.wt))
        self.gitleaks = t / 'gitleaks-falso'
        self.gitleaks.write_text('#!/bin/sh\nexit 0\n')
        self.gitleaks.chmod(0o755)

    def tearDown(self):
        self.tmp.cleanup()

    def apply(self, **dig):
        env = {**os.environ, 'TAG': 'nod-v0.11.5', 'COMMIT': COMMIT, 'VERSION': '0.11.5',
               'RELEASE_URL': 'https://example.invalid/r', **{f'DIGEST_{k}': v for k, v in {**DIG, **dig}.items()}}
        return subprocess.run(['python3', '.github/scripts/thainan_nod.py', 'apply'], cwd=self.wt, env=env,
                              capture_output=True, text=True)

    def publish(self, **extra):
        env = {**os.environ, **GIT_ENV, 'STORE_SHA': self.store_sha, 'VERSION': '0.11.5', 'TAG': 'nod-v0.11.5',
               'GITLEAKS_BIN': str(self.gitleaks), 'REMOTE': str(self.remote), **extra}
        env.pop('GH_TOKEN', None)
        env.pop('GITHUB_ACTIONS', None)
        return subprocess.run(['bash', str(PUBLISH)], cwd=self.wt, env=env, capture_output=True, text=True)

    def remota(self, ref):
        r = git(self.remote, 'rev-parse', '--verify', '-q', ref, check=False)
        return r.stdout.strip() or None

    def avancar_main_remota(self):
        outro = Path(self.tmp.name) / 'outro'
        git(Path(self.tmp.name), 'clone', '-q', str(self.remote), str(outro))
        (outro / 'thainan-nod/README-outro').write_text('mudança concorrente\n')
        git(outro, 'add', '-A')
        git(outro, 'commit', '-qm', 'concorrente')
        git(outro, 'push', '-q', 'origin', 'HEAD:main')
        return git(outro, 'rev-parse', 'HEAD').stdout.strip()

    def test_publica_main_e_tag_juntas(self):
        self.assertEqual(self.apply().returncode, 0)
        r = self.publish()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        novo = self.remota('refs/heads/main')
        self.assertEqual(self.remota('refs/heads/main^'), self.store_sha)
        self.assertEqual(self.remota('refs/tags/thainan-nod-v0.11.5^{commit}'), novo)
        self.assertEqual(git(self.remote, 'cat-file', '-t', 'refs/tags/thainan-nod-v0.11.5').stdout.strip(), 'tag')

    def test_base_concorrente_nao_publica(self):
        self.assertEqual(self.apply().returncode, 0)
        outro = self.avancar_main_remota()
        r = self.publish()
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertEqual(self.remota('refs/heads/main'), outro)
        self.assertIsNone(self.remota('refs/tags/thainan-nod-v0.11.5'))

    def test_lease_recusa_main_que_andou_depois_da_conferencia(self):
        # mesmo push do script, com a main já fora do STORE_SHA: atômico e com lease, nada entra
        self.assertEqual(self.apply().returncode, 0)
        git(self.wt, 'add', '-A')
        git(self.wt, 'commit', '-qm', 'robô')
        git(self.wt, 'tag', '-a', 'thainan-nod-v0.11.5', '-m', 'x')
        outro = self.avancar_main_remota()
        r = git(self.wt, 'push', '--atomic', f'--force-with-lease=refs/heads/main:{self.store_sha}', str(self.remote),
                'HEAD:refs/heads/main', 'refs/tags/thainan-nod-v0.11.5', check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.remota('refs/heads/main'), outro)
        self.assertIsNone(self.remota('refs/tags/thainan-nod-v0.11.5'))

    def test_tag_existente_nao_publica(self):
        git(self.remote, 'tag', 'thainan-nod-v0.11.5', self.store_sha)
        self.assertEqual(self.apply().returncode, 0)
        r = self.publish()
        self.assertEqual(r.returncode, 4, r.stdout + r.stderr)
        self.assertEqual(self.remota('refs/heads/main'), self.store_sha)

    def test_falha_parcial_tag_recusada_main_nao_muda(self):
        hook = self.remote / 'hooks/pre-receive'
        hook.write_text('#!/bin/sh\nwhile read o n r; do case "$r" in refs/tags/*) echo recusada >&2; exit 1;; esac; done\n')
        hook.chmod(0o755)
        self.assertEqual(self.apply().returncode, 0)
        r = self.publish()
        self.assertNotIn(r.returncode, (0, 3, 4), r.stdout + r.stderr)
        self.assertEqual(self.remota('refs/heads/main'), self.store_sha)
        self.assertIsNone(self.remota('refs/tags/thainan-nod-v0.11.5'))

    def hook_update_recusa_tag(self):
        # hook update roda por ref: recusa só a tag e aceitaria a main sozinha
        hook = self.remote / 'hooks/update'
        hook.write_text('#!/bin/sh\ncase "$1" in refs/tags/*) echo "tag recusada" >&2; exit 1;; esac\nexit 0\n')
        hook.chmod(0o755)

    def test_falha_parcial_hook_update_recusa_so_a_tag_main_nao_muda(self):
        self.hook_update_recusa_tag()
        self.assertEqual(self.apply().returncode, 0)
        r = self.publish()
        self.assertNotIn(r.returncode, (0, 3, 4), r.stdout + r.stderr)
        self.assertIn('tag recusada', r.stderr)
        self.assertEqual(self.remota('refs/heads/main'), self.store_sha)
        self.assertIsNone(self.remota('refs/tags/thainan-nod-v0.11.5'))

    def test_sem_atomic_o_mesmo_hook_deixaria_a_main_andar(self):
        # prova de que o teste acima discrimina: sem --atomic, a main entra e só a tag falha
        self.hook_update_recusa_tag()
        self.assertEqual(self.apply().returncode, 0)
        git(self.wt, 'add', '-A')
        git(self.wt, 'commit', '-qm', 'robô')
        git(self.wt, 'tag', '-a', 'thainan-nod-v0.11.5', '-m', 'x')
        novo = git(self.wt, 'rev-parse', 'HEAD').stdout.strip()
        r = git(self.wt, 'push', f'--force-with-lease=refs/heads/main:{self.store_sha}', str(self.remote),
                'HEAD:refs/heads/main', 'refs/tags/thainan-nod-v0.11.5', check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.remota('refs/heads/main'), novo)
        self.assertIsNone(self.remota('refs/tags/thainan-nod-v0.11.5'))

    def test_script_usa_push_atomico_com_lease(self):
        txt = PUBLISH.read_text()
        self.assertRegex(txt, r'git push --atomic --force-with-lease="refs/heads/main:\$STORE_SHA"')

    def test_falha_parcial_digest_invalido_nao_muda_arquivos(self):
        r = self.apply(RUNTIME='sha256:xyz')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('digest inválido', r.stderr)
        self.assertEqual(git(self.wt, 'status', '--porcelain').stdout, '')
        r = self.publish()
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertEqual(self.remota('refs/heads/main'), self.store_sha)

    def test_digest_vazio_recusado(self):
        self.assertNotEqual(self.apply(SERVER='').returncode, 0)

    def test_segredo_no_commit_nao_publica(self):
        self.gitleaks.write_text('#!/bin/sh\nexit 1\n')
        self.assertEqual(self.apply().returncode, 0)
        r = self.publish()
        self.assertEqual(r.returncode, 5, r.stdout + r.stderr)
        self.assertEqual(self.remota('refs/heads/main'), self.store_sha)

    def test_arvore_fora_do_store_sha_recusada(self):
        r = self.publish(STORE_SHA='0' * 40)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)


if __name__ == '__main__':
    unittest.main(verbosity=2)
