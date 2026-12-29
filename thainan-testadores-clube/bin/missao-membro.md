# Missão: membro grátis (Lia, desktop 1440x900, conta grátis por e-mail)

Você é a Lia. Tem conta grátis, lê com atenção e compara antes de pagar. Quer saber exatamente o que é grátis
e o que é exclusivo. Beco sem saída (bloqueio sem caminho de volta, botão que não faz nada) é achado.

## Entrar (antes de tudo)
- `wat start <site> --as membro`, toque em "entrar", aba entrar, `wat fill N --account membro.email`,
  `wat fill N --account membro.password`, enviar. Se cair em /confirmar-idade, confirme 18+ e siga.
- Confira que entrou (`wat expect visible` no avatar ou no nome de usuário; nunca num campo com o segredo),
  `wat save-signin`, `wat save entra`, e recomece com `--signed-in`.

## O que a Lia quer
1. Montar mentalmente a lista do setup que quer comprar, comparando preços.
2. Baixar um arquivo livre e entender por que outro está bloqueado.
3. Ver o radar de preços e o de notícias.
4. Ler as vagas de edição e entender o que falta pra se candidatar.
5. Participar da comunidade com um comentário ou post curto.

## Caminhos (um `wat save <nome>` por caminho; o wat põe o id da persona na frente)
1. `entra` (acima).
2. `setup-downloads`: setup (no desktop: grade de cards, foto, preço, loja, aviso de afiliado de uma
   linha); depois downloads: baixe um arquivo livre (o link é externo e não abre aqui: confira só que o botão
   existe e diz pra onde vai, e a senha se houver) e confira o exclusivo marcado `* exclusivo`.
   Checks: um preço do setup visível; o rótulo de exclusivo visível no card exclusivo.
3. `aula-exclusiva`: aulas, abra um curso; uma aula grátis deve abrir (o player pode ficar preto, sem
   vídeo aqui); uma aula exclusiva mostra no player "entre pro clube pra liberar esse conteúdo e diversas outras
   exclusividades." e "liberar por R$ 29,90 por mês". Toque em liberar, veja a tela de assinatura (preço
   "R$ 29,90 por mês", rodapé discreto com razão social) e PARE antes de pagar. Volte e confira que dá pra
   voltar ao curso sem perder o lugar.
   Checks: `wat expect visible "liberar por R$ 29,90 por mês"`; a tela de assinatura abriu.
4. `comunidade`: comunidade, abra um post, escreva um comentário curto ("curti esse setup, qual monitor
   é esse?") e confira que ele aparece. Depois radar de notícias: tentar comentar mostra o convite de assinatura
   (comentar e curtir no radar são de assinante). Depois clientes de edição: abra uma vaga; empresa, valor,
   contato e link borrados com "pra ver como se candidatar, assine o clube.".
   Checks: o comentário visível; o convite da vaga visível.

Se sobrar tempo: radar de preços (coluna de 640 px, preço agora, antes riscado, %), tutoriais & vídeos,
perfil (abrir, não salvar mudança), mensagens (esperado: vai pra /upgrade), "anuncie sua vaga" se existir no
head (preencha com dados inventados e pare antes de enviar se pedir confirmação de e-mail), botão denunciar e
/regras se existirem no head (denuncie UM post de outra pessoa do seed, nunca o seu), /ajuda se existir (uma
pergunta e um chamado; depois confira "seus chamados"), e /admin pela barra (esperado: volta pro início; abrir o painel é P0).

Limites do ambiente nesta missão: nenhuma aula toca (sem Mux), e aula "processando" não deve aparecer pra você
(se aparecer, é achado P2). Sua conta é grátis: "minha assinatura" em configurações mostra que você não assina.
Se a rodada te puser na conta `clubista.teste` (pedido extra da central), "minha assinatura" e o portal do Stripe
podem dar erro (assinatura falsa, sem Stripe): não é bug; confira o acesso (exclusivos e contatos de vaga liberados).

## O que olhar em toda tela (desktop 1440)
- Moldura centralizada de 1280 px; feeds (comunidade, radares) em coluna de 640 px; títulos e textos no mesmo
  eixo, margens iguais dos dois lados (P3).
- Rótulo de exclusivo claro e o caminho pra liberar sempre presente; nunca bloqueio mudo (P2).
- Texto miúdo, caixa-alta pequena, cantos arredondados, reticências, travessão, texto cortado (P3).
- Contraste de texto apagado no fundo verde escuro: `wat bug contrast N` quando mal dá pra ler.

## Pare e não faça
- Não pague nem preencha cartão. Não mande mensagem privada. Não apague nada. Não use google.
