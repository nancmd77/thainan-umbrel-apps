#!/bin/sh
set -eu
app=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
trap 'exit 1' HUP INT TERM
export PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 PYTHONDONTWRITEBYTECODE=1

cd "$tmp"
printf '{"private":true}\n' > package.json
npm install --prefer-offline --ignore-scripts --no-audit --no-fund --no-package-lock --no-save @playwright/test@1.63.0
export REPLAY_PW_REAL="$tmp/node_modules/@playwright/test/index.js"
cli="$tmp/node_modules/@playwright/test/cli.js"
versao=$(node "$cli" --version)
[ "$versao" = 'Version 1.63.0' ]
printf 'Playwright: %s\n' "${versao#Version }"

cp -R "$app/tests/anotacao" prova
cd prova
printf '{"type":"module"}\n' > package.json
shim=node_modules/@playwright/test
mkdir -p "$shim"
for nome in index.js index.mjs package.json; do
  cp "$app/bin/pw-shim.$nome" "$shim/$nome"
done

rc=0
node "$cli" test --config playwright.config.cjs || rc=$?
[ "$rc" -eq 1 ] || { echo "Esperava uma falha deliberada, rc=$rc" >&2; exit 1; }
python3 - <<'PY'
import json
from pathlib import Path

relatorio = json.loads(Path('replay/passadas/passada-1.json').read_text())
assert not relatorio['errors'], relatorio['errors']
obtidos = {}
for suite in relatorio['suites']:
    for spec in suite['specs']:
        teste, = spec['tests']
        resultado, = teste['results']
        anotacoes = teste.get('annotations', []) + resultado.get('annotations', [])
        relevantes = [a for a in anotacoes if a['type'] == 'replay-url-na-falha']
        obtidos[spec['file']] = (resultado['status'], relevantes)

url = 'http://localhost:8080/setup'
esperada = {'type': 'replay-url-na-falha', 'description': url}
assert set(obtidos) == {'falha.spec.ts', 'passa.spec.ts'}, obtidos
status, anotacoes = obtidos['falha.spec.ts']
assert status == 'failed' and anotacoes and all(a == esperada for a in anotacoes), obtidos
assert obtidos['passa.spec.ts'] == ('passed', []), obtidos
print('failed', json.dumps([esperada]))
print('passed []')
Path('replay/selecao.json').write_text('{"testes":[{"nome":"falha"},{"nome":"passa"}]}\n')
PY

rc=0
python3 "$app/bin/classifica.py" --pasta replay --rotas "$app/bin/rotas.json" \
  --sha-novo 1111111111111111111111111111111111111111 || rc=$?
[ "$rc" -eq 1 ] || { echo "Esperava uma falha classificada, rc=$rc" >&2; exit 1; }
python3 - <<'PY'
import json
from pathlib import Path

classificacao = json.loads(Path('replay/classificacao.json').read_text())
casos = {caso['nome']: caso for caso in classificacao['testes']}
url = casos['falha']['url_na_falha']
assert url == 'http://localhost:8080/setup', casos['falha']
assert casos['passa']['classe'] == 'passou' and 'url_na_falha' not in casos['passa'], casos['passa']
print(f'classifica.py: URL da falha lida do JSON do reporter: {url}')
PY
