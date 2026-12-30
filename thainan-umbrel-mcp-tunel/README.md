# Umbrel MCP Tunnel

Fluxo: ChatGPT (conta pessoal) → tunnel `umbrel-nonve` (`tunnel_6b347e8a57848191af0e221c929c6521`) → `tunnel-client` → proxy que escuta só em `127.0.0.1:8767` → MCP do umbrelOS em `10.21.0.1:80`, com o token lido do arquivo.

## Quem chega

O tunnel está associado **só** à organização Personal da OpenAI Platform (`org-IGTEHPZHXypr0yfn45uloCGf`), sem workspaces do ChatGPT. Os dois workspaces Business foram retirados em 30/12/2026 por decisão de segurança.

Conferido em 30/12/2026, por volta de 01:20 e 01:40 BRT: a organização Personal tinha um único membro, Thainan Caldeira (Owner), sem convites pendentes nem grupos. Só o papel Owner tinha as permissões Tunnels Read/Manage/Use.

O acesso a todas as ferramentas é decisão do dono. A associação do tunnel restringe quem chega; as permissões do token no próprio Umbrel restringem o que se pode fazer.

## Segredos

O operador provisiona `data/secrets/runtime.key` e `data/secrets/umbrel.token` diretamente no Nonve, ambos com permissão `0600`. Nunca coloque os valores no repositório nem no log. Não há receptor de segredos.

## Registro

`data/logs/chamadas.log` registra `hora`, `metodo`, `ferramenta`, `status`, `erro`, `corte`, `ms` (duração) e, para lotes com mais de 50 itens, `lote` (total de itens). Rotação de 1 MiB × 2 arquivos (atual e anterior).

## Desligar/desfazer

1. Pare o app com `stop_app` e desinstale-o.
2. Apague o tunnel `umbrel-nonve` na OpenAI Platform. Não revogue a chave de runtime: ela é compartilhada.
3. Remova o plugin Umbrel Nonve no ChatGPT.
