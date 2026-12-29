# O que é comportamento esperado no clube (vale pras 3 personas)

Fonte: base clube/roost-base 5a43f87 (29/12 01:09), arquivos clube-app/src/App.tsx, components/navigation/items.ts,
components/auth/ProtectedRoute.tsx e os textos do código; decisões do dono até 29/12. Quando a PR testada mudar
alguma coisa daqui de propósito, o texto da PR (foco) vence esta lista.

## 1. O ambiente
- Clube LOCAL de teste, em http://localhost:8080, com dados inventados (seed). Nada aqui é produção.
- Contas de teste (você nunca vê os valores; digita pelo nome):
  - membro grátis: `wat fill N --account membro.email` e `wat fill N --account membro.password`
  - admin: `wat fill N --account admin.email` e `wat fill N --account admin.password`
  - visitante não tem conta; pra criar, usa um e-mail inventado do tipo `bruno.teste+<4 dígitos>@testadores.invalid`
    e uma senha inventada. A confirmação chega no Mailpit local; nesta missão, pare na tela de e-mail enviado.
- Nunca use "entrar com google" nem tiktok. Nunca pague: pare na tela de assinatura (checkout de teste).

### 1b. Contas do seed e o que é limite do ambiente (central 29/12 02:49)
Contas do banco local (work/seed/contas.md; senhas nunca aparecem): `membro.gratis` (conta grátis, 18+), `admin.teste`
(admin sem 2FA), `moderador.teste`, `clubista.teste`, `novo.cadastro`. O que é ESPERADO aqui e não vira achado:
- O clubista é falso: tem `membership_type premium` e uma linha `active` em stripe_subscriptions que não existe no
  Stripe. Por isso "minha assinatura" (em /settings) e o portal do Stripe podem dar erro ou não abrir pra ele. Não é bug.
  O que vale testar com o clubista é o acesso: exclusivos liberados, contato e link das vagas à vista, curso em andamento.
- Nenhuma aula toca: os playback ids do Mux são inventados e não há Mux aqui. Player preto, sem miniatura, girando
  ou com "erro ao carregar vídeo" não é bug. O que vale é o que fica EM VOLTA do player: bloqueio certo pra cada papel,
  título, "/02 de 11", abas, caminho de volta.
- Aula "processando" (vídeo ainda não pronto no Mux) aparece SÓ pro admin (e moderador do espaço), marcada como
  processando. Pro admin isso é esperado. Visitante, conta grátis ou clubista vendo aula "processando" é achado (P2).
- `novo.cadastro` não confirmou a idade (18+): não vê aulas nem tutoriais (o clube pede /confirmar-idade). É o portão
  de idade funcionando, não bug. Só é achado se essa conta abrir aula sem passar pela confirmação (P1).

## 2. Menu (ordem exata, minúsculo)
início (/) · comunidade (/comunidade) · aulas (/classrooms) · tutoriais & vídeos (/tutoriais) · radar de preços
(/radar-precos) · setup (/setup) · downloads (/downloads) · radar de notícias (/radar) · clientes de edição (/mercado).
Admin e moderador veem também "painel do admin" (/admin) e "membros" (/members). Termos, privacidade e contato
ficam no fim do menu (com as PRs #200 e #209: "ajuda · regras · termos · privacidade · contato", espaçamento igual). No topo: um botão só, "entrar" (nome acessível "entrar ou criar conta"); logado vê o avatar.
Busca: campo "pesquisar".
- /feed e /explore levam pra /comunidade; /ofertas leva pra /radar-precos (redirecionamento esperado).
- A aba se chama "aulas", mas lá dentro continua "curso": "11 aulas", "/02 de 11", "curso concluído". Isso é certo.

## 3. Quem vê o quê (bloqueios por papel)
| tela | visitante (sem conta) | conta grátis | admin |
| --- | --- | --- | --- |
| início / | navega; exclusivo aparece escurecido com `* exclusivo` | igual | sem rótulo de bloqueio |
| comunidade /comunidade, /post/:id | lê texto de post grátis; comentar, curtir, seguir, postar abrem o cadastro | comenta e posta | tudo + moderar |
| aulas /classrooms/:slug | vê a lista; ao abrir aula abre o cadastro | aula grátis abre; exclusiva mostra no player "entre pro clube pra liberar esse conteúdo e diversas outras exclusividades." + "liberar por R$ 29,90 por mês" | abre tudo |
| tutoriais & vídeos /tutoriais | igual a aulas | igual a aulas | abre tudo |
| radar de preços /radar-precos | aberto, sem curtir/comentar | aberto | aberto |
| setup /setup | aberto | aberto | aberto |
| downloads /downloads | vê os cards; baixar abre o cadastro | baixa os livres; exclusivo fica marcado ("* exclusivo", "arquivos exclusivos") | baixa tudo |
| radar de notícias /radar | lê; curtir/comentar pedem conta ("pra comentar, crie sua conta e assine o clube.") | lê; comentar e curtir são de assinante | não testar (a confirmar no servidor, pode_ver_exclusivo) |
| clientes de edição /mercado, /mercado/:id | vê título, tipo, nível, brasil/gringa, data e descrição; empresa, valor, contato e link vêm borrados; "pra ver como se candidatar, crie sua conta e assine o clube." | mesmos borrões; "pra ver como se candidatar, assine o clube." | vê tudo em /admin/oportunidades; em /mercado não reportar borrão como bug |
| membros /members | abre por link direto | abre | no menu |
| perfil, configurações /profile, /settings | levam ao login e voltam pro mesmo ponto depois | abrem | abrem |
| mensagens /messages | login | vai pra /upgrade (só assinante) | conforme assinatura da conta |
| painel /admin/* | volta pro início | volta pro início | abre |
| ajuda /ajuda (PR #200) | aberta: pergunta com resposta automática, "perguntas comuns", "abrir chamado" pedindo o e-mail | igual, chamado com o e-mail da conta e lista "seus chamados" | abre |
| regras /regras (PR #209) | aberta, no fim do menu ("ajuda · regras · termos · privacidade · contato") | aberta | aberta |
| denunciar (PR #209, em post e comentário da comunidade e do radar) | NÃO aparece | aparece só em conteúdo de outra pessoa; modal com motivo fixo; "recebi. vou dar uma olhada."; depois "denunciado" | aparece; item escondido mostra "escondido. só o autor e a moderação veem isso." |
| /admin/moderacao (#209) e /admin/chamados (#200) | volta pro início | volta pro início | abre; moderação nunca bane sozinha ("banir é com o admin.") |
| cortesia em /admin/users (PR #202) | - | "minha assinatura" mostra a cortesia e a data de fim (ou "sem data pra acabar") se o admin der | "dar cortesia": por 30 dias, por 1 ano ou sem fim |
| configurações de curso /classrooms/:slug/settings | login ou "você não tem permissão pra editar esta sala" | "você não tem permissão pra editar esta sala" | abre (só ler) |
| showcase /showcase/* | desligado: página não encontrada | idem | idem |
- Telas marcadas com PR só existem no head daquela PR. Se o clube local foi montado de outro head e a rota não
  existe, não é bug.
- Depois de entrar ou criar conta a partir de um bloqueio, o clube volta pro mesmo ponto (só destinos internos).
- Conta nova pode passar por /confirmar-idade (18+). É esperado; confirme e siga.
- Admin pode cair no pedido do código do autenticador (2FA). Se pedir código, pare: é limite do ambiente.

## 4. Copy (como o clube fala)
- Tudo minúsculo, primeira pessoa do dono, com "você"/"te". Nunca "a gente", "nós", "nossa equipe", "o suporte".
  Exceções aceitas: a marca "nosso clube" e "nosso segundo robô" no radar de notícias.
- Proibido e vale reportar: travessão (—), reticências (... ou …) e texto cortado com "…", Title Case, caixa-alta
  pequena, "em breve, para assinantes", "a assinatura é opcional", rótulo "gratuito".
- Preço anunciado sempre "R$ 29,90 por mês".
- Aba sem conteúdo mostra aviso curto de "o primeiro sai em breve" com o tema (ex.: "o primeiro curso sai em breve,
  e é de edição de vídeo.").
- Saudação do início muda pela hora do aparelho: "bom dia" (05-11:59), "boa tarde" (12-17:59), "boa noite" (18-04:59),
  com o emoji de aceno.
- Setup tem um aviso de afiliado de uma linha antes do primeiro link de loja.

## 5. Regras visuais (checklist do clube) e como checar com o wat
| regra | como checar | gravidade típica |
| --- | --- | --- |
| alvo de toque >= 44x44 px em botões e links soltos (link dentro de frase fica fora) | o tamanho aparece na lista como `(small target WxH)` ou no `wat expect size N`/`wat bug size N`; o wat reprova abaixo de 24 px, mas o clube exige 44: entre 24 e 43 px reporte com a medida | P3 (P2 se for o botão principal da persona) |
| texto >= 14 px | só pelo print; reporte quando o texto for visivelmente menor que o corpo e diga "suspeita, medir" | P3 |
| sem caixa-alta pequena (rótulo todo em MAIÚSCULAS miúdas) | print | P3 |
| cantos retos (nada de pílula, botão redondo, card arredondado; avatar também é quadrado) | print | P3 |
| sem rolagem lateral em 390 | a linha de rolagem da página diz que dá pra rolar pro lado, ou `wat scroll right` mexe a página | P2 |
| nada cortado (texto, botão, card, imagem); o pedaço do próximo card num carrossel é proposital | print | P2/P3 |
| títulos e blocos no mesmo eixo, margens iguais dos dois lados | print | P3 |
| rodapé discreto: dentro do clube os links legais ficam no fim do menu; só no acesso (/login, /signup), no modal de entrar, na compra (/upgrade, /assinar) e em aula em foco aparece um parágrafo de 14 px, branco meio apagado, com razão social, CNPJ e três links | print; reprovação é o rodapé ANTIGO em bloco (razão social + CNPJ + links + e-mail empilhados) dentro das telas comuns | P2 |
| emojis estilo Apple; marcadores de lista são o asterisco lima `*`, não bolinha | print | P3 |
| contraste | `wat bug contrast N` em texto que você mal consegue ler | P2/P3 |

## 6. Gravidade
P0 quebra o site, perde dado ou fura segurança (ex.: visitante vê contato/link de vaga ou baixa arquivo exclusivo).
P1 impede o objetivo da persona. P2 atrapalha, tem contorno. P3 detalhe visual ou de texto.
Vazamento de exclusivo (dado que devia ficar escondido aparece no texto, na lista do wat ou na rede) é sempre P0.
