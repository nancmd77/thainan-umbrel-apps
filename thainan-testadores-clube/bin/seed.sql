-- Dados FICTÍCIOS pt-BR do clube local dos testadores. Só roda no banco descartável do app thainan-testadores-clube.
-- Cada bloco é um comando separado: se um falhar (coluna mudou num head novo), os outros seguem e o erro fica no log.
\set ON_ERROR_STOP 0
SELECT set_config('t.admin', :'admin', false), set_config('t.membro', :'membro', false), set_config('t.assinante', :'assinante', false);

-- perfis: idade confirmada (cadastro 18+), papéis e nomes
UPDATE public.profiles p SET age_confirmed_at = now() FROM auth.users u WHERE u.id = p.id;
UPDATE public.profiles p SET role = 'admin', bio = 'editor, faço live de gta no pc' FROM auth.users u
 WHERE u.id = p.id AND u.email = current_setting('t.admin');
UPDATE public.profiles p SET bio = 'montando meu primeiro pc gamer', location = 'são paulo' FROM auth.users u
 WHERE u.id = p.id AND u.email = current_setting('t.membro');

-- grupos: espaço da comunidade, tutoriais abertos, curso exclusivo
INSERT INTO public.groups (id, name, slug, description, created_by, content_kind, is_private, is_premium)
SELECT 'c0000000-0000-4000-8000-000000000001', 'mostre seu setup', 'mostre-seu-setup', 'poste foto do seu setup e conta o que tem nele.', p.id, 'community', false, false
  FROM public.profiles p JOIN auth.users u ON u.id = p.id WHERE u.email = current_setting('t.admin') ON CONFLICT DO NOTHING;
INSERT INTO public.groups (id, name, slug, description, created_by, content_kind, is_private, is_premium)
SELECT 'c0000000-0000-4000-8000-000000000002', 'otimização do windows', 'otimizacao-do-windows', 'tutoriais curtos pra deixar o pc mais leve pra jogar e editar.', p.id, 'tutorials', false, false
  FROM public.profiles p JOIN auth.users u ON u.id = p.id WHERE u.email = current_setting('t.admin') ON CONFLICT DO NOTHING;
INSERT INTO public.groups (id, name, slug, description, created_by, content_kind, is_private, is_premium)
SELECT 'c0000000-0000-4000-8000-000000000003', 'edição de vídeo do zero', 'edicao-de-video-do-zero', 'do primeiro corte ao primeiro cliente.', p.id, 'course', false, true
  FROM public.profiles p JOIN auth.users u ON u.id = p.id WHERE u.email = current_setting('t.admin') ON CONFLICT DO NOTHING;

-- módulos e aulas do curso (vídeos fictícios: o player não carrega sem internet, é esperado)
INSERT INTO public.modules (id, group_id, title, description, display_order, created_by)
SELECT 'd0000000-0000-4000-8000-000000000001', 'c0000000-0000-4000-8000-000000000003', 'começando', 'o básico antes do primeiro corte.', 1, p.id
  FROM public.profiles p JOIN auth.users u ON u.id = p.id WHERE u.email = current_setting('t.admin') ON CONFLICT DO NOTHING;
INSERT INTO public.recordings (id, group_id, module_id, title, description, video_url, video_platform, video_id, display_order, published_by)
SELECT v.id::uuid, v.g::uuid, v.m::uuid, v.t, v.d, 'https://www.youtube.com/watch?v=' || v.vid, 'youtube', v.vid, v.o, p.id
  FROM (VALUES
   ('e0000000-0000-4000-8000-000000000001','c0000000-0000-4000-8000-000000000003','d0000000-0000-4000-8000-000000000001','escolhendo o programa de edição','qual programa usar no começo.','tst0000001a',1),
   ('e0000000-0000-4000-8000-000000000002','c0000000-0000-4000-8000-000000000003','d0000000-0000-4000-8000-000000000001','organizando o projeto','pastas, proxies e backup.','tst0000002b',2),
   ('e0000000-0000-4000-8000-000000000003','c0000000-0000-4000-8000-000000000002',NULL,'desligando apps em segundo plano','o que dá pra desligar sem medo.','tst0000003c',1),
   ('e0000000-0000-4000-8000-000000000004','c0000000-0000-4000-8000-000000000002',NULL,'overlay de fps no jogo','como ver o fps sem programa pesado.','tst0000004d',2)
  ) AS v(id, g, m, t, d, vid, o)
  CROSS JOIN public.profiles p JOIN auth.users u ON u.id = p.id
 WHERE u.email = current_setting('t.admin') ON CONFLICT DO NOTHING;

-- posts no feed e no espaço, com comentário
INSERT INTO public.posts (id, title, content, author_id, group_id)
SELECT 'f0000000-0000-4000-8000-000000000001', 'meu setup novo', 'montei ontem: ryzen 5, rtx 4060 e um monitor 165 hz. o que vocês trocariam primeiro?', p.id, 'c0000000-0000-4000-8000-000000000001'
  FROM public.profiles p JOIN auth.users u ON u.id = p.id WHERE u.email = current_setting('t.membro') ON CONFLICT DO NOTHING;
INSERT INTO public.posts (id, title, content, author_id, group_id)
SELECT 'f0000000-0000-4000-8000-000000000002', 'gta no pc travando', 'meu gta trava quando entro na cidade. já baixei a sombra pro médio e nada.', p.id, NULL
  FROM public.profiles p JOIN auth.users u ON u.id = p.id WHERE u.email = 'rafa.pc@example.com' ON CONFLICT DO NOTHING;
INSERT INTO public.posts (id, title, content, author_id, group_id, is_pinned)
SELECT 'f0000000-0000-4000-8000-000000000003', 'bem-vindo ao clube', 'aqui você pergunta sobre o seu pc, mostra seu setup e acompanha os tutoriais novos.', p.id, NULL, true
  FROM public.profiles p JOIN auth.users u ON u.id = p.id WHERE u.email = current_setting('t.admin') ON CONFLICT DO NOTHING;
INSERT INTO public.comments (id, post_id, author_id, content)
SELECT 'f1000000-0000-4000-8000-000000000001', 'f0000000-0000-4000-8000-000000000002', p.id, 'testa limitar o fps no painel da placa e vê se melhora.'
  FROM public.profiles p JOIN auth.users u ON u.id = p.id WHERE u.email = current_setting('t.admin') ON CONFLICT DO NOTHING;

-- aviso do admin
INSERT INTO public.announcements (title, content, created_by)
SELECT 'tutorial novo essa semana', 'sai na quinta o passo a passo do overlay de fps.', p.id
  FROM public.profiles p JOIN auth.users u ON u.id = p.id WHERE u.email = current_setting('t.admin');

-- radar de notícias (3 do dia)
INSERT INTO public.radar_noticias (id, dia, posicao, tema, tema_nome, titulo, resumo, emoji, conferencia_ok, publicado_em)
VALUES
 ('teste-radar-1', (now() AT TIME ZONE 'America/Sao_Paulo')::date, 1, 'jogos', 'jogos', 'patch novo melhora o desempenho em placas de 8 gb', 'a atualização reduz travadas em cidades grandes e mexe no streaming de texturas.', '🎮', true, now() - interval '2 hours'),
 ('teste-radar-2', (now() AT TIME ZONE 'America/Sao_Paulo')::date, 2, 'hardware', 'hardware', 'driver novo da placa corrige tela preta ao alternar janelas', 'o problema aparecia em quem usa dois monitores com taxas diferentes.', '🖥️', true, now() - interval '5 hours'),
 ('teste-radar-3', (now() AT TIME ZONE 'America/Sao_Paulo')::date, 3, 'edicao', 'edição', 'editor de vídeo gratuito ganha legendas automáticas em português', 'a função roda no próprio pc, sem enviar o vídeo pra nuvem.', '🎬', true, now() - interval '9 hours')
ON CONFLICT DO NOTHING;

-- radar de preços (2 ofertas fictícias; links não abrem sem internet)
INSERT INTO public.radar_precos (id, titulo, texto, emoji, tema, tema_nome, produto, loja, url, preco_centavos, preco_antes_centavos, preco_em)
VALUES
 ('teste-preco-1', 'ssd de 1 tb no menor preço', 'achei esse ssd bem abaixo do normal, serve pra jogo e pra projeto de edição.', '💾', 'armazenamento', 'armazenamento', 'ssd nvme 1 tb', 'loja exemplo', 'https://example.com/ssd-1tb', 32990, 41990, now() - interval '3 hours'),
 ('teste-preco-2', 'headset que eu uso na live', 'caiu de preço hoje, o microfone dele é o que vocês ouvem na live.', '🎧', 'perifericos', 'periféricos', 'headset usb', 'loja exemplo', 'https://example.com/headset', 19990, 24990, now() - interval '1 day')
ON CONFLICT DO NOTHING;

-- clientes de edição (vagas publicadas, com contato só pra assinante)
INSERT INTO public.oportunidades (id, titulo, empresa, tipo, descricao, requisitos, valor, formato, localizacao, status, publicada_em)
VALUES
 ('a1000000-0000-4000-8000-000000000001', 'editor de cortes pra canal de games', 'canal exemplo', 'freela', 'editar 3 cortes por semana de lives de gta, até 60 s cada.', 'premiere ou davinci', 'r$ 40 por corte', 'remoto', 'brasil', 'publicada', now() - interval '1 day'),
 ('a1000000-0000-4000-8000-000000000002', 'editor de vídeo júnior', 'agência exemplo', 'vaga', 'edição de vídeos curtos pra redes sociais de clientes da agência.', 'portfólio com 3 vídeos', 'a combinar', 'híbrido', 'são paulo', 'publicada', now() - interval '3 days')
ON CONFLICT DO NOTHING;
INSERT INTO public.oportunidade_contatos (oportunidade_id, email, instrucoes)
VALUES ('a1000000-0000-4000-8000-000000000001', 'vagas@example.com', 'mande o portfólio no e-mail com o assunto cortes.'),
       ('a1000000-0000-4000-8000-000000000002', 'rh@example.com', 'envie o link do portfólio.')
ON CONFLICT DO NOTHING;

-- download por link externo no grupo de tutoriais
INSERT INTO public.group_assets (group_id, uploaded_by, titulo, link_externo)
SELECT 'c0000000-0000-4000-8000-000000000002', p.id, 'preset de exportação pra shorts', 'https://example.com/preset-shorts'
  FROM public.profiles p JOIN auth.users u ON u.id = p.id WHERE u.email = current_setting('t.admin');

SELECT 'seed.sql terminou';
