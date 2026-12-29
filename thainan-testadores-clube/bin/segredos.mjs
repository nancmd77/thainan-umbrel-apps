// Gera as senhas e chaves do clube LOCAL (banco descartável, só dados fictícios) e os arquivos de env. Roda uma vez (prep).
// Uso: node segredos.mjs <pasta env> <pasta pub>. Os .env são lidos com o shell.
//   env/clube.env      POSTGRES_PASSWORD JWT_SECRET ANON_KEY SERVICE_ROLE_KEY BACKUP_SECRET_TOKEN ORIGEM (build e migra)
//   env/db.env         supabase/postgres (initdb + 00-supabase-roles.sql, que lê POSTGRES_PASSWORD)
//   env/auth.env       GoTrue v2.172.1 (SMTP no mailpit, rate limits altos: ~20 logins seguidos davam 429)
//   env/postgrest.conf PostgREST v12.2.11 (db-use-legacy-gucs=false, igual à produção; admin em :3002 com /ready)
//   env/backend.env    Express do clube (sem Stripe, Mux, Redis, MinIO)
//   env/senhas.env     SEED_SENHA_* que o seed.sql (work/seed) lê por \getenv
//   pub/contas.env     e-mail e senha das contas fictícias pros testadores (nomes sem KEY/TOKEN/SECRET/PASSWORD)
import { randomBytes, randomInt, createHmac } from "node:crypto";
import { writeFileSync, mkdirSync, existsSync, readFileSync, renameSync } from "node:fs";
import { join } from "node:path";

const [envDir, pubDir] = process.argv.slice(2);
if (!envDir || !pubDir) { console.error("uso: node segredos.mjs <env> <pub>"); process.exit(2); }
if (existsSync(join(envDir, "senhas.env"))) { console.log("segredos: já existem, nada feito"); process.exit(0); }
mkdirSync(envDir, { recursive: true });
mkdirSync(pubDir, { recursive: true });
const hex = (n) => randomBytes(n).toString("hex");
const AZ = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789";
const senha = () => "Tst" + Array.from({ length: 21 }, () => AZ[randomInt(AZ.length)]).join("");
const b64u = (b) => Buffer.from(b).toString("base64url");
const jwt = (secret, payload) => {
  const h = b64u(JSON.stringify({ alg: "HS256", typ: "JWT" }));
  const p = b64u(JSON.stringify(payload));
  return `${h}.${p}.${createHmac("sha256", secret).update(`${h}.${p}`).digest("base64url")}`;
};
const ORIGEM = "http://localhost:8080"; // o testers encaminha 127.0.0.1:8080 -> clube:8080 (origem segura no Chromium)
// Na atualização da 0.1.0, o front já montado precisa continuar aceito pelo mesmo JWT.
const clube = join(envDir, "clube.env");
const anterior = existsSync(clube) ? Object.fromEntries(readFileSync(clube, "utf8").split("\n")
  .filter((linha) => linha.includes("=")).map((linha) => linha.split(/=(.*)/s, 2))) : {};
const PG = anterior.POSTGRES_PASSWORD || hex(20), JWT = anterior.JWT_SECRET || hex(32);
const BKP = anterior.BACKUP_SECRET_TOKEN || hex(24);
const iat = Math.floor(Date.now() / 1000), exp = iat + 10 * 365 * 86400;
const ANON = anterior.ANON_KEY || jwt(JWT, { role: "anon", iss: "supabase", iat, exp });
const SERVICE = anterior.SERVICE_ROLE_KEY || jwt(JWT, { role: "service_role", iss: "supabase", iat, exp });
const env = (obj) => Object.entries(obj).map(([k, v]) => {
  const texto = String(v);
  return `${k}=${/^[A-Za-z0-9_./:@%+,-]*$/.test(texto) ? texto : `'${texto.replaceAll("'", "'\\''")}'`}`;
}).join("\n") + "\n";
const w = (dir, nome, txt, modo = 0o644) => writeFileSync(join(dir, nome), txt, { mode: modo });

w(envDir, "clube.env", env({ POSTGRES_PASSWORD: PG, JWT_SECRET: JWT, ANON_KEY: ANON, SERVICE_ROLE_KEY: SERVICE, BACKUP_SECRET_TOKEN: BKP, ORIGEM }));
w(envDir, "db.env", env({
  POSTGRES_USER: "supabase_admin", POSTGRES_PASSWORD: PG, POSTGRES_DB: "postgres", JWT_SECRET: JWT, JWT_EXP: 3600,
  POSTGRES_HOST: "/var/run/postgresql", POSTGRES_PORT: 5432,
}));
w(envDir, "auth.env", env({
  GOTRUE_API_HOST: "0.0.0.0", GOTRUE_API_PORT: 9999, API_EXTERNAL_URL: ORIGEM,
  GOTRUE_DB_DRIVER: "postgres", GOTRUE_DB_DATABASE_URL: `postgres://supabase_auth_admin:${PG}@db:5432/postgres`,
  GOTRUE_SITE_URL: ORIGEM, GOTRUE_URI_ALLOW_LIST: `${ORIGEM}/**`, GOTRUE_DISABLE_SIGNUP: "false",
  GOTRUE_JWT_ADMIN_ROLES: "service_role", GOTRUE_JWT_AUD: "authenticated", GOTRUE_JWT_DEFAULT_GROUP_NAME: "authenticated",
  GOTRUE_JWT_EXP: 3600, GOTRUE_JWT_SECRET: JWT, GOTRUE_EXTERNAL_EMAIL_ENABLED: "true",
  GOTRUE_EXTERNAL_GOOGLE_ENABLED: "false", GOTRUE_EXTERNAL_PHONE_ENABLED: "false",
  GOTRUE_MFA_TOTP_ENROLL_ENABLED: "true", GOTRUE_MFA_TOTP_VERIFY_ENABLED: "true", GOTRUE_PASSWORD_MIN_LENGTH: 8,
  GOTRUE_MAILER_AUTOCONFIRM: "false", GOTRUE_MAILER_SECURE_EMAIL_CHANGE_ENABLED: "true",
  GOTRUE_SMTP_HOST: "mail", GOTRUE_SMTP_PORT: 1025, GOTRUE_SMTP_USER: "", GOTRUE_SMTP_PASS: "",
  GOTRUE_SMTP_ADMIN_EMAIL: "nao-responda@clube-local.invalid", GOTRUE_SMTP_SENDER_NAME: "nosso clube (local)",
  GOTRUE_MAILER_URLPATHS_CONFIRMATION: "/auth/v1/verify", GOTRUE_MAILER_URLPATHS_INVITE: "/auth/v1/verify",
  GOTRUE_MAILER_URLPATHS_RECOVERY: "/auth/v1/verify", GOTRUE_MAILER_URLPATHS_EMAIL_CHANGE: "/auth/v1/verify",
  // várias personas entrando e saindo: os limites padrão (30 por 5 min) dão 429 no meio da rodada (armadilha #202)
  GOTRUE_RATE_LIMIT_SIGN_IN_SIGN_UPS: 1000, GOTRUE_RATE_LIMIT_TOKEN_REFRESH: 1000, GOTRUE_RATE_LIMIT_VERIFY: 1000,
  GOTRUE_RATE_LIMIT_EMAIL_SENT: 200, GOTRUE_RATE_LIMIT_OTP: 200, GOTRUE_LOG_LEVEL: "info",
}));
w(envDir, "postgrest.conf", [
  `db-uri = "postgres://authenticator:${PG}@db:5432/postgres"`,
  `db-schemas = "public,graphql_public"`, `db-anon-role = "anon"`, `jwt-secret = "${JWT}"`,
  // false como na produção: só request.jwt.claims é preenchido; o auth.uid() que vale é o do GoTrue (o migra.sh confere)
  `db-use-legacy-gucs = false`, `db-pool = 5`, `server-port = 3000`, `admin-server-port = 3002`,
  `app.settings.jwt_secret = "${JWT}"`, `app.settings.jwt_exp = "3600"`, "",
].join("\n"));
w(envDir, "backend.env", env({
  NODE_ENV: "production", PORT: 3001, TRUST_PROXY: 1, CACHE_ENABLED: "false",
  DB_PROVIDER: "supabase-selfhosted", SUPABASE_URL: "http://clube:8080", SUPABASE_SECRET_KEY: SERVICE,
  FRONTEND_URL: ORIGEM, APP_URL: ORIGEM, ALLOWED_ORIGINS: ORIGEM, PUBLIC_API_URL: ORIGEM,
  SMTP_HOST: "mail", SMTP_PORT: 1025, SMTP_SECURE: "false", SMTP_USER: "", SMTP_PASS: "",
  SMTP_FROM_EMAIL: "nao-responda@clube-local.invalid", SMTP_FROM_NAME: "nosso clube (local)",
  AWS_REGION: "us-east-1", AWS_S3_BUCKET: "local-sem-storage", AWS_ACCESS_KEY_ID: "local", AWS_SECRET_ACCESS_KEY: "local",
  S3_ENDPOINT: "http://sem-storage.invalid:9000",
  SUPABASE_DB_HOST: "db", SUPABASE_DB_PORT: 5432, SUPABASE_DB_NAME: "postgres", SUPABASE_DB_USER: "supabase_admin", SUPABASE_DB_PASSWORD: PG,
  BACKUP_SECRET_TOKEN: BKP, TIKTOK_SIGNUP: 0,
}));
// senhas das contas fictícias do seed (work/seed/contas.md); domínio .invalid, nenhum e-mail sai do mailpit
const S = Object.fromEntries("ADMIN MODERADOR MEMBRO CLUBISTA RAFA BIA NOVO".split(" ").map((k) => [`SEED_SENHA_${k}`, senha()]));
w(pubDir, "contas.env", env({
  CONTA_ADMIN_EMAIL: "admin.teste@testadores.invalid", CONTA_ADMIN_SENHA: S.SEED_SENHA_ADMIN,
  CONTA_MODERADOR_EMAIL: "moderador.teste@testadores.invalid", CONTA_MODERADOR_SENHA: S.SEED_SENHA_MODERADOR,
  CONTA_MEMBRO_EMAIL: "membro.gratis@testadores.invalid", CONTA_MEMBRO_SENHA: S.SEED_SENHA_MEMBRO,
  CONTA_ASSINANTE_EMAIL: "clubista.teste@testadores.invalid", CONTA_ASSINANTE_SENHA: S.SEED_SENHA_CLUBISTA,
  CONTA_NOVO_EMAIL: "novo.cadastro@testadores.invalid", CONTA_NOVO_SENHA: S.SEED_SENHA_NOVO,
}), 0o644);
// Publica as senhas do seed por último: este arquivo também sinaliza a geração completa de env.
const tmp = `senhas.env.${process.pid}.tmp`;
writeFileSync(join(envDir, tmp), env(S), { mode: 0o600, flag: "wx" });
renameSync(join(envDir, tmp), join(envDir, "senhas.env"));
console.log("segredos: ok");
