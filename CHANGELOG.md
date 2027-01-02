# Histórico de alterações

Organizado por app. Cada entrada informa versão, data da tag anotada, o que mudou e como desfazer: voltar à tag anterior. As descrições abaixo vêm exclusivamente das mensagens das tags anotadas existentes, sem completar detalhes a partir de commits ou suposições. Reverter a versão não restaura dados; veja [como reverter](docs/REVERTER.md).

## thainan-horizon

### 1.0.0 - (data da tag, no merge)

- Tag: `thainan-horizon-v1.0.0` (criar no merge, anotada). REF do compose fixado no commit do pacote (6248cf48a6b5868bf62b1d9a37c640a52a7ac3b9); merge por merge commit.
- O que mudou: app novo. Roda o Horizon (Thysrael/Horizon, commit 8fe763b4) uma vez por dia às 08:30 (Brasília) com o perfil repos-stack v3 (nota 0-10, útil >= 7), README dos repos, Skill Leaderboard top 15 semanal, GitHub Trending (dia, semana, mês + 5 linguagens) e Hacker News com peso baixo (top 20, >= 150 pontos); selfh.st saiu. Publica `hoje.json`, `hoje.md`, página e `status.json` em `http://<nonve>:8730/horizon/` (sem login, só listas públicas). LLM pelo CLIProxy interno (gpt-6-luna-low), chave só pelo ambiente vindo do thainan-cliproxyapi.
- Testes: `scripts/test-thainan-horizon.py` (sem rede), workflow `thainan-horizon-testes.yml`.
- Como desfazer: parar o app (`stop_app thainan-horizon`). Dados só em `data/` do próprio app (Horizon, cache do uv, saída e logs).

## thainan-supermemory-pt

### 1.0.15 - integração da proposta 1.0.13 sobre 1.0.14

- REF do compose: commit 349ed1a1049c74e691a7fa62c669c0b54e9cd11a (scripts com SHA256 fixos; preserva o modelo e 4 GB da 1.0.14).
- O que mudou: `download_supermemory.py` aplica mais um patch de mesmo tamanho no binário oficial `server-v0.0.9`: `oq5=1e4` -> `oq5=6e5`, o intervalo do despejo do banco (snapshot inteiro, ~260 MB) passa de 10 s para 10 min. A sequência tem de aparecer exatamente 1 vez (contexto `bp0="supermemory-pglite-v1",oq5=1e4;`); senão o script sai com código 3 e o servidor não sobe. O binário final é conferido pelo sha256 `66386fc5a9b54e25df052bb9d0cc10191c128bf77b73290580351f50dfdff3d1`; o binário em cache da 1.0.12 (só noSleep, `379d8400...`) recebe o patch novo na primeira partida, sem novo download. `mem_limit` permanece 4g e `stop_grace_period: 2m` (no SIGTERM o servidor drena e grava o banco antes de sair). Testes: `app/test_download_supermemory.py` (`SM_BIN_REAL=<binário oficial>` roda também no binário real).
- Bootstrap do compose: cada arquivo de `app/` só é usado se bater com o sha256 do manifesto `APP_SHA256` (cache em `/data/app`, download do `REF` ou `/app`, nessa ordem). Nada conferido = o container sai com erro, sem o `|| true` de antes; nunca sobe com script antigo. O diretório conferido é o mesmo do `exec` (`APP_BOOT_DIR` exportado), e a cópia de `/app` é conferida de novo depois de copiada. O downloader só aceita binário em cache com sha256 conhecido (oficial, 1.0.12 ou final); resultado de patch só é gravado se der o sha final; cache desconhecido é baixado de novo sem reescrita. Testes: `app/test_bootstrap.py` (roda o bloco do próprio compose; `--manifesto` imprime a linha nova).
- `entrypoint.sh`: na parada, o servidor recebe um SIGTERM só e o shell espera ele sair antes de mandar TERM ao grupo. Antes o TERM ia também pro grupo (que inclui o próprio servidor); com só o handler `once` do Bun registrado, o 2º sinal matava o processo antes do despejo final (visto na prova descartável de 29/12: parada sem atividade de workflow não gravou o banco). Teste: `app/test_parada_um_sigterm.sh` (falha com o entrypoint antigo).
- Risco: numa queda brusca (falta de luz, OOM kill, segfault do Bun) perde-se o que mudou desde o último despejo gravado: normalmente até ~10 min, mais se um despejo falhar (o servidor só tenta de novo no ciclo seguinte). Não é um limite garantido. Restart e update normais gravam antes de sair (até 2 min de prazo).
- Como desfazer: parar o app (`stop_app`, grava o banco), apagar `data/bin/supermemory-server` e voltar ao pacote 1.0.14 (commit anterior da loja) (`update_app`). O bootstrap da 1.0.14 não confere sha: ele baixa os scripts da tag v1.0.10 e, sem o arquivo, baixa o oficial de novo (311 MB) e volta aos 10 s; com o arquivo, o script antigo aceitaria o binário já patchado e manteria os 10 min. O banco em `data/data` não é tocado em nenhum desses passos (o formato do snapshot é o mesmo).

## thainan-umbrel-mcp-tunel

### 1.0.0 - (data da tag, no merge)

- Tag: `thainan-umbrel-mcp-tunel-v1.0.0` (criar no merge, anotada).
- REF fixado no commit do pacote; merge por merge commit (squash perderia o SHA)
- O que mudou: app novo para conectar o MCP do umbrelOS ao ChatGPT pelo Secure MCP Tunnel da OpenAI, sem publicar portas. Repassa todos os métodos e ferramentas; o Umbrel controla as permissões. Registra só metadados das chamadas com rotação. Provisione `runtime.key` e `umbrel.token` diretamente em `data/secrets` no Nonve, ambos com modo 0600, sem receptor. O SHA256 do executável `tunnel-client` é verificado no cache a cada boot e após a extração do zip, antes da instalação.
- O tunnel está associado só à organização Personal da OpenAI Platform; o [README](thainan-umbrel-mcp-tunel/README.md#quem-chega) documenta quem chega.
- Risco aceito: fora do loopback, o único HTTP em claro no trajeto MCP é o transporte nativo do umbrelOS no gateway da bridge interna (`10.21.0.1:80`).
- Como desfazer: parar/desinstalar o app; apagar o tunnel umbrel-nonve na Platform; remover o plugin no ChatGPT.

## thainan-journal-volatil

### 0.1.1 - (data da tag, no merge)

- O que mudou: confirma o limite carregado pelo journald por valor (64 MiB), aceitando tanto `64.0M` (systemd 255) quanto `64M` (systemd 257). Anúncios inválidos ou que indicam outro limite continuam sem confirmação. Se a ativação falhar após uma tentativa de reiniciar o journald, o app desfaz a ativação e bloqueia novas partidas no mesmo boot para evitar reinícios em sequência.
- Como desfazer: voltar à versão 0.1.0; ela não reconhece o anúncio `64M` do systemd 257.

### 0.1.0 - (data da tag, no merge)

- O que mudou: app novo. Ao iniciar grava no host `/run/systemd/journald.conf.d/90-hark-journal-volatil.conf` (tmpfs: some no boot; linha de marca + `Storage=volatile`, `RuntimeMaxUse=64M`) e reinicia o `systemd-journald` (container alpine fixado por digest, privileged + pid: host, `network_mode: none`, `nsenter -t 1 -m` só no mount namespace, sem porta). Antes da 1ª alteração registra em `/run/hark-journal-volatil.responsavel` o modo do journald de antes. Recusa sem alterar nada se o caminho já tiver arquivo ou symlink que não seja do app. Ao parar/desinstalar, só se houver algo do app: remove o drop-in próprio, reinicia, `journalctl --flush` e confere que voltou ao modo de antes (outro drop-in volátil legítimo continua valendo); falha = erro e `/run/hark-journal-volatil.pendente`; `hooks/post-uninstall` repete com as mesmas regras e não toca no journald sem rastro do app. Reboot desfaz tudo. O journal persistente antigo em `/var/log/journal` não é apagado. Testes: 20 cenários com journald falso e e2e numa VM descartável do GitHub Actions.
- Como desfazer: parar ou desinstalar o app, ou reiniciar o servidor.

## thainan-nod

### Robô do workflow (sem versão nova do app) - correção pós-#97

- O que mudou: `.github/workflows/thainan-nod.yml` com `permissions: contents: read` no topo e checkouts sem credencial persistida. Jobs: `detect` (read), `build` (read + `packages: write`, um job sequencial com as 4 imagens, passa os digests como outputs), `publish` (`contents: write`, sem packages) e `aviso` (`issues: write` + `actions: read`). A `main` é reconferida contra o SHA lido pelo `detect` antes do build, no início do publish e logo antes do push; o publish faz checkout desse SHA exato, o `apply` valida os digests e `.github/scripts/thainan_nod_publish.sh` empurra main + tag com `--atomic --force-with-lease=refs/heads/main:<sha>`, sem rebase, e recusa tag já existente. O GHCR não é atômico com a loja: se algo recusar, a loja não muda, mas imagens já enviadas podem sobrar no GHCR (sem rollback). A trava passa a fixar também `deployment/self-host/docker-proxy.mjs`, e o aviso da trava cita esse arquivo. Testes sem rede e sem push real em `scripts/test-thainan-nod.py` (workflow `thainan-nod-testes.yml`).
- Como desfazer: reverter o merge desta PR na main.

### 0.11.4 - publicada pelo robô (tag `thainan-nod-v0.11.4`)

- O que mudou: o app passa a seguir as releases estáveis do Nod (`nod-vX.Y.Z` de n8n-io/nod) sozinho. O workflow `.github/workflows/thainan-nod.yml` roda todo dia 05:07 (SP), builda server, browser, workspace e runtime no commit da release, gera `thainan-nod/docker-compose.yml` a partir de `thainan-nod/image/docker-compose.template.yml` com digests fixos, sobe `version` e cria a tag anotada `thainan-nod-v<versão>` num push atômico. Sem release nova não faz nada. Trava: se `deployment/self-host/compose.yaml` ou `.env.example` do upstream mudarem (`thainan-nod/image/upstream-pins.sha256`), não publica e abre issue `nod-robo`. O `docker-proxy.mjs` vai dentro da imagem `runtime-<commit>` (sempre igual ao do server) em vez de montado de `APP_DATA_DIR`; healthchecks do compose upstream (postgres, browser, workspace-network, server) entram no modelo. `NOD_PUBLIC_URL` segue `https://nod.thainancaldeira.com.br` e a porta 4310 segue publicada.
- Como desfazer: reverter o commit do robô na main (volta a `0.0.0-0a16aa4-r3`) e `update_app`; para parar o robô, desabilitar o workflow `thainan-nod.yml`. O banco em `data/postgres` fica.

## thainan-vagas-clube

### 0.2.2 - (data da tag, no merge)

- Tag: `thainan-vagas-clube-v0.2.2` (criar no merge, anotada). Merge por merge commit (o `REF` aponta pro commit do pacote).
- O que mudou: a IA passa a usar só o alias `coletor-team(low)` do CLIProxy, publicado apenas nas 5 contas Codex Team (alias por credencial `model_aliases`, `fork: true`); Plus e wandapi não publicam esse nome. `MODELO` aceita apenas `coletor-team` ou `coletor-team(<esforço>)`: `clube-ia` (que hoje também atende Plus e wandapi) passa a ser recusado, também por variável de ambiente. Sem conta Team, o proxy responde 429/5xx, a classificação conta como "ia indisponível" e a rodada para em 3 candidatos seguidos, sem trocar de modelo. `__version__` 0.2.2 (User-Agent `thainan-vagas-clube/0.2.2`). Testes sem rede em `scripts/test-thainan-vagas-clube.py` (workflow `thainan-vagas-clube-testes.yml`). Mudança feita no pacote da loja: levar o mesmo diff para pagina-bio `robos/vagas-coletor` antes do próximo `montar-pacote.sh`.
- `REF` do compose = `17edff8e795c17c2ff799672809eb7a7018194c9` (commit do pacote nesta loja).
- Imagem do robô igual à 0.2.1.
- Como desfazer: voltar à tag `thainan-vagas-clube-v0.2.1` (`update_app`); o estado em `data/` fica. No CLIProxy, tirar só a entrada `coletor-team` do `model_aliases` das contas Team.

### 0.2.1 - (data da tag, no merge)

- Tag: `thainan-vagas-clube-v0.2.1` (criar no merge, anotada).
- O que mudou: pacote `robo/`, `laco.py`, `docker-compose.yml` e `umbrel-app.yml` idênticos a pagina-bio `robos/vagas-coletor` em `02bc0980c204ca184e11b981fc38f5108ea48a5d` (merge da PR #287 na clube/roost-base), montados por `montar-pacote.sh`; na loja muda só o `REF`. A IA passa a ser só o alias `clube-ia(low)` do CLIProxy (`MODELO` aceita apenas `clube-ia` ou `clube-ia(<esforço>)`; HTTP 429/5xx contam como "ia indisponível", sem trocar de modelo) e há uma nova tentativa quando a IA responde fora do formato (JSON inválido ou fora do esquema). `__version__` do robô agora acompanha o app: User-Agent `thainan-vagas-clube/0.2.1` (na 0.2.0 saía `0.1.0`).
- Imagem do robô igual à 0.2.0: `python:3.12.16-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76` (conferida no Docker Hub em 2026-12-29).
- `REF` fixado em `dbb677f81d4622947f18516d636188dcdfb2edab` (commit do pacote nesta loja).
- Como desfazer: voltar à tag `thainan-vagas-clube-v0.2.0` (`update_app`); o estado em `data/` fica. Coletor segue desligado até decisão.

### 0.2.0 - (data da tag, no merge)

- Tag: `thainan-vagas-clube-v0.2.0` (criar no merge, anotada). A versão `0.1.0` nunca foi publicada.
- O que mudou: app novo. Coletor de vagas do clube: pacote `robo/` e `laco.py` idênticos a pagina-bio `robos/vagas-coletor` em `857370e7c7a38726215f3ee903cc1b0a5c77adab` (merge da PR #270 na clube/roost-base, coletor v2), montados por `montar-pacote.sh`. Busca posts de vagas de edição no X e no Threads pela busca do FreeLLMAPI do Nonve (sem abrir as redes), com no máximo 1 busca no Firecrawl por rodada (`FIRECRAWL_POR_RODADA`, cota local de 6 por dia), classifica com o `gpt-6.2-sol(low)` do CLIProxy e envia candidatos a `POST /api/vagas/entrada` do backend do clube pela rede interna do Umbrel, com o token de `data/segredos/vagas-token` (mesmo valor de `VAGAS_TOKEN_COLETOR` no backend; fora do repo; nunca `service_role`). Tudo entra como pendente na moderação. Horários 01:35, 04:35, 07:35, 10:35, 13:35, 16:35, 19:35 e 22:35 (São Paulo). Estado em `data/vagas.sqlite3` (posts vistos, cotas por motor e pausas por 429 na tabela `limites_429`), persistente entre rodadas e updates. Sem `vagas-token` o robô busca e deduplica, mas não chama a IA nem envia (modo ensaio). Página de status (porta 8701) atrás do login do Umbrel, sem porta publicada.
- Imagem do robô fixada por digest: `python:3.12.16-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76` (índice multiarquitetura do Docker Hub em 2026-12-29).
- `REF` fixado em `674308ba5546fa56650c04c0998176df98ae6fb0` (commit do pacote nesta loja).
- Como desfazer: parar o app (`stop_app`). Voltar ao modo ensaio sem parar: mover `data/segredos/vagas-token` para fora da pasta. Desinstalar apaga `data/` (estado, logs e segredos). Para fechar a entrada de vez, tirar também `VAGAS_TOKEN_COLETOR` do `backend.env` do clube.

## thainan-pr-agent

### 0.51.0-r2 - 2026-12-29

- Tag: `thainan-pr-agent-v0.51.0-r2` (será criada no merge).
- A versão `0.51.0-r1` nunca foi publicada.
- O que mudou: token de setup só em `data/segredos/setup-token` (0600), sem exposição no log. O `state` é de uso único, tem validade padrão de 600 s (ajustável de 60 a 3600 s via `SETUP_STATE_TTL`) e fica limitado a 20 pendências. O setup sempre recusa token vazio ou ausente, e o receptor regenera o arquivo de forma atômica se faltar ou for inválido. Os callbacks são serializados, `code` e `state` têm limite de 64 caracteres e `github-app.json` é publicado sem sobrescrita.
- Como desfazer: voltar à tag `thainan-pr-agent-v0.51.0` (`update_app`). Essa versão volta a expor o token de setup no log.

## thainan-gemini-proxy

### 2026.11.26-r2 - 2026-12-29

- Tag: `thainan-gemini-proxy-v2026.11.26-r2` (será criada no merge).
- A versão `2026.11.26-r1` nunca foi publicada.
- O que mudou: ao criar `config.json` ou trocar de versão, a mescla preserva edições e chaves extras, atualiza padrões não editados e inclui chaves novas; sem registro dos padrões antigos, só completa o que falta. Na mesma versão, acrescenta a nova chave do pacote se ela faltar, sem remover outras chaves nem alterar outros ajustes. A mescla publica primeiro `config.json`, depois o registro de padrões e, por último, o marcador de versão, permitindo retomar após uma interrupção.
- Como desfazer: voltar à tag `thainan-gemini-proxy-v2026.11.26` (`update_app`). Essa versão volta a sobrescrever `config.json` a cada partida.

## thainan-precos-setup

### 0.1.2 - 2026-12-29

- Tag: `thainan-precos-setup-v0.1.2` (a criar no merge). Primeira publicação da 0.1.2 (a versão nunca foi para a `main` nem ganhou tag).
- O que mudou: pacote `robo/` idêntico a pagina-bio `robos/precos-setup` em `a961af4ca65acacbec6db1cb8a7bd7ac18cd67f1` (clube/roost-base), que reúne três PRs:
  - #255 (merge `76b4b2b`): a Amazon não perde mais a cotação quando a página repete o mesmo preço. Repetidos e iguais valem como um; repetidos e divergentes no mesmo preço dão sem preço (None), sem recuo.
  - #265 (merge `cf818b8`, head `9aeee3b`): no priceToPay da Amazon, `a-offscreen` e inteiro/fração válidos e diferentes dão sem preço (None), sem recuo para o rótulo.
  - #274 (merge `6ff6dc5`, head `01e6a9f`): limite de chamadas de uma loja (HTTP 429, `ApiCallLimit`/App Call Limited do AliExpress) vira `Limite` só daquela fonte até o fim da rodada; as outras lojas seguem, o lote é enviado e a coleta não pausa 24 h. 403, 503, captcha e página sem dados continuam bloqueio.
- Imagem do robô fixada por digest: `python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76` (índice multiarquitetura do Docker Hub em 2026-12-29, Python 3.12.16). Antes era `python:3.12-slim` sem fixar.
- `REF` fixado em `f8c46f2fc033ea55b9bf3e44f5cc6eda12cfcc14` (commit do pacote nesta loja).
- Como desfazer: voltar à tag `thainan-precos-setup-v0.1.1` (update_app).

### 0.1.1 - 2026-12-28

- Tag: `thainan-precos-setup-v0.1.1`.
- O que mudou: robô atualizado para o código de pagina-bio `robos/precos-setup` no merge da PR #226 (`f26bcf4cc563bb1b8d4536bc3548cd76cdf0d116`, preço "de" fase 1): o robô nunca envia `preco_de_centavos` (sempre null; o "de" passa a ser calculado só pelo servidor com histórico), o "preço original" do AliExpress deixa de ser usado, o Buscapé não procura mais campos de "de" que não existem e o parser da Amazon só aceita a cotação ligada ao ASIN pedido. `REF` fixado no SHA do commit do pacote nesta loja. Compose, horários, segredos e página de status sem mudança.
- Como desfazer: voltar à tag `thainan-precos-setup-v0.1.0` (update_app). Antes de voltar, tirar `data/segredos/ali-secret` (a 0.1.0 envia o "original" do AliExpress como "de").

### 0.1.0 - 2026-12-28

- Tag: `thainan-precos-setup-v0.1.0`.
- O que mudou: app novo. Robô de preços do setup do clube (pagina-bio `robos/precos-setup`, PR #149, pacote do commit `a5acdbbf44a6997790f6894e028df442c29f97e6`). Consulta Buscapé, Amazon Brasil e AliExpress às 00:17, 06:17, 12:17 e 18:17 (São Paulo) e envia as leituras a `POST /api/admin/setup-precos` do backend do clube pela rede interna do Umbrel, com o token de `data/segredos/setup-precos-token` (fora do repo; nunca `service_role`). `REF` fixado no SHA do commit do pacote nesta loja. Página de status atrás do login do Umbrel, sem porta publicada.
- Como desfazer: parar o app (`stop_app`); os preços vencem sozinhos no clube em 30 h. Desinstalar apaga `data/` (estado, logs e o token). Para desligar de vez, tirar também `SETUP_PRECOS_TOKEN` do `backend.env` do clube.

## thainan-ci-runner

### 2.339.1-r2 - 2026-12-28

- Tag: `thainan-ci-runner-v2.339.1-r2`.
- O que mudou: dois runners novos no mesmo app, `thainan-nonve-1` e `thainan-nonve-2` (serviços `runner-nonve-1` e `runner-nonve-2`), labels `self-hosted, Linux, X64, nan-ci, nonve`, 3 CPUs e 3 GB de RAM (sem swap extra) cada, um job por vez cada; dados em `data/nonve-1/` e `data/nonve-2/`, cache do npm e navegadores do Playwright divididos com o `nonve`. O `iniciar.sh` ganhou o hook de início de job que esvazia checkout herdado com sparse-checkout/skip-worktree e `PLAYWRIGHT_SKIP_BROWSER_GC=1` (igual ao do PC). O runner `nonve` segue como reserva. Teto somado dos três: 8 CPUs de 12 e 9 GB de 24.
- Como desfazer: voltar à tag `thainan-ci-runner-v2.339.1-r1` (update_app) e remover `thainan-nonve-1` e `thainan-nonve-2` em Settings > Actions > Runners do repo; `data/nonve-1/` e `data/nonve-2/` podem ser apagados depois.

### 2.339.1-r1 - 2026-12-27

- Tag: `thainan-ci-runner-v2.339.1-r1`.
- O que mudou: app novo. Runner self-hosted do GitHub Actions (imagem oficial `ghcr.io/actions/actions-runner:2.339.1`, digest fixo) registrado em `nancmd77/pagina-bio` como `nonve`, labels `self-hosted, Linux, X64, nan-ci, nonve`. Persistente, um job por vez, 2 CPUs, 3 GB de RAM, shm 1 GB; registro, checkouts, tool cache, cache do npm e navegadores do Playwright em `data/`. Sem `docker.sock`. Token de registro lido uma vez de `data/secrets/registration-token` e apagado.
- Como desfazer: parar ou desinstalar o app (apaga `data/` e o registro local) e remover o runner `nonve` em Settings > Actions > Runners do repo.

## thainan-grounded-tunel

### 1.0.4 - 2026-12-29

- Tag: `thainan-grounded-tunel-v1.0.4`.
- O que mudou: o filtro recusa com 400 espaço ou tab no fim do tamanho do chunk quando não há extensão, inclusive no chunk final. Com extensão, espaço ou tab continua permitido antes do `;` (RFC 9112 §7.1).
- Como desfazer: voltar à versão 1.0.3 (commit `96516d0`).

### 1.0.1 - 2026-12-28

- Tag: `thainan-grounded-tunel-v1.0.1`.
- O que mudou: conserto do setup do plugin no ChatGPT. O filtro passa adiante todo cabeçalho `mcp-*` (o Grounded Docs 3.7.1, no protocolo MCP 2026-07-28 que o tunnel-client negocia, exige `Mcp-Method` e respondia 400 sem ele) e aceita POST vazio (sonda de conectividade). Também registra no log cada resposta 4xx/5xx (método JSON-RPC, nomes dos cabeçalhos sem valores, início da resposta). Lista de ferramentas liberadas sem mudança.
- Como desfazer: voltar à tag `thainan-grounded-tunel-v1.0.0`.

### 1.0.0 - 2026-12-28

- Tag: `thainan-grounded-tunel-v1.0.0`.
- O que mudou: app novo. Roda o tunnel-client oficial da OpenAI (v0.0.23, zip conferido por SHA256) ligado ao tunnel `grounded-nonve` (tunnel_6b3310380a5c8191945950ca9d321928) e repassa os pedidos MCP do ChatGPT (neo, conta pessoal) a um filtro local que libera só as 7 ferramentas de leitura do Grounded Docs (search_docs, read_page, list_pages, list_libraries, find_version, list_jobs, get_job_info) e fala com a portaria interna `thainan-grounded-docs_gate_1:8080` com o Bearer de `data/secrets/gate.token`. Chave de runtime em `data/secrets/runtime.key`. Segredos fora do repo, copiados dentro do Nonve.
- Como desfazer: desinstalar o app (apaga `data/`, inclusive os segredos) e apagar o tunnel `grounded-nonve` na Platform. Se o token da portaria do Grounded mudar, copiar de novo `gate.token` (o filtro lê o arquivo a cada pedido).

## thainan-supermemory-tunel

### 1.0.0 - 2026-12-26

- Tag: `thainan-supermemory-tunel-v1.0.0`.
- O que mudou: app novo. Roda o tunnel-client oficial da OpenAI (v0.0.23, zip conferido por SHA256) ligado ao tunnel `supermemory-nonve` (tunnel_6b305cb1efb4819198c9440f5322f744) e repassa os pedidos MCP do ChatGPT ao worker supermemory-mcp (14 ferramentas, sem as de apagar), com o Authorization lido de `data/secrets/sm-auth`. Chaves fora do repo, gravadas por um receptor de uso único.
- Como desfazer: desinstalar o app (apaga `data/`, inclusive as chaves) e apagar o tunnel `supermemory-nonve` na Platform.

## thainan-radar-clube

### 0.3.3 - 2026-12-24

- Tag: `thainan-radar-clube-v0.3.3`.
- O que mudou: além do JSON, o radar grava as notícias do dia em `radar_noticias` no Supabase do clube, com upsert por id e chave `service_role` em `data/segredos/clube-service-role`, fora do repo.
- Como desfazer: voltar à tag `thainan-radar-clube-v0.3.2` ou apagar `data/segredos/clube-service-role` para desligar o envio.

## thainan-papaga

### 0.2.0-r1 — 2026-12-08

- Tag: `thainan-papaga-v0.2.0-r1`.
- O que mudou: app novo, para teste. Papaga (addon de legendas do Stremio, repositório privado nancmd77/papaga) em Node 22 com `server/node.mjs`: biblioteca da comunidade em SQLite e SRT em `data/state`. Porta 8663 na LAN (Cloudflare Tunnel → https://papaga.thainancaldeira.com.br), 8662 pelo Umbrel. O código chega como `papaga.tgz` na pasta `data` do app e é publicado em até 10 s. Segredo dos links derivado do APP_SEED.
- Como desfazer: desinstalar o app.

## thainan-orca

### 1.4.272-r2 — 2026-11-23

- Tag: `thainan-orca-v1.4.272-r2`.
- O que mudou: cria `~/.gitconfig` (Thainan Caldeira) na partida, porque o Orca recusa criar projeto sem identidade do git; na primeira partida copia o login do agy da ponte do Antigravity (`thainan-agy-ponte/data/home`, só leitura).
- Como desfazer: voltar à tag `thainan-orca-v1.4.272-r1`.

### 1.4.272-r1 — 2026-11-23

- Tag: `thainan-orca-v1.4.272-r1`.
- O que mudou: app novo. Orca (stablyai/orca) como Remote Orca Server: `orca-ide serve` headless na porta 6768 (LAN e Tailscale). Servidor baixado do GitHub (orca-server-linux-x64, sha256 conferido) e atualizado a cada reinício. Agentes Claude Code, Codex, OpenCode (npm) e agy em `data/home`. Página na porta 8650 (login do Umbrel) gera links de pareamento do PC e do celular.
- Como desfazer: desinstalar o app.

## thainan-agy-ponte

### 1.0.1 — 2026-11-23

- Tag: `thainan-agy-ponte-v1.0.1`.
- O que mudou: prompt acima de 60000 bytes vai para `PEDIDO.md` no diretório do pedido em vez de argumento do `agy -p` (corrige 502 "Argument list too long" em apps com ferramentas e histórico).
- Como desfazer: voltar à tag `thainan-agy-ponte-v1.0.0`.

### 1.0.0 — 2026-11-23

- Tag: `thainan-agy-ponte-v1.0.0`.
- O que mudou: app novo. Ponte OpenAI `/v1/chat/completions` (com e sem stream) e `/v1/models` → Antigravity CLI (`agy -p --output-format json`) no modo Orchestrator: modelos `orchestrator-neon` e `orchestrator-argon`. Cada pedido em diretório temporário apagado no fim; fila de 2; tempo máximo 600 s. Página `/login` (senha do app) faz o login OAuth do agy num pty e guarda em `data/home`. agy baixado do GitHub e atualizado a cada reinício. Porta 8647 na LAN; rede interna `thainan-agy-ponte_web_1:8648`; chave = senha do app.
- Como desfazer: desinstalar o app e remover os modelos `orchestrator-*` do LiteLLM.

## thainan-agentes-ponte

### 1.0.1 — 2026-11-19

- Tag: `thainan-agentes-ponte-v1.0.1`.
- O que mudou: a ponte tira do embrulho do Nod só o pedido do dono (`currentInstruction`) antes de mandar à Frente; turno do Nod sem pedido (trabalho de fundo) vai ao modelo auxiliar em vez de acionar os agentes; repasse auxiliar ignora quando o Nod fecha a conexão antes do fim.
- Como desfazer: voltar `server.py` à tag `thainan-agentes-ponte-v1.0.0` e reiniciar o app.

### 1.0.0 — 2026-11-19

- Tag: `thainan-agentes-ponte-v1.0.0`.
- O que mudou: app novo. Ponte OpenAI `/v1/chat/completions` → Responses API do Langflow (flow Frente da "API de agentes"), modelo `agentes-nonve`, para usar no Nod como conexão OpenAI-compatible. Pedidos sem ferramentas (tarefas auxiliares do Nod) vão ao LiteLLM (`gemini-3.8-flash-high`). Só biblioteca padrão do Python; `server.py` baixado do repo na partida, com cache em `data/cache`. Chave do cliente = senha do app; `LANGFLOW_API_KEY` e `LITELLM_KEY` só no ambiente personalizado do Umbrel. Porta 8644 na LAN (status); rede interna `thainan-agentes-ponte_web_1:8645`.
- Como desfazer: desinstalar o app e remover a conexão no Nod (Settings > Models > Manage).

## thainan-treg

### 0.31.0 — 2026-11-19

- Tag: `thainan-treg-v0.31.0`.
- O que mudou: app novo. treg (tools-registry 0.31.0, Superdesign) instalado do PyPI num venv em app-data na 1ª partida; SQLite em `data/treg.db`; chave Fernet derivada do APP_SEED e gravada em `data/secrets/fernet.key`; telemetria desligada (`TREG_TELEMETRY=0`, `DO_NOT_TRACK=1`); sem chaves de plataforma do treg.to, então nenhuma chamada paga do catálogo é possível; rota pública grátis `financialdatasets` liberada. Login no painel com o e-mail do nan e a senha do app como código fixo (`TREG_FIXED_LOGIN_CODES`). Porta 8640 na LAN; rede interna `thainan-treg_web_1:18790`.
- Como desfazer: desinstalar o app (apaga banco e chave; faça backup de `data/` antes).

## thainan-video-kb

### 1.16.0 — 2026-11-09

- Tag: `video-kb-v1.16.0`.
- O que mudou: texto opcional via Mercury 3 direto na Inception (`texto_url`, `texto_key`, `model_texto`), sem consumir o 9Router. Visão e Decider continuam no 9Router. Erro, timeout ou JSON inválido na Inception tenta o modelo atual do 9Router uma vez. Temperatura de 0.5 a 1.0, sem seed; teste de credencial em Configurações.
- Complemento: `esforco_texto` (`instant` por padrão; `low`, `medium`, `high` opcionais) envia `reasoning_effort` só à Inception. Título, gancho, resumo, pontos, tags, tema, texto literal da tela, links e tópicos da síntese são validados antes dos cortes; excesso pede uma reescrita, persistência ou falha usa o fallback atual sem loop.
- Verificação local: 119 testes (117 passaram, 2 pulados, nenhuma falha); smoke de um resumo com `instant`, HTTP 200 em duas requisições (uma reescrita), 1,332 s, resumo com 280 caracteres. Sem texto ou chave no relatório; produção não alterada.
- YouTube: transcrição com Whisper Large v3 Turbo na Groq (`groq_key`, `groq_model`). Áudio mp3 mono 64k; acima de 24 MB, 32k a 16 kHz; ainda maior ou falha da Groq cai no Scribe se houver chave ElevenLabs. Linhas com tempo pelos segmentos do Whisper. Teste de credencial da Groq. 125 testes (2 pulados); smoke real com áudio de 7 s em 0,44 s.
- Como desfazer: apagar a chave da Inception no formulário (`-`) para voltar ao fluxo anterior, ou voltar a `video-kb-v1.15.0`.

## thainan-videokb (Selah)

### 0.10.3 — 2026-11-16

- Tag: `selah-v0.10.3`.
- O que mudou: rolagem mais leve. O céu animado guarda medidas em vez de reler a página a cada quadro; regras da barra de busca e da cápsula ligadas à rolagem passaram para classes no próprio topo, sem recalcular a página inteira; mais seletores `:has()` trocados por classes; redimensionamento com espera curta. Visual igual ao 0.10.2. Medido no teste (1440 px): recálculo durante a rolagem de cerca de 3 s para 0,7 s; rolagem de 2 para 7 a 10 quadros por segundo nessa rodada (a rolagem varia muito entre rodadas).
- Como desfazer: voltar a `selah-v0.10.2`.

### 0.10.2 — 2026-11-16

- Tag: `selah-v0.10.2`.
- O que mudou: desempenho. Regras CSS com `:has()` que forçavam recálculo da página inteira a cada mudança viraram classes (ranking dos comentários, filtro da busca, lightbox, editor, composer); regras mortas herdadas do mymind saíram. Fim do loop que reescrevia rótulos em letras estilizadas, observador de tema mais leve, emojis sem 404 e capas do Product Hunt pela CDN com reserva local. Medido na produção (1440 px): carga de 42 s para 10 s, tela parada de 1 para 26 quadros por segundo, rolagem de 1 para cerca de 10.
- Como desfazer: voltar a `selah-v0.10.1`.

### 0.10.1 — 2026-11-13

- Tag: `selah-v0.10.1`.
- O que mudou: linha do tempo da ficha virou faixa de capítulos (um por ponto-chave), com quadros inclinados, nota em Ginto com seta e régua de miniaturas (arrastar ou passar o mouse desliza a faixa; tocar no quadro leva o vídeo ao segundo; o vídeo tocando acompanha). A IA só diz a que ponto pertence cada quadro e encurta a legenda (rota `/selah/capitulos`, cache em `estado/capitulos.json`); sem IA, divide por tempo. Pontos-chave recolhíveis acima de três, com "Ver todos (N)".
- Como desfazer: voltar a `selah-v0.10.0`.

### 0.10.0 — 2026-11-12

- Tag: `selah-v0.10.0`.
- O que mudou: comentários no card (resumo do público, perguntas por sentido respondidas com vídeo e comentários, pódio dos 3 mais relevantes, posturas Confirma/Acrescenta/Contesta, "Ler tudo" com desfoque); dados coletados de 11 reels em `dados/coment.json`, anexados pelo id do reel. Ficha com pontos-chave em linha do tempo, céu atrás dos comentários, emojis estilo iOS. Computador (≥1200 px): três cards de vidro (vídeo, ficha, comentários) sobre o céu, com desfoque nas bordas do scroll. Player com onda removido (vídeo usa os controles nativos). Retalho e Pavio saem do menu; tema Duna fixo. Leitor devolve o ícone do app (AlternativeTo).
- Como desfazer: voltar a `selah-v0.9.0`.

### 0.9.0 — 2026-11-11

- Tag: `selah-v0.9.0`.
- O que mudou: visual "Copilot" vira o padrão (`?copilot=0` desliga): trilho lateral fino com ícones, busca grande com Rápida e Por sentido (IA escolhe os salvos pelo assunto, `/search?modo=sentido`), celular no mesmo padrão. Tema Duna. Tipografia Ginto. Papiro: Product Hunt (Hoje, Ontem, Semana, Mês, Lançamentos) ao lado do AlternativeTo; as outras 12 fontes deixam de ser coletadas (histórico preservado). Leitor ganha `/producthunt` e baixa também `producthunt.py`; cache em `PH_CACHE_DIR`.
- Como desfazer: voltar a `selah-v0.8.3`.

### 0.8.3 — 2026-11-09

- Tag: `selah-v0.8.3`.
- O que mudou: no Papiro, tradução e resumo em pt vão ao Mercury 3 (modo instant) quando a config do Video KB tem a chave da Inception (`texto_key`); falha cai nos modelos do 9Router. Filtro por interesse (Decider) segue no 9Router.
- Pacote: 0.8.2 com `novas.js` novo (14 partes).
- Como desfazer: voltar a `selah-v0.8.2`.

## thainan-openbot

### 0.64.0-r7 — 2026-11-08

- Tag: `thainan-openbot-v0.64.0-r7`.
- O que mudou: md ask mais rápido (Qwen via Cerebras 9Router e reserva Gemini).
- Como desfazer: voltar a `thainan-openbot-v0.64.0-r6`.

### 0.64.0-r6 — 2026-11-08

- Tag: `thainan-openbot-v0.64.0-r6`.
- O que mudou: md mais confiável (tela vazia código 4, ask via Gemini 9Router, skills e troca_fabrica).
- Como desfazer: voltar a `thainan-openbot-v0.64.0-r5`.

### 0.64.0-r5 — 2026-11-08

- Tag: `thainan-openbot-v0.64.0-r5`.
- O que mudou: regra única para o ESCALAR do decide em todos os textos dos agentes. Decisão difícil de desfazer vai ao conselho; decisão do dia a dia, ao modelo grande de raciocínio. O Nan só é perguntado se o conselho também ficar com confiança baixa ou se a ação for destrutiva. Cópias de fábrica antigas trocadas por sha256 e edição do Nan preservada.
- Como desfazer: voltar a `thainan-openbot-v0.64.0-r4`.

### 0.64.0-r4 — 2026-11-08

- Tag: `thainan-openbot-v0.64.0-r4`.
- O que mudou: skills conselho, decide e moondream também em `~/.agents/skills` (o Chefe passa a achar o conselho) e os 4 casos do conselho no bloco gerenciado do `AGENTS.md`.
- Como desfazer: voltar a `thainan-openbot-v0.64.0-r3`.

### 0.64.0-r3 — 2026-11-08

- Tag: `thainan-openbot-v0.64.0-r3`.
- O que mudou: novo trio padrão do conselho (Gemini 3.8 Flash High presidente, gpt-oss-120b, Qwen 3.8 27B).
- Como desfazer: voltar a `thainan-openbot-v0.64.0-r2`.
