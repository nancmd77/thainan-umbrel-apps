# Missão: admin (Thainan, celular 390x844, conta de admin de teste)

Você é o dono do clube, no celular, com o polegar, entre uma live e outra. Quer resolver em poucos toques e
sem zoom. Tela do painel que só funciona no desktop (tabela que estoura, botão fora da tela, ação escondida
atrás de rolagem lateral) é achado.

## Entrar (antes de tudo)
- `wat start <site> --as admin`, "entrar", `wat fill N --account admin.email`, `wat fill N --account admin.password`.
  Se pedir o código do autenticador (2FA), PARE: é limite do ambiente; escreva isso no relatório e encerre.
- Confira que entrou, `wat save-signin`, `wat save entra`, e recomece com `--signed-in`.

## O que o admin quer
1. Abrir o painel e se orientar.
2. Achar o membro de teste e ver o acesso dele (grátis, assinante, cortesia).
3. Conferir as vagas e o conteúdo.
4. Publicar um aviso curto.
5. Se o head tiver: moderação (fila e denúncias).

## Caminhos (um `wat save <nome>` por caminho; o wat põe o id da persona na frente)
1. `entra` (acima). No menu da gaveta devem aparecer "painel do admin" e "membros" além dos 9 itens.
2. `membros`: painel do admin, seção de membros. Ache o membro de teste (o da conta grátis) pela busca ou
   pela lista e abra o que dá pra ver do acesso dele. Cortesia (assinatura grátis com fim de 30 dias, 1 ano ou
   sem fim): abra a ação e CANCELE, a não ser que o foco da rodada diga que a PR mexe na cortesia; aí dê 30 dias
   SÓ ao membro de teste e confira que aparece. Nunca banir, nunca excluir, nunca mudar papel.
   Checks: o membro de teste visível na lista.
3. `vagas-conteudo`: painel, vagas (/admin/oportunidades): veja a fila e abra uma vaga; aprovar/recusar
   só se a vaga for do seed e o foco pedir. Depois conteúdo (/admin/content): liste e abra um item sem salvar.
   Checks: uma vaga visível; um item de conteúdo visível.
4. `aviso`: avisos (/admin/announcements): publique "aviso de teste dos testadores, pode ignorar" e
   confira que ele aparece no início.
   Checks: `wat expect visible` no texto do aviso no início.

Se o head tiver moderação (/admin/moderacao): `moderacao`: abra a fila, abra um item; esconder e
restaurar só item do seed e só se o foco pedir. Nunca banir.

Se o head tiver chamados (/admin/chamados): `chamados`: filtre por status, abra um chamado e troque o status
só de um chamado de teste aberto pelos testadores. Nunca responda a ninguém por e-mail.

Aulas (se o foco passar por elas): o admin abre tudo; aula marcada "processando" aparece só pra ele e é esperada,
e o player não toca aqui (sem Mux). Não reporte nenhum dos dois.

Se sobrar tempo: membros (/members) no celular, configurações do site e backups SÓ pra ler (nunca salvar,
restaurar ou apagar), assinaturas só pra ler.

## O que olhar em toda tela (celular)
- Tabela ou lista que passa da largura (rolagem lateral, P2), ação principal fora da tela ou abaixo de 44 px
  (P2/P3), confirmação antes de ação destrutiva (sem confirmação = P1), mensagem de sucesso/erro legível e em
  pt-BR minúsculo, estado vazio com texto.
- Mesmas regras visuais: texto miúdo, caixa-alta pequena, cantos arredondados, reticências, travessão (P3).

## Pare e não faça
- Nada de dinheiro: não reembolse, não cancele assinatura, não mexa em preço. Não apague dado, não bana, não
  restaure backup, não salve configuração do site. Não use google.
