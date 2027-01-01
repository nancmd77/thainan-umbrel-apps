# Open Code Review no Nonve (`thainan-open-code-review`)

[Open Code Review](https://github.com/alibaba/open-code-review) (CLI `ocr`, Alibaba, Apache-2.0) como app do Umbrel, para o time revisar PRs do `nancmd77/pagina-bio` antes do neo.

## Como funciona

- Imagem `alpine/git:v2.56.1` presa por digest (git ≥ 2.41, exigido pelo ocr). O binário oficial `opencodereview-linux-<arq>` 1.15.7 é baixado do release e só roda se o SHA256 bater (`OCR_SHA256_*`, tirados do `sha256sum.txt` do release). Cache em `data/bin`.
- `iniciar.sh` vem deste repo no commit `REF` e só roda se o SHA256 bater com `INICIAR_SHA256` (mesmo padrão do `thainan-umbrel-mcp-tunel`).
- `OCR_HOME=/data/ocr-home`: `config.json` é reescrito a cada partida a partir do compose; sessões em `data/ocr-home/sessions`. Mudanças feitas com `ocr config set` dentro do container somem no próximo reinício (de propósito: a configuração mora no compose).
- Session Viewer (`ocr viewer --addr 0.0.0.0:5483`) é a página do app, atrás do `app_proxy` (login do Umbrel): `http://nonve.local:8737` na rede de casa ou `http://nonve.taila412b1.ts.net:8737` pelo Tailscale. Sem rota no túnel Cloudflare. O viewer recusa Host fora de `OCR_VIEWER_ALLOWED_HOSTS` (403, proteção contra DNS rebinding); se abrir por outro nome/IP, acrescente-o ali.

## Modelos (perfis)

Os dois pelo CLIProxy do Nonve (`http://thainan-cliproxyapi_web_1:8317/v1`), com a chave derivada do `APP_SEED` (`APP_THAINAN_CLIPROXYAPI_API_KEY`), gravada em `data/secrets/cliproxy.key` (0600) e lida por `api_key_cmd`. A chave não fica no ambiente do ocr nem no repositório.

| Perfil (`provider`) | Modelo | Protocolo |
|---|---|---|
| `cliproxy` (padrão) | `gpt-6.2-sol`, effort medium | `openai-responses` |
| `cliproxy-team` (opcional) | `pi-team` (gpt-6.3-astra das contas Team, sem fast/priority) | `openai-responses` |
| `cliproxy-neon` (opcional) | `agy/gemini-4-neon-medium` | `openai` |

Trocar o padrão: `OCR_PROVIDER` no compose. Trocar por revisão: `provider=cliproxy-team` no pedido ou `--provider cliproxy-team` no `revisar`. Modelos/protocolos: `CLIPROXY_MODEL`/`CLIPROXY_PROTOCOL`, `CLIPROXY_MODEL_TEAM`/`CLIPROXY_PROTOCOL_TEAM`, `CLIPROXY_MODEL_NEON`/`CLIPROXY_PROTOCOL_NEON`. Effort padrão: `OCR_EFFORT`.

## Telemetria e logs

Desligada: `config.json` com `"telemetry": {"enabled": false}`; o `iniciar.sh` apaga `OCR_ENABLE_TELEMETRY`, `OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_EXPORTER_OTLP_PROTOCOL` e `OCR_CONTENT_LOGGING` e exporta `OTEL_SDK_DISABLED=true`. Também apaga `OCR_RAW_LOGGING` (log cru de requisições) e as variáveis `OCR_LLM_*`/`OCR_USE_ANTHROPIC` (o modelo vem só do `config.json`). Limpeza automática: pedidos feitos/recusados, resultados, temporários e sessões do ocr com mais de `OCR_RETENCAO_DIAS` (30) dias; log do container 1 MiB x 3. Pela documentação e pelo código (`internal/telemetry/config.go`), a telemetria só liga com `OCR_ENABLE_TELEMETRY=1` ou `telemetry.enabled=true`.

## Rodar uma revisão

### 1. Fila de pedidos (o jeito do time)

Um pedido é um arquivo `data/pedidos/<id>.pedido` (`id`: letras, números, `.`, `_`, `-`; até 64), uma linha `chave=valor` por campo:

```
repo=nancmd77/pagina-bio
from=origin/clube/roost-base
pr=364
effort=high
background_file=docs/requisitos/logger.md
analysis=1
provider=cliproxy
```

| Chave | Uso |
|---|---|
| `repo` | obrigatório; precisa estar em `OCR_REPOS` |
| `commit` | revisa um commit (exclui `from`/`to`/`pr`) |
| `from` / `to` | intervalo (merge-base); `to` padrão `origin/HEAD` |
| `pr` | busca `refs/pull/N/head` como `origin/pr/N` e usa como `to` (precisa de `from`) |
| `effort` | `low`, `medium` ou `high` (`--effort`) |
| `background` | contexto em texto, até 500 bytes (`--background`) |
| `background_file` | arquivo de requisitos relativo à raiz do repo, na versão revisada (`--background-file`). Só blob regular versionado no alvo (modo 100644/100755, até 256 KiB), extraído do objeto git para `data/tmp/<id>.background.md` (0600, apagado no fim); link, pasta ou caminho fora da árvore é recusado antes do modelo (rc 65) |
| `analysis` | `1` liga `--analysis` (Behavior/Impact; gasta mais tokens) |
| `provider` | `cliproxy`, `cliproxy-team` ou `cliproxy-neon` (`--provider`) |

O app processa um pedido por vez: clona/atualiza `data/repos/<dono>__<repo>` (clone parcial, `core.symlinks=false`: links do repo viram arquivos de texto, nada na árvore aponta para fora do clone), deixa a árvore no alvo revisado (`checkout --detach`) e roda
`ocr review --repo <clone> --from F --to T --format json --output data/resultados/<id>.json --audience agent [--effort] [--background|--background-file] [--analysis] [--provider]`.
Saída: `data/resultados/<id>.json` (achados), `<id>.log` (progresso), `<id>.rc` (código de saída), `<id>.erro` (pedido recusado), `<id>.rodando` enquanto roda. O pedido vai para `pedidos/feitos/` ou `pedidos/recusados/`. A sessão aparece no viewer.

Do sandbox do Hark: gravar o pedido com `nonve_put.py` no staging do tailscale, `copy` do MCP do Umbrel para `/Apps/thainan-open-code-review/data/pedidos/`, e ler o resultado com `copy` de volta para o staging (`/workspace/tools/ocr/ocr-nonve.sh` faz tudo).

### 2. Terminal do app (Umbrel > Configurações > Avançado > Terminal > Open Code Review, ou `docker exec -it thainan-open-code-review_web_1 sh`)

```sh
revisar nancmd77/pagina-bio origin/clube/roost-base origin/pr/364 --effort high --background-file docs/req.md --analysis
revisar nancmd77/pagina-bio <sha-base> <sha-head> --provider cliproxy-neon
```

`revisar` cria o pedido na fila e espera; para `pr`, faça antes um pedido com `pr=N` ou use os SHAs. Comandos diretos (o `PATH` já tem `data/bin` e o `OCR_HOME` aponta para o app):

```sh
ocr --version
ocr llm test                                            # conexão e tool call com o modelo do perfil padrão
cd /data/repos/nancmd77__pagina-bio
ocr review --from origin/clube/roost-base --to origin/pr/364 --preview   # quais arquivos entram, sem chamar o modelo
ocr rules check clube-app/server/src/index.ts           # qual regra vale para o arquivo (rule.json do projeto x global)
```

## Regras de revisão

O ocr lê sozinho `.opencodereview/rule.json` do repositório revisado, na versão do alvo (`--to`/`--commit`). O arquivo do `pagina-bio` é mantido no próprio repo (não neste app). Regras globais opcionais: `data/ocr-home/rule.json`. Conferir com `ocr rules check <arquivo>`.

## GitHub (repo privado)

Token fine-grained **só leitura** (Contents/Metadata) em `data/secrets/github.token`, 0600, provisionado dentro do Nonve (MCP `copy`), nunca no repo. Um credential helper lê o arquivo na hora e só responde a `https://github.com`; o token não vai para argumento, `.git/config` nem log. Sem o arquivo, só repos públicos.

## Limites conhecidos

- O `rule.json` vale na versão revisada, então uma PR pode afrouxar as próprias regras. Uma regra global em `data/ocr-home/rule.json` fica abaixo da do projeto na prioridade do ocr (`--rule` > projeto > global > sistema) e não impede isso; o resultado é pré-filtro, não portão.
- O host guard do viewer só protege contra DNS rebinding; a autenticação é a do `app_proxy` do Umbrel. Na rede Docker do Umbrel, outros containers alcançam `thainan-open-code-review_web_1:5483` sem login (mesmo modelo dos outros apps da loja).

## Testes

`sh thainan-open-code-review/testes/test_iniciar.sh` (POSIX sh; binário falso do ocr e remoto git local). Roda no CI (`.github/workflows/thainan-open-code-review-testes.yml`).

## Desligar / desfazer

`stop_app thainan-open-code-review`. Desinstalar apaga `data/` (sessões e clones). O token do GitHub é o mesmo do Grounded Docs: não revogar só por causa deste app.
