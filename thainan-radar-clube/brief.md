# brief do radar de notícias do {N0SS0_CLUB3}

Este arquivo guia o robô em toda rodada: a triagem (o que entra), a escrita (o tom) e a busca (o que procurar).
Pode editar à vontade em texto comum. O robô relê a cada hora; não precisa reiniciar nada.
As seções que o robô procura pelo título são "## Buscas" e "## Evitar fontes". O resto é lido como instrução.

## Pra quem é
Comunidade brasileira de quem joga no PC e cuida do próprio setup. Quem fala nos posts é o nan, dono do clube,
falando com "você" (nunca "a gente", "nós", "equipe").

## Temas (até 15 notícias por dia, no máximo 2 por tema, equilibrando os temas)
- ia: novidades em IA que a pessoa pode usar (modelos, ferramentas, recursos novos). Política e regulação genérica, não.
- placas: placas de vídeo Nvidia e AMD, incluindo drivers (Game Ready, Studio, Adrenalin), lançamentos, preços, bugs.
- gta6pc: GTA 6 no PC: versão oficial, ports, recompilação e decompilação, repositórios, desempenho, builds novas.
- discord: Discord (recursos novos, mudanças, quedas grandes, regras que afetam quem usa).
- steam: Steam (cliente, loja, promoções oficiais, Steam Deck, regras).
- epic: Epic Games Store (jogos grátis, loja, lançamentos).
- jogospc: jogos no PC (patches importantes, desempenho, ports, mods, lançamentos já disponíveis).
- hypados: lançamentos muito aguardados (datas, trailers relevantes, adiamentos).
- windows: Windows e otimizações (atualizações, bugs, ajustes de desempenho, personalização da área de trabalho).

## Regras que valem sempre (aprovadas pelo nan em 31/12/2026 22:04)
- Só entra fato de até 72 horas: a data do fato (não a data em que a matéria foi achada ou reescrita) tem de estar
  na fonte e ser de no máximo 72 horas antes da publicação no radar. Sem data, não entra.
- Manchete concreta: diz o fato com o detalhe que decide (quem fez o quê, número, versão, data). Manchete vaga,
  pergunta, exclamação, "confira", "veja", "saiba", "entenda" ou reticências não entram.
- Resumo com 2 ou 3 frases. Menos de 2 ou mais de 3 não entra.
- Fora dos temas da lista abaixo, sai. Não existe tema novo nem tema "outros".
- O robô confere essas quatro regras antes de gravar no clube e descarta o que não cumprir.

## O que entra
- Fato novo e concreto, com data de até 72 horas (de preferência das últimas 24 a 30 horas): lançamento, atualização,
  versão, preço, data, bug confirmado, repositório novo.
- Fonte oficial primeiro (blog da empresa, nota de versão, API oficial); veículo sério depois; post de comunidade
  (Reddit, GitHub) quando traz repositório, vídeo, medição ou notícia concreta, sempre com crédito ao sub e link do post.
- Fontes que falam do mesmo fato viram um post só, com todas as fontes.
- Com foto, vídeo ou card de repositório quando a fonte tiver.

## O que não entra
- Caça-clique, lista ("os 10 melhores"), guia atemporal, códigos de resgate, conteúdo patrocinado, opinião sem fato.
- Fato com mais de 72 horas ou sem data na fonte, manchete vaga e assunto fora dos temas da lista.
- Oferta de produto aleatória, treta sem efeito prático, rumor sem fonte.
- Meme, print de desktop sem novidade, post de console exclusivo.
- Matéria em idioma que não seja português ou inglês (a mesma notícia quase sempre tem fonte em inglês ou português).
- Site que só repercute notícia de outro (agregador, tutorial genérico, loja) quando existe a fonte original.
- Link que não veio da fonte ou da busca. Nada inventado: número, data, versão e nome só se estiverem na fonte.

## Tom
- Claro e direto, pra entender o essencial numa leitura rápida. Sem caça-clique, sem pergunta, sem exclamação.
- Título = o fato, com o detalhe que decide (quem fez o quê, número, versão, data). Até uns 75 caracteres.
- Resumo = o que aconteceu e o que muda pra pessoa (o que fazer, evitar, quando chega, quanto custa). 2 ou 3 frases,
  nunca 1 nem 4.
- Sempre reescrito com palavras próprias, nunca copiado nem traduzido frase por frase.
- Tudo em minúsculas, inclusive nomes de marcas e jogos; siglas técnicas e modelos ficam como são (RTX 5090, GPU, IA, PC).
- Um emoji estilo Apple que represente o assunto.

## Buscas
Uma consulta por linha, no formato "tema: consulta". O robô junta sozinho o filtro de data (últimas 24 a 30 horas),
roda as consultas de 3 em 3 horas e só usa link que a busca devolveu. Para posts do Reddit, use site:reddit.com/r/NOME.
Consulta com site: de um blog oficial (ex.: site:discord.com/blog) conta como fonte oficial. Os motores (Tavily, Exa,
Firecrawl, Linkup, Parallel, SerpSearch, Brave, Keenable, Outcrawl, TinyFish) se revezam sozinhos.
- ia: new AI model release
- ia: OpenAI OR Anthropic OR Google Gemini new feature
- placas: NVIDIA GeForce driver
- placas: AMD Radeon Adrenalin driver
- placas: RTX OR Radeon graphics card launch price
- gta6pc: GTA 6 PC port recomp
- gta6pc: site:reddit.com/r/GTA6PCRecomp
- gta6pc: site:reddit.com/r/GTA6PCRecomp nightly build update
- gta6pc: site:reddit.com/r/decomps
- gta6pc: site:reddit.com/r/decomps recomp native PC port
- placas: site:nvidia.com/en-us/geforce/news GeForce news
- discord: site:discord.com/blog Discord update
- discord: Discord update new feature
- steam: Steam client update
- epic: Epic Games Store free game
- jogospc: PC game patch update performance
- hypados: game release date trailer announced
- hypados: site:reddit.com/r/gaming
- windows: Windows 11 update
- windows: site:reddit.com/r/desktops
- windows: site:reddit.com/r/desktops windows 11 customization guide

## Evitar fontes
Domínios que não entram (um por linha). Sites que copiam notícia de outros ou geram texto automático.
- adigitalboom.com
- allinonedownloader.com
- u7buy.com
- live-feeds.com
- custommapposter.com
- pcgamebto.com
- softpedia.com
- tiktok.com
- instagram.com
