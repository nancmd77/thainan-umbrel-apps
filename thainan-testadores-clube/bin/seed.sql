-- =============================================================================
-- Seed FICTÍCIO do clube local dos testadores (projeto Testadores do clube).
-- Schema de referência: nancmd77/pagina-bio, base clube/roost-base 5a43f87 (29/12/2026),
--   clube-app/schema.sql + supabase/migrations até 20261228200000_tipo_dos_espacos.
-- Só pra banco DESCARTÁVEL (Nonve, app dos testadores, ou PGlite do validar.sh). Nunca em produção.
-- Nenhum dado real de membro: nomes, e-mails (@testadores.invalid), vagas, preços e links são inventados.
-- Senhas NÃO estão aqui: vêm do ambiente (senhas.env, fora do git) e viram bcrypt no próprio banco.
--
-- Uso (psql >= 15, por causa do \getenv):
--   set -a; . ./senhas.env; set +a
--   psql -v ON_ERROR_STOP=1 -h <db> -U supabase_admin -d postgres -f seed.sql
-- Ordem: schema.sql -> migrações >= 20261224150000 -> GoTrue no ar (migrações do auth aplicadas) -> seed.sql.
-- Tudo numa transação: ou entra inteiro ou nada. Reaplicar = banco do zero (ver README.md).
-- =============================================================================
\set ON_ERROR_STOP 1
\getenv senha_admin SEED_SENHA_ADMIN
\getenv senha_moderador SEED_SENHA_MODERADOR
\getenv senha_membro SEED_SENHA_MEMBRO
\getenv senha_clubista SEED_SENHA_CLUBISTA
\getenv senha_rafa SEED_SENHA_RAFA
\getenv senha_bia SEED_SENHA_BIA
\getenv senha_novo SEED_SENHA_NOVO

BEGIN;
-- pgcrypto mora em "extensions" na imagem do Supabase e em "public" no PGlite.
SET LOCAL search_path = public, extensions, pg_catalog;

DO $$ BEGIN
  IF EXISTS (SELECT FROM auth.users WHERE email LIKE '%@testadores.invalid') THEN
    RAISE EXCEPTION 'seed dos testadores já aplicado neste banco; recrie o banco do zero (README.md)';
  END IF;
  IF EXISTS (SELECT FROM auth.users WHERE email NOT LIKE '%.invalid') THEN
    RAISE EXCEPTION 'este banco tem contas que não são de teste; o seed só roda em banco descartável';
  END IF;
END $$;

-- -----------------------------------------------------------------------------
-- 1. Contas (formato do GoTrue v2.17x: auth.users + auth.identities, senha bcrypt)
--    Tokens vazios ('') e não NULL: o GoTrue falha no login ao ler NULL nesses campos.
--    O gatilho handle_new_user do schema cria o profiles de cada uma.
-- -----------------------------------------------------------------------------
CREATE TEMP TABLE seed_contas (id uuid, email text, senha text, username text, nome text) ON COMMIT DROP;
INSERT INTO seed_contas VALUES
 ('7e570000-0000-4000-8000-000000000001', 'admin.teste@testadores.invalid',      :'senha_admin',     'admin_clube',  'admin do clube'),
 ('7e570000-0000-4000-8000-000000000002', 'moderador.teste@testadores.invalid',  :'senha_moderador', 'duda_mod',     'duda'),
 ('7e570000-0000-4000-8000-000000000003', 'membro.gratis@testadores.invalid',    :'senha_membro',    'lia_moura',    'lia moura'),
 ('7e570000-0000-4000-8000-000000000004', 'clubista.teste@testadores.invalid',   :'senha_clubista',  'caio_setup',   'caio'),
 ('7e570000-0000-4000-8000-000000000005', 'membro.rafa@testadores.invalid',      :'senha_rafa',      'rafa_pc',      'rafa'),
 ('7e570000-0000-4000-8000-000000000006', 'membro.bia@testadores.invalid',       :'senha_bia',       'bia_edita',    'bia'),
 ('7e570000-0000-4000-8000-000000000007', 'novo.cadastro@testadores.invalid',    :'senha_novo',      'novato_2026',  'novato');

DO $$ BEGIN
  IF EXISTS (SELECT FROM seed_contas WHERE senha IS NULL OR char_length(senha) < 12) THEN
    RAISE EXCEPTION 'senha ausente ou curta: carregue o senhas.env (SEED_SENHA_*) antes do psql';
  END IF;
END $$;

INSERT INTO auth.users (instance_id, id, aud, role, email, encrypted_password, email_confirmed_at,
  confirmation_token, recovery_token, email_change_token_new, email_change, email_change_token_current,
  phone_change, phone_change_token, reauthentication_token,
  raw_app_meta_data, raw_user_meta_data, is_super_admin, created_at, updated_at, last_sign_in_at)
SELECT '00000000-0000-0000-0000-000000000000', c.id, 'authenticated', 'authenticated', c.email,
  crypt(c.senha, gen_salt('bf', 10)), now() - interval '20 days',
  '', '', '', '', '', '', '', '',
  '{"provider":"email","providers":["email"]}'::jsonb,
  jsonb_build_object('username', c.username, 'display_name', c.nome, 'email_verified', true),
  false, now() - interval '20 days', now(), NULL
FROM seed_contas c;

INSERT INTO auth.identities (provider_id, user_id, identity_data, provider, last_sign_in_at, created_at, updated_at)
SELECT c.id::text, c.id,
  jsonb_build_object('sub', c.id::text, 'email', c.email, 'email_verified', true, 'phone_verified', false),
  'email', NULL, now() - interval '20 days', now()
FROM seed_contas c;

-- Perfis: papel, idade (cadastro 18+), @ do TikTok como texto, bio na voz de quem chega das lives.
UPDATE public.profiles p SET age_confirmed_at = now() - interval '20 days'
 WHERE p.id IN (SELECT id FROM seed_contas) AND p.id <> '7e570000-0000-4000-8000-000000000007';
UPDATE public.profiles SET role = 'admin', two_factor_enabled = false, bio = 'conta de teste do admin. posta tutorial e aviso.'
 WHERE id = '7e570000-0000-4000-8000-000000000001';
UPDATE public.profiles SET role = 'moderator', bio = 'modero os espaços da comunidade.', tiktok_username = 'duda.mod.teste'
 WHERE id = '7e570000-0000-4000-8000-000000000002';
UPDATE public.profiles SET bio = 'montando meu primeiro pc gamer', location = 'são paulo', tiktok_username = 'lia.moura.teste'
 WHERE id = '7e570000-0000-4000-8000-000000000003';
UPDATE public.profiles SET membership_type = 'premium', bio = 'edito vídeo de casamento e jogo gta no pc', location = 'campinas',
  tiktok_username = 'caio.setup.teste'
 WHERE id = '7e570000-0000-4000-8000-000000000004';
UPDATE public.profiles SET bio = 'rtx 3060 sofrendo no 1440p', tiktok_username = 'rafa.pc.teste'
 WHERE id = '7e570000-0000-4000-8000-000000000005';
UPDATE public.profiles SET bio = 'freela de edição há 2 anos', location = 'recife', tiktok_username = 'bia.edita.teste'
 WHERE id = '7e570000-0000-4000-8000-000000000006';

-- Clubista: o acesso a exclusivo (is_clubista) nesta base só olha stripe_subscriptions. Linha FALSA, sem Stripe:
-- ids sub_teste_/cus_teste_ não existem em conta nenhuma; o servidor local não tem chave do Stripe.
INSERT INTO public.stripe_customers (stripe_customer_id, user_id, email)
VALUES ('cus_teste_clubista_0001', '7e570000-0000-4000-8000-000000000004', 'clubista.teste@testadores.invalid');
INSERT INTO public.stripe_subscriptions (stripe_subscription_id, stripe_customer_id, user_id, stripe_price_id, status,
  stripe_status, current_period_start, current_period_end, ladder_variant, ladder_step, ladder_paid_cycles, first_paid_at)
VALUES ('sub_teste_clubista_0001', 'cus_teste_clubista_0001', '7e570000-0000-4000-8000-000000000004', 'price_teste_escada_1',
  'active', 'active', now() - interval '12 days', now() + interval '18 days', 'escada', 1, 1, now() - interval '12 days');

-- -----------------------------------------------------------------------------
-- 2. Espaços, tutoriais e curso
-- -----------------------------------------------------------------------------
INSERT INTO public.groups (id, name, slug, description, created_by, content_kind, is_private, is_premium, created_at) VALUES
 ('7e570001-0000-4000-8000-000000000001', 'mostre seu setup', 'mostre-seu-setup', 'posta a foto do seu setup e conta o que tem nele.', '7e570000-0000-4000-8000-000000000001', 'community', false, false, now() - interval '19 days'),
 ('7e570001-0000-4000-8000-000000000002', 'vale a pena?', 'vale-a-pena', 'achou um preço bom? pergunta aqui antes de comprar.', '7e570000-0000-4000-8000-000000000001', 'community', false, false, now() - interval '19 days'),
 ('7e570001-0000-4000-8000-000000000003', 'me ajuda aqui', 'me-ajuda-aqui', 'travou, deu tela azul, fps caiu? manda aqui.', '7e570000-0000-4000-8000-000000000001', 'community', false, false, now() - interval '19 days'),
 ('7e570001-0000-4000-8000-000000000004', 'olha o que eu achei', 'olha-o-que-eu-achei', 'programa, repositório ou truque que vale mostrar.', '7e570000-0000-4000-8000-000000000001', 'community', false, false, now() - interval '18 days'),
 ('7e570001-0000-4000-8000-000000000005', 'próximo tutorial', 'proximo-tutorial', 'pede aqui o que você quer que eu grave.', '7e570000-0000-4000-8000-000000000001', 'community', false, false, now() - interval '18 days'),
 ('7e570001-0000-4000-8000-000000000011', 'otimização do windows', 'otimizacao-do-windows', 'tutoriais curtos pra deixar o pc mais leve pra jogar e editar.', '7e570000-0000-4000-8000-000000000001', 'tutorials', false, false, now() - interval '15 days'),
 ('7e570001-0000-4000-8000-000000000012', 'gta 6 no pc', 'gta-6-no-pc', 'config, mods e fps no gta 6 do pc.', '7e570000-0000-4000-8000-000000000001', 'tutorials', false, false, now() - interval '10 days'),
 ('7e570001-0000-4000-8000-000000000021', 'edição de vídeo do zero ao profissional', 'edicao-de-video-do-zero', 'trabalho na área há mais de 11 anos. quero te ensinar o que me ajudou a viver de edição.', '7e570000-0000-4000-8000-000000000001', 'course', false, true, now() - interval '8 days');

-- Membros dos espaços (o gatilho do schema já põe quem criou como admin do grupo).
INSERT INTO public.group_members (group_id, user_id, role)
SELECT g.id, u.id, 'member'::group_role
  FROM (VALUES ('7e570001-0000-4000-8000-000000000001'::uuid), ('7e570001-0000-4000-8000-000000000002'), ('7e570001-0000-4000-8000-000000000003'),
               ('7e570001-0000-4000-8000-000000000004'), ('7e570001-0000-4000-8000-000000000005')) g(id)
  CROSS JOIN (VALUES ('7e570000-0000-4000-8000-000000000003'::uuid), ('7e570000-0000-4000-8000-000000000004'),
               ('7e570000-0000-4000-8000-000000000005'), ('7e570000-0000-4000-8000-000000000006')) u(id)
ON CONFLICT (group_id, user_id) DO NOTHING;
INSERT INTO public.group_members (group_id, user_id, role)
SELECT g.id, '7e570000-0000-4000-8000-000000000002', 'moderator'::group_role
  FROM public.groups g WHERE g.id::text LIKE '7e570001-%' AND g.content_kind = 'community'
ON CONFLICT (group_id, user_id) DO NOTHING;

-- Módulos e aulas do curso (exclusivo) e dos tutoriais. Vídeo: Mux FICTÍCIO (playback id inventado);
-- o player não toca no ambiente local (sem Mux), o que é esperado. Uma aula "processando" só aparece pro admin.
INSERT INTO public.modules (id, group_id, title, description, display_order, created_by) VALUES
 ('7e570002-0000-4000-8000-000000000001', '7e570001-0000-4000-8000-000000000021', 'começando', 'o básico antes do primeiro corte.', 1, '7e570000-0000-4000-8000-000000000001'),
 ('7e570002-0000-4000-8000-000000000002', '7e570001-0000-4000-8000-000000000021', 'primeiro cliente', 'portfólio, preço e entrega.', 2, '7e570000-0000-4000-8000-000000000001');

CREATE TEMP TABLE seed_aulas (id uuid, grupo uuid, modulo uuid, titulo text, descricao text, ordem int, exclusivo boolean,
  status text, duracao int, idade interval) ON COMMIT DROP;
INSERT INTO seed_aulas VALUES
 ('7e570003-0000-4000-8000-000000000001', '7e570001-0000-4000-8000-000000000021', '7e570002-0000-4000-8000-000000000001', 'escolhendo o programa de edição', 'qual programa usar no começo e por quê.', 1, true, 'pronto', 742, '8 days'),
 ('7e570003-0000-4000-8000-000000000002', '7e570001-0000-4000-8000-000000000021', '7e570002-0000-4000-8000-000000000001', 'organizando o projeto', 'pastas, proxies e backup antes de abrir a timeline.', 2, true, 'pronto', 918, '8 days'),
 ('7e570003-0000-4000-8000-000000000003', '7e570001-0000-4000-8000-000000000021', '7e570002-0000-4000-8000-000000000001', 'cortes que prendem', 'ritmo, jump cut e quando não cortar.', 3, true, 'pronto', 1335, '7 days'),
 ('7e570003-0000-4000-8000-000000000004', '7e570001-0000-4000-8000-000000000021', '7e570002-0000-4000-8000-000000000002', 'montando o portfólio', 'o que mostrar e o que deixar de fora.', 1, true, 'pronto', 1104, '6 days'),
 ('7e570003-0000-4000-8000-000000000005', '7e570001-0000-4000-8000-000000000021', '7e570002-0000-4000-8000-000000000002', 'quanto cobrar', 'como eu calculo o preço de um freela.', 2, true, 'processando', NULL, '1 day'),
 ('7e570003-0000-4000-8000-000000000011', '7e570001-0000-4000-8000-000000000011', NULL, 'desligando apps em segundo plano', 'o que dá pra desligar sem medo.', 1, false, 'pronto', 486, '14 days'),
 ('7e570003-0000-4000-8000-000000000012', '7e570001-0000-4000-8000-000000000011', NULL, 'plano de energia e modo de jogo', 'duas configurações que mudam o fps.', 2, false, 'pronto', 371, '12 days'),
 ('7e570003-0000-4000-8000-000000000013', '7e570001-0000-4000-8000-000000000011', NULL, 'overlay de fps no jogo', 'como ver o fps sem programa pesado.', 3, true, 'pronto', 529, '9 days'),
 ('7e570003-0000-4000-8000-000000000021', '7e570001-0000-4000-8000-000000000012', NULL, 'config do gta 6 pra placa de 8 gb', 'o que baixar primeiro sem estragar a imagem.', 1, false, 'pronto', 812, '5 days'),
 ('7e570003-0000-4000-8000-000000000022', '7e570001-0000-4000-8000-000000000012', NULL, 'deixando o gta 6 bonito igual da live', 'meu preset de cor e nitidez.', 2, true, 'pronto', 1027, '3 days');

INSERT INTO public.aulas_mux (id, recording_id, editor_id, mux_upload_id, mux_asset_id, mux_playback_id, duracao_s, media_status, limpar_apos, reconciliar_apos)
SELECT ('7e570004' || substr(a.id::text, 9))::uuid, NULL, '7e570000-0000-4000-8000-000000000001',
  'upload_teste_' || right(a.id::text, 4), 'asset_teste_' || right(a.id::text, 4), 'playbackTeste' || right(a.id::text, 4),
  a.duracao, a.status, now() + interval '3650 days', now() + interval '3650 days'
FROM seed_aulas a;

INSERT INTO public.recordings (id, group_id, module_id, title, description, video_url, video_platform, video_id, display_order,
  published_by, is_premium, preview_summary, media_status, media_version, created_at)
SELECT a.id, a.grupo, a.modulo, a.titulo, a.descricao, '', 'mux', '', a.ordem, '7e570000-0000-4000-8000-000000000001',
  a.exclusivo, a.descricao, a.status, CASE WHEN a.status = 'pronto' THEN ('7e570004' || substr(a.id::text, 9))::uuid END,
  now() - a.idade
FROM seed_aulas a;
UPDATE public.aulas_mux m SET recording_id = r.id FROM public.recordings r
 WHERE m.id = ('7e570004' || substr(r.id::text, 9))::uuid AND r.id::text LIKE '7e570003-%';

-- Progresso: o clubista está no meio do curso (lesson_completions exige módulo, então só aulas de curso).
INSERT INTO public.lesson_completions (user_id, recording_id, module_id)
SELECT '7e570000-0000-4000-8000-000000000004', r.id, r.module_id FROM public.recordings r
 WHERE r.id IN ('7e570003-0000-4000-8000-000000000001', '7e570003-0000-4000-8000-000000000002');

-- -----------------------------------------------------------------------------
-- 3. Downloads (links externos FALSOS em downloads.testadores.invalid)
-- -----------------------------------------------------------------------------
INSERT INTO public.group_assets (id, group_id, uploaded_by, module_id, recording_id, titulo, link_externo, senha, created_at) VALUES
 ('7e570007-0000-4000-8000-000000000001', '7e570001-0000-4000-8000-000000000011', '7e570000-0000-4000-8000-000000000001', NULL, NULL,
  'pack de luts que eu uso nas lives', 'https://downloads.testadores.invalid/luts-lives.zip', NULL, now() - interval '13 days'),
 ('7e570007-0000-4000-8000-000000000002', '7e570001-0000-4000-8000-000000000011', '7e570000-0000-4000-8000-000000000001', NULL, '7e570003-0000-4000-8000-000000000013',
  'preset do overlay de fps', 'https://downloads.testadores.invalid/overlay-fps.json', 'senha-ficticia-01', now() - interval '9 days'),
 ('7e570007-0000-4000-8000-000000000003', '7e570001-0000-4000-8000-000000000021', '7e570000-0000-4000-8000-000000000001', '7e570002-0000-4000-8000-000000000001', NULL,
  'projeto aberto da aula de cortes', 'https://downloads.testadores.invalid/projeto-cortes.prproj', 'senha-ficticia-02', now() - interval '7 days'),
 ('7e570007-0000-4000-8000-000000000004', '7e570001-0000-4000-8000-000000000012', '7e570000-0000-4000-8000-000000000001', NULL, NULL,
  'reshade leve pro gta 6', 'https://downloads.testadores.invalid/reshade-gta6.ini', NULL, now() - interval '4 days'),
 ('7e570007-0000-4000-8000-000000000005', '7e570001-0000-4000-8000-000000000012', '7e570000-0000-4000-8000-000000000001', NULL, '7e570003-0000-4000-8000-000000000022',
  'meu preset de cor do gta 6', 'https://downloads.testadores.invalid/preset-cor-gta6.zip', 'senha-ficticia-03', now() - interval '3 days');

-- -----------------------------------------------------------------------------
-- 4. Feed: posts, comentários e reações
-- -----------------------------------------------------------------------------
INSERT INTO public.posts (id, title, content, author_id, group_id, is_pinned, is_premium, preview_summary, created_at) VALUES
 ('7e570005-0000-4000-8000-000000000001', 'bem-vindo ao clube', 'aqui você pergunta sobre o seu pc, mostra seu setup e acompanha os tutoriais novos. lê as regras e chega junto.', '7e570000-0000-4000-8000-000000000001', NULL, true, false, NULL, now() - interval '18 days'),
 ('7e570005-0000-4000-8000-000000000002', 'meu setup novo', 'montei ontem: ryzen 5, rtx 4060 e um monitor 165 hz. o que vocês trocariam primeiro?', '7e570000-0000-4000-8000-000000000003', '7e570001-0000-4000-8000-000000000001', false, false, NULL, now() - interval '2 days'),
 ('7e570005-0000-4000-8000-000000000003', 'gta travando na cidade', 'meu gta trava quando entro na cidade. já baixei a sombra pro médio e nada. 16 gb de ram, rtx 3060.', '7e570000-0000-4000-8000-000000000005', '7e570001-0000-4000-8000-000000000003', false, false, NULL, now() - interval '30 hours'),
 ('7e570005-0000-4000-8000-000000000004', 'monitor 4k por 1.900, vale?', 'achei um 27 4k 144 hz por 1.900 no pix. pra editar e jogar, vale ou espero?', '7e570000-0000-4000-8000-000000000004', '7e570001-0000-4000-8000-000000000002', false, false, NULL, now() - interval '20 hours'),
 ('7e570005-0000-4000-8000-000000000005', 'programa que limpa o menu de contexto', 'achei um programinha aberto que tira as opções inúteis do botão direito do windows. deixou tudo mais rápido aqui.', '7e570000-0000-4000-8000-000000000006', '7e570001-0000-4000-8000-000000000004', false, false, NULL, now() - interval '9 hours'),
 ('7e570005-0000-4000-8000-000000000006', 'grava sobre placa de captura?', 'queria um tutorial de como configurar placa de captura pra live do console.', '7e570000-0000-4000-8000-000000000003', '7e570001-0000-4000-8000-000000000005', false, false, NULL, now() - interval '5 hours'),
 ('7e570005-0000-4000-8000-000000000007', 'bastidor: como eu monto a cor da live', 'o passo a passo da minha correção de cor, com os valores que eu uso em cada cena.', '7e570000-0000-4000-8000-000000000001', NULL, false, true, 'o passo a passo da minha correção de cor da live.', now() - interval '3 hours'),
 ('7e570005-0000-4000-8000-000000000008', 'consegui meu primeiro freela', 'fechei um vídeo de aniversário por 350. foi pouco mas foi o primeiro.', '7e570000-0000-4000-8000-000000000006', NULL, false, false, NULL, now() - interval '40 minutes');

INSERT INTO public.comments (id, post_id, author_id, content, parent_comment_id, created_at) VALUES
 ('7e570006-0000-4000-8000-000000000001', '7e570005-0000-4000-8000-000000000003', '7e570000-0000-4000-8000-000000000001', 'testa limitar o fps no painel da placa e vê se melhora.', NULL, now() - interval '28 hours'),
 ('7e570006-0000-4000-8000-000000000002', '7e570005-0000-4000-8000-000000000003', '7e570000-0000-4000-8000-000000000005', 'limitei em 60 e parou de travar. valeu!', '7e570006-0000-4000-8000-000000000001', now() - interval '26 hours'),
 ('7e570006-0000-4000-8000-000000000003', '7e570005-0000-4000-8000-000000000002', '7e570000-0000-4000-8000-000000000004', 'troca o mouse pad primeiro kkk, o resto tá ótimo.', NULL, now() - interval '40 hours'),
 ('7e570006-0000-4000-8000-000000000004', '7e570005-0000-4000-8000-000000000004', '7e570000-0000-4000-8000-000000000002', 'vê se é ips ou va antes. pra editar faz diferença.', NULL, now() - interval '18 hours'),
 ('7e570006-0000-4000-8000-000000000005', '7e570005-0000-4000-8000-000000000008', '7e570000-0000-4000-8000-000000000003', 'parabéns! o primeiro é o mais difícil.', NULL, now() - interval '20 minutes'),
 ('7e570006-0000-4000-8000-000000000006', '7e570005-0000-4000-8000-000000000001', '7e570000-0000-4000-8000-000000000006', 'cheguei! vim da live de ontem.', NULL, now() - interval '17 days');
INSERT INTO public.comments (id, recording_id, author_id, content, created_at) VALUES
 ('7e570006-0000-4000-8000-000000000011', '7e570003-0000-4000-8000-000000000011', '7e570000-0000-4000-8000-000000000003', 'fiz tudo e ganhei uns 10 fps no valorant.', now() - interval '6 days'),
 ('7e570006-0000-4000-8000-000000000012', '7e570003-0000-4000-8000-000000000001', '7e570000-0000-4000-8000-000000000004', 'comecei pelo davinci por causa dessa aula.', now() - interval '4 days');

INSERT INTO public.reactions (user_id, reactable_type, reactable_id, reaction_type)
SELECT u, t::reactable_type, r, x::reaction_type FROM (VALUES
 ('7e570000-0000-4000-8000-000000000003'::uuid, 'post', '7e570005-0000-4000-8000-000000000001'::uuid, 'like'),
 ('7e570000-0000-4000-8000-000000000004', 'post', '7e570005-0000-4000-8000-000000000002', 'fire'),
 ('7e570000-0000-4000-8000-000000000005', 'post', '7e570005-0000-4000-8000-000000000002', 'like'),
 ('7e570000-0000-4000-8000-000000000006', 'post', '7e570005-0000-4000-8000-000000000003', 'think'),
 ('7e570000-0000-4000-8000-000000000003', 'post', '7e570005-0000-4000-8000-000000000008', 'clap'),
 ('7e570000-0000-4000-8000-000000000004', 'post', '7e570005-0000-4000-8000-000000000008', 'love'),
 ('7e570000-0000-4000-8000-000000000005', 'comment', '7e570006-0000-4000-8000-000000000001', 'like')) v(u, t, r, x);

INSERT INTO public.follows (follower_id, following_id)
VALUES ('7e570000-0000-4000-8000-000000000003', '7e570000-0000-4000-8000-000000000006'),
       ('7e570000-0000-4000-8000-000000000004', '7e570000-0000-4000-8000-000000000005');

INSERT INTO public.notifications (user_id, type, title, message, link, is_read, created_at) VALUES
 ('7e570000-0000-4000-8000-000000000003', 'new_comment', 'caio comentou no seu post', 'troca o mouse pad primeiro kkk', '/post/7e570005-0000-4000-8000-000000000002', false, now() - interval '40 hours'),
 ('7e570000-0000-4000-8000-000000000003', 'new_follower', 'bia começou a te seguir', NULL, '/profile/bia_edita', true, now() - interval '3 days'),
 ('7e570000-0000-4000-8000-000000000005', 'comment_reply', 'o admin respondeu sua dúvida', 'testa limitar o fps no painel da placa', '/post/7e570005-0000-4000-8000-000000000003', false, now() - interval '28 hours');

-- -----------------------------------------------------------------------------
-- 5. Avisos do admin
-- -----------------------------------------------------------------------------
INSERT INTO public.announcements (id, title, content, type, scope, is_active, is_dismissible, starts_at, expires_at, created_by) VALUES
 ('7e570009-0000-4000-8000-000000000001', 'tutorial novo essa semana', 'sai na quinta o passo a passo do overlay de fps.', 'info', 'global', true, true, now() - interval '1 day', now() + interval '6 days', '7e570000-0000-4000-8000-000000000001'),
 ('7e570009-0000-4000-8000-000000000002', 'manutenção rápida no domingo', 'o clube pode sair do ar por uns minutos de madrugada.', 'warning', 'global', true, true, now() - interval '2 hours', now() + interval '3 days', '7e570000-0000-4000-8000-000000000001'),
 ('7e570009-0000-4000-8000-000000000003', 'aviso antigo (expirado)', 'este aviso já venceu e não deve aparecer.', 'info', 'global', true, true, now() - interval '10 days', now() - interval '5 days', '7e570000-0000-4000-8000-000000000001');

-- -----------------------------------------------------------------------------
-- 6. Radar de notícias (dia de hoje em São Paulo; links em noticias.testadores.invalid)
-- -----------------------------------------------------------------------------
INSERT INTO public.radar_noticias (id, dia, posicao, tema, tema_nome, titulo, resumo, emoji, links, conferencia_ok, data_fonte, publicado_em)
SELECT 'teste-' || to_char((now() AT TIME ZONE 'America/Sao_Paulo')::date, 'YYYYMMDD') || '-' || n.pos,
  (now() AT TIME ZONE 'America/Sao_Paulo')::date, n.pos, n.tema, n.tema_nome, n.titulo, n.resumo, n.emoji,
  jsonb_build_array(jsonb_build_object('url', 'https://noticias.testadores.invalid/' || n.slug, 'tipo', 'materia', 'titulo', n.titulo, 'veiculo', 'portal de teste')),
  true, now() - (n.pos || ' hours')::interval, now() - (n.pos || ' hours')::interval + interval '20 minutes'
FROM (VALUES
 (1, 'placas', 'placas de vídeo (nvidia e amd)', 'driver novo promete mais fps em jogo de mundo aberto', 'a atualização fictícia do driver diz melhorar o carregamento de texturas. vale esperar uns dias antes de instalar.', '🖥️', 'driver-novo'),
 (2, 'gta6pc', 'gta 6 no pc', 'gta 6 no pc ganha patch de desempenho', 'o patch de teste corrige travadas ao entrar na cidade e melhora o uso da cpu.', '🌴', 'gta6-patch'),
 (3, 'ia', 'novidades em ia', 'editor de vídeo com ia corta silêncio sozinho', 'a ferramenta fictícia remove pausas longas e gera legenda automática em português.', '🤖', 'ia-corte'),
 (4, 'ia', 'novidades em ia', 'modelo aberto gera thumbnail a partir do roteiro', 'o modelo de exemplo cria três opções de capa em segundos, rodando no pc.', '🤖', 'ia-thumb')
) AS n(pos, tema, tema_nome, titulo, resumo, emoji, slug);

-- -----------------------------------------------------------------------------
-- 7. Radar de preços e preços do setup (lojas e links em *.testadores.invalid; preços inventados)
-- -----------------------------------------------------------------------------
INSERT INTO public.radar_precos (id, titulo, texto, emoji, tema, tema_nome, produto, loja, url, imagem,
  preco_centavos, preco_antes_centavos, preco_em, termina_em, publicado_em)
VALUES
 ('teste-ssd-1tb', 'ssd nvme 1 tb no menor preço', 'esse é o ssd que eu colocaria num pc novo. caiu bem hoje.', '💾', 'armazenamento', 'armazenamento',
  'ssd nvme 1 tb gen4 (exemplo)', 'loja teste', 'https://loja.testadores.invalid/ssd-1tb', NULL, 34990, 45990, now() - interval '3 hours', NULL, now() - interval '3 hours'),
 ('teste-headset', 'headset que eu uso pra editar', 'pra editar áudio sem gastar muito. com cupom fica melhor ainda.', '🎧', 'audio', 'áudio',
  'headset aberto (exemplo)', 'loja teste', 'https://loja.testadores.invalid/headset', NULL, 29970, 34970, now() - interval '1 day', now() + interval '2 days', now() - interval '1 day'),
 ('teste-monitor-encerrada', 'monitor 27 144 hz (promoção encerrada)', 'acabou a promoção, mas deixo aqui pra você saber o preço bom.', '🖥️', 'monitores', 'monitores',
  'monitor 27 144 hz (exemplo)', 'outra loja teste', 'https://outra-loja.testadores.invalid/monitor-27', NULL, 99900, 129900, now() - interval '4 days', now() - interval '1 day', now() - interval '4 days');
INSERT INTO public.radar_precos_historico (item_id, dia, preco_centavos)
SELECT 'teste-ssd-1tb', ((now() AT TIME ZONE 'America/Sao_Paulo')::date - d), 45990 - (d % 5) * 100
  FROM generate_series(1, 40) d
ON CONFLICT DO NOTHING;

-- /setup: ids reais do setup-bio.json da base; preço e loja fictícios. Histórico de 20 dias num item
-- pra testar o preço "de" (regra: >= 14 dias, >= 5% de queda).
INSERT INTO public.setup_precos (item_id, loja, preco_centavos, preco_de_centavos, url, quando, fonte, em_revisao) VALUES
 ('teclado-gmk67', 'loja teste', 18990, NULL, 'https://loja.testadores.invalid/gmk67', now() - interval '2 hours', 'manual', false),
 ('philips-shp9500', 'loja teste', 31990, NULL, 'https://loja.testadores.invalid/shp9500', now() - interval '2 hours', 'manual', false),
 ('elgato-cam-link-4k', 'loja teste', 69990, NULL, 'https://loja.testadores.invalid/cam-link', now() - interval '2 hours', 'manual', false),
 ('blue-snowball-ice', 'loja teste', 29990, NULL, 'https://loja.testadores.invalid/snowball', now() - interval '2 hours', 'manual', true);
INSERT INTO public.setup_precos_historico (item_id, loja, quando, preco_centavos, fonte, origem)
SELECT 'philips-shp9500', 'loja teste', now() - (d || ' days')::interval, 34990, 'manual', 'rodada'
  FROM generate_series(1, 20) d
ON CONFLICT DO NOTHING;

-- -----------------------------------------------------------------------------
-- 8. Vagas: do admin, "anuncie sua vaga" (membro, uma publicada e uma na fila) e coletadas do X/Threads.
--    Empresa, valor, contato e link ficam borrados pra quem não assina (o servidor tira; aqui só o dado).
--    Perfis e posts do X/Threads são inventados (perfil_ficticio_*); o embed não carrega, o que é esperado.
-- -----------------------------------------------------------------------------
INSERT INTO public.oportunidades (id, titulo, empresa, tipo, descricao, requisitos, valor, formato, localizacao, status, publicada_em,
  criada_por, nivel, regiao, origem, rede, post_id, postado_em, expira_em, created_at) VALUES
 ('7e570008-0000-4000-8000-000000000001', 'editor de vídeo pra canal de games', 'estúdio fictício alfa', 'vaga',
  'canal de games precisa de editor pra 3 vídeos longos por semana, com cortes rápidos e legenda.', 'premiere ou davinci, portfólio com games',
  'R$ 3.200 por mês', 'remoto', 'brasil', 'publicada', now() - interval '3 days', '7e570000-0000-4000-8000-000000000001', 'pleno', 'brasil', 'admin', NULL, NULL, NULL, NULL, now() - interval '3 days'),
 ('7e570008-0000-4000-8000-000000000002', 'freela: 10 shorts pra loja de roupa', 'loja fictícia beta', 'freela',
  'loja precisa de 10 vídeos curtos pra reels e tiktok a partir de material bruto.', 'capcut ou premiere',
  'R$ 600 o pacote', 'remoto', 'recife', 'publicada', now() - interval '20 hours', NULL, 'iniciante', 'brasil', 'membro', NULL, NULL, NULL, NULL, now() - interval '1 day'),
 ('7e570008-0000-4000-8000-000000000003', 'motion designer pra agência', 'agência fictícia gama', 'vaga',
  'agência procura motion pra vinhetas e lower thirds. vaga enviada por membro, ainda na moderação.', 'after effects',
  'a combinar', 'híbrido', 'são paulo', 'pendente', NULL, NULL, 'pleno', 'brasil', 'membro', NULL, NULL, NULL, NULL, now() - interval '2 hours'),
 ('7e570008-0000-4000-8000-000000000004', 'video editor for gaming youtuber', 'creator fictício delta', 'vaga',
  'youtuber de fora procura editor fixo pra vídeos de 20 minutos, pagamento em dólar.', 'inglês básico, ritmo de youtube',
  'US$ 900 por mês', 'remoto', 'exterior', 'publicada', now() - interval '6 hours', NULL, 'avancado', 'gringa', 'coletor', 'x', 'teste1900000000000000001', now() - interval '8 hours', now() + interval '13 days', now() - interval '7 hours'),
 ('7e570008-0000-4000-8000-000000000005', 'procuro editor pra podcast semanal', 'podcast fictício épsilon', 'freela',
  'podcast semanal precisa de editor pra cortar o episódio e tirar 5 cortes verticais.', NULL,
  'R$ 250 por episódio', 'remoto', 'brasil', 'publicada', now() - interval '1 day', NULL, 'iniciante', 'brasil', 'coletor', 'threads', 'tstThreadsPost002', now() - interval '30 hours', now() + interval '12 days', now() - interval '1 day'),
 ('7e570008-0000-4000-8000-000000000006', 'vaga antiga encerrada', 'empresa fictícia zeta', 'vaga',
  'vaga que já fechou; não deve aparecer na lista pública.', NULL, 'R$ 2.000', 'presencial', 'curitiba', 'encerrada', now() - interval '20 days',
  '7e570000-0000-4000-8000-000000000001', 'iniciante', 'brasil', 'admin', NULL, NULL, NULL, NULL, now() - interval '20 days');
INSERT INTO public.oportunidade_contatos (oportunidade_id, url_candidatura, url_origem, email, telefone, usuario_social, instrucoes) VALUES
 ('7e570008-0000-4000-8000-000000000001', 'https://vagas.testadores.invalid/editor-games', NULL, 'vagas@estudio-alfa.invalid', NULL, NULL, 'manda o portfólio com o assunto "editor games".'),
 ('7e570008-0000-4000-8000-000000000002', NULL, NULL, NULL, '+55 11 90000-0001', NULL, 'chama no whatsapp com 2 exemplos.'),
 ('7e570008-0000-4000-8000-000000000003', NULL, NULL, 'rh@agencia-gama.invalid', NULL, NULL, NULL),
 ('7e570008-0000-4000-8000-000000000004', NULL, 'https://x.com/perfil_ficticio_delta/status/teste1900000000000000001', NULL, NULL, '@perfil_ficticio_delta', 'responder o post com o portfólio.'),
 ('7e570008-0000-4000-8000-000000000005', NULL, 'https://www.threads.com/@perfil_ficticio_epsilon/post/tstThreadsPost002', NULL, NULL, '@perfil_ficticio_epsilon', NULL),
 ('7e570008-0000-4000-8000-000000000006', 'https://vagas.testadores.invalid/antiga', NULL, NULL, NULL, NULL, NULL);

-- Marca do seed, usada para impedir que ele seja aplicado duas vezes.
INSERT INTO public.site_settings (key, value, updated_by)
VALUES ('seed_testadores', 'v1 base 5a43f87 ' || to_char(now() AT TIME ZONE 'America/Sao_Paulo', 'YYYY-MM-DD HH24:MI'), '7e570000-0000-4000-8000-000000000001')
ON CONFLICT DO NOTHING;

COMMIT;
