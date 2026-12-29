// Gera as senhas e chaves do clube LOCAL (banco descartável, só dados fictícios) e os arquivos de env.
// Uso: node segredos.mjs <pasta env> <pasta pub>. Só hex nos valores (sem aspas nem $ pra escapar).
import { randomBytes, createHmac } from "node:crypto";
import { writeFileSync, mkdirSync } from "node:fs";
import { join } from "node:path";

const [envDir, pubDir] = process.argv.slice(2);
mkdirSync(envDir, { recursive: true });
mkdirSync(pubDir, { recursive: true });
const hex = (n) => randomBytes(n).toString("hex");
const b64u = (b) => Buffer.from(b).toString("base64url");
const jwt = (secret, payload) => {
  const h = b64u(JSON.stringify({ alg: "HS256", typ: "JWT" }));
  const p = b64u(JSON.stringify(payload));
  return `${h}.${p}.${createHmac("sha256", secret).update(`${h}.${p}`).digest("base64url")}`;
};
const ORIGEM = "http://localhost:8080";
const PG = hex(20), JWT = hex(32), BKP = hex(24);
const iat = Math.floor(Date.now() / 1000), exp = iat + 10 * 365 * 86400;
const ANON = jwt(JWT, { role: "anon", iss: "supabase", iat, exp });
const SERVICE = jwt(JWT, { role: "service_role", iss: "supabase", iat, exp });

const env = (obj) => Object.entries(obj).map(([k, v]) => `${k}=${v}`).join("\n") + "\n";
writeFileSync(join(envDir, "clube.env"), env({
  POSTGRES_PASSWORD: PG, JWT_SECRET: JWT, ANON_KEY: ANON, SERVICE_ROLE_KEY: SERVICE, BACKUP_SECRET_TOKEN: BKP, ORIGEM,
}));
writeFileSync(join(envDir, "db.env"), env({
  POSTGRES_USER: "supabase_admin", POSTGRES_PASSWORD: PG, POSTGRES_DB: "postgres", JWT_SECRET: JWT, JWT_EXP: 3600,
  POSTGRES_HOST: "/var/run/postgresql", POSTGRES_PORT: 5432,
}));
writeFileSync(join(envDir, "auth.env"), env({
  GOTRUE_API_HOST: "0.0.0.0", GOTRUE_API_PORT: 9999, API_EXTERNAL_URL: ORIGEM,
  GOTRUE_DB_DRIVER: "postgres", GOTRUE_DB_DATABASE_URL: `postgres://supabase_auth_admin:${PG}@db:5432/postgres`,
  GOTRUE_SITE_URL: ORIGEM, GOTRUE_URI_ALLOW_LIST: `${ORIGEM}/**`, GOTRUE_DISABLE_SIGNUP: "false",
  GOTRUE_JWT_ADMIN_ROLES: "service_role", GOTRUE_JWT_AUD: "authenticated", GOTRUE_JWT_DEFAULT_GROUP_NAME: "authenticated",
  GOTRUE_JWT_EXP: 3600, GOTRUE_JWT_SECRET: JWT, GOTRUE_EXTERNAL_EMAIL_ENABLED: "true",
  GOTRUE_MFA_TOTP_ENROLL_ENABLED: "true", GOTRUE_MFA_TOTP_VERIFY_ENABLED: "true", GOTRUE_PASSWORD_MIN_LENGTH: 8,
  GOTRUE_MAILER_AUTOCONFIRM: "false", GOTRUE_MAILER_SECURE_EMAIL_CHANGE_ENABLED: "true",
  GOTRUE_SMTP_HOST: "mail", GOTRUE_SMTP_PORT: 1025, GOTRUE_SMTP_USER: "", GOTRUE_SMTP_PASS: "",
  GOTRUE_SMTP_ADMIN_EMAIL: "nao-responda@clube-local.test", GOTRUE_SMTP_SENDER_NAME: "nosso clube (local)",
  GOTRUE_MAILER_URLPATHS_CONFIRMATION: "/auth/v1/verify", GOTRUE_MAILER_URLPATHS_INVITE: "/auth/v1/verify",
  GOTRUE_MAILER_URLPATHS_RECOVERY: "/auth/v1/verify", GOTRUE_MAILER_URLPATHS_EMAIL_CHANGE: "/auth/v1/verify",
  // várias personas entrando e saindo: os limites padrão (30 por 5 min) dão 429 no meio da rodada
  GOTRUE_RATE_LIMIT_SIGN_IN_SIGN_UPS: 1000, GOTRUE_RATE_LIMIT_TOKEN_REFRESH: 1000, GOTRUE_RATE_LIMIT_VERIFY: 1000,
  GOTRUE_RATE_LIMIT_EMAIL_SENT: 200, GOTRUE_RATE_LIMIT_OTP: 200, GOTRUE_LOG_LEVEL: "info",
}));
writeFileSync(join(envDir, "postgrest.conf"), [
  `db-uri = "postgres://authenticator:${PG}@db:5432/postgres"`,
  `db-schemas = "public,graphql_public"`, `db-anon-role = "anon"`, `jwt-secret = "${JWT}"`,
  `db-use-legacy-gucs = false`, `server-port = 3000`,
  `app.settings.jwt_secret = "${JWT}"`, `app.settings.jwt_exp = "3600"`, "",
].join("\n"));
writeFileSync(join(envDir, "backend.env"), env({
  NODE_ENV: "production", PORT: 3001, DB_PROVIDER: "supabase-selfhosted", SUPABASE_URL: "http://clube:8080",
  SUPABASE_SECRET_KEY: SERVICE, FRONTEND_URL: ORIGEM, APP_URL: ORIGEM, ALLOWED_ORIGINS: ORIGEM, PUBLIC_API_URL: ORIGEM,
  SMTP_HOST: "mail", SMTP_PORT: 1025, SMTP_USER: "", SMTP_PASS: "", SMTP_FROM_EMAIL: "nao-responda@clube-local.test",
  SMTP_FROM_NAME: "nosso clube (local)", AWS_REGION: "us-east-1", AWS_S3_BUCKET: "local-sem-storage",
  AWS_ACCESS_KEY_ID: "local", AWS_SECRET_ACCESS_KEY: "local", S3_ENDPOINT: "http://sem-storage.invalid:9000",
  SUPABASE_DB_HOST: "db", SUPABASE_DB_PORT: 5432, SUPABASE_DB_USER: "supabase_admin", SUPABASE_DB_PASSWORD: PG,
  BACKUP_SECRET_TOKEN: BKP, TIKTOK_SIGNUP: 0,
}));
// contas fictícias dos testadores (domínio example.com: nenhum e-mail sai do mailpit local)
const senha = () => "Tt" + hex(10);
writeFileSync(join(pubDir, "contas.env"), env({
  CONTA_ADMIN_EMAIL: "admin.teste@example.com", CONTA_ADMIN_SENHA: senha(),
  CONTA_MEMBRO_EMAIL: "membro.gratis@example.com", CONTA_MEMBRO_SENHA: senha(),
  CONTA_ASSINANTE_EMAIL: "assinante.teste@example.com", CONTA_ASSINANTE_SENHA: senha(),
}));
console.log("segredos: ok");
