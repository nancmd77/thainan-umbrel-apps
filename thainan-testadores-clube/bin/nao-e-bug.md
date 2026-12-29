# Não é bug (não reportar como problema do clube)

Antes de chamar algo de problema, confira esta lista. Se o que você viu está aqui, cite numa linha em
"limites do ambiente" ou "comportamento esperado" no fim do relatório, sem gravidade. Se você acha que
o item daqui está errado mesmo assim (ex.: o rótulo some, o borrão deixa ler o dado), aí sim reporte,
explicando por que passa do esperado.

## Decisões do clube (intencional)
1. Conteúdo exclusivo aparece pra visitante e conta grátis, ESCURECIDO e marcado `* exclusivo`. Ver e não abrir é o desenho (não existe vitrine; é o mesmo clube com partes bloqueadas).
2. Ao abrir aula, tutorial, download, comentar, curtir, seguir ou postar sem conta, abre o cadastro/entrar. É o caminho esperado do visitante, não um bloqueio indevido.
3. Vagas: empresa, valor, contato e link aparecem BORRADOS pra quem não assina (o dado nem vem do servidor; é um placeholder desfocado). O resto da vaga é legível.
4. Player de aula exclusiva mostra "entre pro clube pra liberar esse conteúdo e diversas outras exclusividades." e "liberar por R$ 29,90 por mês".
5. Rodapé com razão social e CNPJ aparece SÓ no acesso (/login, /signup, senha), no modal de entrar, na compra (/upgrade, /assinar) e em aula em foco, como um parágrafo pequeno e apagado. Dentro das telas comuns, os links legais ficam no fim do menu. A falta de rodapé numa tela comum não é bug.
6. Tudo em minúsculas e na primeira pessoa do dono ("te mando", "eu separei"). "nosso clube" e "nosso segundo robô" são aceitos.
7. A aba se chama "aulas", mas dentro dela continua "curso" e cada vídeo é uma "aula" ("11 aulas", "/02 de 11").
8. /feed e /explore levam pra /comunidade; /ofertas leva pra /radar-precos.
9. Aba sem conteúdo mostra só um aviso curto "o primeiro ... sai em breve" com o tema.
10. Num carrossel, o pedaço do próximo card na borda é proposital.
11. Radar de preços não tem curtir, comentar nem filtro nesta versão.
12. Radar de notícias: só assinante comenta e curte; conta grátis vê o convite.
13. Setup: item sem preço novo mostra "preço de DD/MM"; tíquete de % de desconto e preço "de" só aparecem com histórico (14 dias) e queda de 5% ou mais. Sem tíquete não é bug.
14. Mensagens (/messages) é de assinante: conta grátis vai pra /upgrade; visitante vai pro login.
15. Perfil e configurações sem conta levam ao login e voltam depois.
16. Ranking (/leaderboard) fica fora do menu e desligado em produção; no clube local pode abrir ou dar página não encontrada, conforme o build. Showcase, roadmap, sala ao vivo, agenda e ativações também estão desligados. Nenhum desses é caminho a testar.
17. Login só por e-mail (e google, que os testadores não usam). Não há "entrar com tiktok", e isso é certo.
18. Conta nova pode cair em /confirmar-idade (18+); admin pode cair no pedido de código do autenticador. Esperado.
19. Moderador que abre /admin vai pra /admin/content.
20. A saudação do início (bom dia / boa tarde / boa noite) segue o relógio do navegador de teste, que pode não estar no horário de São Paulo. Só reporte se a saudação não bater com a hora do próprio navegador.
21. Asterisco lima `*` como marcador de lista e selo de assinante em estrela lima são o desenho, não erro de ícone.

## Limites do ambiente de teste
22. Dados fictícios: nomes, @, preços, datas, vagas, posts e arquivos são inventados. Preço estranho, nome repetido, texto de exemplo ou e-mail @testadores.invalid não é bug de conteúdo.
23. Sem vídeo: Mux e YouTube não carregam aqui. Player preto, sem miniatura ou "erro ao carregar vídeo" não é bug.
24. Sem internet: fotos de lojas, avatares externos, links de lojas, transfer.it, embeds do X/Threads e fontes externas não abrem. Imagem quebrada vinda de fora não é bug.
25. Atualização ao vivo (realtime), envio de arquivo (storage) e notificações em tempo real não funcionam aqui.
26. O e-mail de confirmação de cadastro e de senha não chega pra você. Pare na tela que pede pra conferir o e-mail.
26b. (central 29/12 03:09) No ambiente local nenhum e-mail sai de verdade: redefinir senha, confirmação de cadastro e link mágico vão pra um SMTP falso (mailpit), seja qual for o domínio do endereço (use sempre @testadores.invalid nos testes). Pare na tela de "e-mail enviado" / "confere seu e-mail"; não receber o e-mail não é bug. Só é achado se a tela de "e-mail enviado" não aparecer, mostrar erro ou ficar em inglês.
27. Checkout de assinatura é de teste e não completa. Pare antes de pagar.
28. Velocidade: o clube roda numa máquina compartilhada. "carregando" por alguns segundos não é bug; só reporte espera acima de 15 s numa tela, com a medida.
29. Erros no console sobre recursos de fora (mux, fontes, imagens de lojas, analytics) vêm da falta de internet.
35. Clubista falso (central 29/12 02:49): a conta `clubista.teste` tem assinatura `active` só no banco local, sem Stripe. "minha assinatura" em /settings e o portal do Stripe dando erro, carregando sem fim ou não abrindo pra ela NÃO é bug. Acesso errado do clubista (exclusivo bloqueado, contato de vaga borrado) continua sendo achado.
36. Player que não toca (sem Mux, playback ids inventados) não é bug pra nenhum papel, inclusive admin e clubista. Bloqueio errado em volta do player continua sendo achado.
37. Aula marcada "processando" visível pro admin (ou moderador do espaço) é esperado. Só é achado se aparecer pra visitante, conta grátis ou clubista.
38. A conta `novo.cadastro` não confirmou a idade: não ver aulas e cair em /confirmar-idade é o portão de idade funcionando. Só é achado se ela abrir aula sem confirmar.
39. Tela de PR cujo backend está em OUTRA PR (conferido nos heads de 29/12): /ajuda e /admin/chamados (#200, head 14bc73b) chamam /api/suporte, que só existe na #198; denunciar e /admin/moderacao (#209, head 7746418) chamam /api/moderacao, que é da #205. Se a rodada subiu só o head da tela, "não consegui carregar as perguntas comuns.", "não consegui carregar os chamados.", "não consegui carregar a moderação." ou "não consegui enviar agora. tente de novo." são limite do ambiente (anote em "limites"). Só viram achado quando o clube local tiver as duas PRs juntas.

## Armadilhas de medida (já geraram alarme falso)
30. `text-xs` no clube é 14 px, não 12. Não chame texto de "12 px" sem medida.
31. O wat reprova alvo abaixo de 24 px; a regra do clube é 44 px. Entre 24 e 43 px reporte como P3 com a medida, não como falha do wat.
32. Barra fixa aparecendo no meio de um print de página inteira é artefato da captura, não do site.
33. Captura logo depois de rolar pode sair com faixa vazia; olhe de novo (`wat look`) antes de reportar tela em branco.
34. Mock/seed pode juntar coisas que o banco real separa (ex.: perfil com post de outra pessoa). Se o defeito só faz sentido com dado inventado, marque "pode ser do seed".
