"""Runs a web tester with Pi (pi-coding-agent 1.11.0) instead of Claude Code.

Molde: scripts/codex_agent.py e scripts/opencode_agent.py do mobile-agent-testers
(https://github.com/pierridotite/mobile-agent-testers, MIT, commit 5d7ccc9). Mesma missão (o brief do
web-tester do web-agent-testers, github.com/pierridotite/web-agent-testers, MIT, af82597), mesmos comandos
permitidos (a string --allowed no formato --allowedTools do Claude Code) e o mesmo resultado no stdout: um
objeto JSON no formato de `claude -p --output-format json` (type, subtype, is_error, num_turns, duration_ms,
result, usage, modelUsage, total_cost_usd), que agent_status.py, map_stats.py e ecr_trace.py leem.

Uso: python3 pi_agent.py --prompt TEXTO --allowed "$ALLOWED"
         [--model cliproxy/gpt-6.2-sol] [--thinking medium] [--base-url http://llm:8317/v1]
         [--key-file ARQUIVO] [--max-turns 400] [--timeout S] [--system-prompt-file brief.md]
         [--events runs/<p>/agent-events.jsonl] [--results-root DIR] [--pi /caminho/pi]

O Pi não tem sandbox nem trava de comandos própria (docs/security.md do Pi). Este adaptador põe as mesmas
regras dos outros dois, com o que o Pi 1.11 oferece:
- Ferramentas (--tools): só as que a --allowed pede. Bash(...) -> bash; Read() ou Write() -> read;
  Write() -> write; Edit() -> edit. O web-tester (tools: Bash, Read, Write) ganha read,bash,write; um
  coordenador sem Bash ganha read,write. Nada de ls/grep/find, MCP (--no-mcp) nem ferramenta de extensão.
- Uma extensão (guarda.ts, a única carregada: --no-extensions -e guarda.ts) bloqueia no evento tool_call o
  que as regras não liberam. Erro no handler bloqueia (fail-safe, docs/extensions.md).
  - bash: só os prefixos Bash(<comando>:*) da --allowed, script pelo caminho absoluto, e `sleep N`.
    Recusa ; & | > < $ ` NUL e quebra de linha em qualquer lugar (encadear, redirecionar, ler o ambiente).
    `ls` e `mkdir` ficam de fora, como no opencode_agent.py.
  - read: só os arquivos Read() e as pastas Read()/Write()/Edit(). write: só nas pastas Write(); edit: só
    nas pastas Edit() (e Write(), como o Claude Code). Sem `..`, `~`, `file:` nem caractere de controle, e
    conferindo o caminho real (symlink) de TODAS as grafias que o Pi tentaria (espaços Unicode, NFD,
    apóstrofo curvo: readCandidates de dist/core/tools/path-utils.js).
- O Pi roda sem sessão gravada, sem extensões, skills, prompts, temas, AGENTS.md/CLAUDE.md, MCP nem confiança
  de projeto (--no-session --no-extensions --no-skills --no-prompt-templates --no-themes --no-context-files
  --no-mcp --no-approve --offline), com --agent-dir descartável (models.json e settings.json só desta
  rodada) e HOME descartável.
- Ambiente: o Pi e os comandos não recebem variável com nome de chave, token, segredo ou senha (lista do
  codex_agent.py), nem PI_*. A chave do modelo nunca vai em variável de ambiente: vem de --key-file (ou,
  por compatibilidade com o workflow do mobile, de LLM_API_KEY, que é tirada do ambiente) e é copiada
  pra um arquivo 0600 numa pasta 0700 do diretório descartável, fora da raiz e fora do HOME do agente.
  O models.json lê esse arquivo com "!cat" na hora da chamada; a guarda não deixa ler nada fora das pastas
  liberadas e nenhum comando permitido copia arquivo. Sem chave (app do Nonve), o proxy `llm` injeta o
  Authorization e o Pi manda um valor fictício.
- User-Agent próprio em toda chamada ao modelo (o Cloudflare do CLIProxy dá 403 sem UA conhecido).
- Isolamento de verdade é o contêiner: sem segredos, rede interna só até o clube local e o proxy do modelo.
  Regra de ferramenta não é fronteira de segurança (docs/security.md do Pi).

Os eventos do Pi (`pi --mode json`) vão pra --events. --max-turns para o Pi depois desse número de chamadas
de ferramenta e --timeout depois de S segundos (SIGTERM no grupo de processos, SIGKILL 30 s depois).
"""
import argparse
import fnmatch
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

VERSION = "0.2.0"
USER_AGENT = f"thainan-testadores-clube/{VERSION} (pi_agent; +https://github.com/nancmd77/thainan-umbrel-apps)"
NOT_FOR_COMMANDS = ["OPENAI_*", "CODEX_*", "ANTHROPIC_*", "CLAUDE_*", "LLM_*", "GITHUB_*", "ACTIONS_*",
                    "ARTIFACT_*", "RESULTS_*", "*KEY*", "*TOKEN*", "*SECRET*", "*PASSPHRASE*", "*PASSWORD*"]
REFUSED = (";", "&", "|", ">", "<", "$", "`", "\n", "\r", "\x00")
SKIP = ("ls", "mkdir")
NO_KEY = "sem-chave-o-proxy-injeta"
PI_NOTE = ("Pi runs this tester, not Claude Code. Read files with the read tool (it also shows you a screenshot)"
           "{write_tools}{bash_tool}. The working directory is {root}: keep it. {commands_line}"
           "Read only under {reads}. {writes_line}")


def grants(allowed, root=None, skip=SKIP, who="pi_agent"):
    """(prefixos de comando, caminhos de leitura, caminhos de escrita, caminhos de edição) de uma --allowedTools.

    Igual ao grants() do codex_agent.py (que junta Write e Edit): arquivo do repositório num prefixo ganha
    caminho absoluto; caminho de Read/Write/Edit só simples e dentro da raiz. Aqui Edit fica à parte, pra
    dar a ferramenta edit só a quem a pediu."""
    root = Path(root or Path.cwd()).resolve()
    commands, reads, writes, edits = [], [], [], []
    for kind, arg in re.findall(r"(Bash|Read|Write|Edit)\(([^)]*)\)", allowed or ""):
        if kind == "Bash":
            try:
                prefix = shlex.split(arg[:-2] if arg.endswith(":*") else arg)
            except ValueError:
                raise SystemExit(f"{who}: cannot read the command grant Bash({arg})")
            resolved_prefix = []
            for t in prefix:
                if "/" in t:
                    if ".." in Path(t).parts or t.startswith("~"):
                        raise SystemExit(f"{who}: refusing the command grant Bash({arg}): path outside repo")
                    if not t.startswith("/"):
                        resolved = (root / t).resolve()
                        if not resolved.is_relative_to(root):
                            raise SystemExit(f"{who}: refusing the command grant Bash({arg}): path outside repo")
                        t = str(resolved)
                resolved_prefix.append(t)
            if any(c in " ".join(resolved_prefix) for c in REFUSED):
                raise SystemExit(f"{who}: refusing the command grant Bash({arg}): shell character")
            if resolved_prefix and resolved_prefix[0] not in skip and resolved_prefix not in commands:
                commands.append(resolved_prefix)
            continue
        path = arg[2:] if arg.startswith("./") else arg
        path = path[:-3] if path.endswith("/**") else path
        parts = Path(path).parts
        resolved = (root / path).resolve() if path else root
        if (not path or not parts or path.startswith(("/", "~")) or Path(path).is_absolute()
                or ".." in parts or "*" in path
                or resolved == root or not resolved.is_relative_to(root)):
            raise SystemExit(f"{who}: refusing the path grant {kind}({arg}): only plain repo paths")
        target = {"Read": reads, "Write": writes, "Edit": edits}[kind]
        if path not in target:
            target.append(path)
    return commands, [p for p in reads if p not in writes and p not in edits], writes, edits


def tools_for(commands, reads, writes, edits):
    """As ferramentas do Pi que a --allowed pede, nada além."""
    tools = []
    if reads or writes or edits:
        tools.append("read")
    if commands:
        tools.append("bash")
    if writes:
        tools.append("write")
    if edits:
        tools.append("edit")
    return tools


GUARD_TS = r"""// Guarda do pi_agent.py: libera só o que a string --allowed libera. Erro aqui bloqueia (fail-safe).
import { realpathSync, existsSync } from "node:fs";
import { resolve, dirname, isAbsolute, sep } from "node:path";
const RULES = __RULES__;
const ROOT: string = RULES.root;
const UNICODE_SPACES = /[\u00A0\u2000-\u200A\u202F\u205F\u3000]/g;
// as grafias que o read do Pi 1.11 tenta (dist/core/tools/path-utils.js: forms/variants)
function variants(p: string): string[] {
  const out: string[] = [];
  for (const base of [p, p.replace(UNICODE_SPACES, " ")]) {
    const nfd = base.normalize("NFD");
    out.push(base, base.replace(/ (AM|PM)\./gi, "\u202F$1."), nfd, base.replace(/'/g, "\u2019"), nfd.replace(/'/g, "\u2019"));
  }
  return [...new Set(out)];
}
function real(p: string): string {
  // caminho real do arquivo, ou da pasta existente mais próxima (arquivo novo de write)
  let cur = isAbsolute(p) ? resolve(p) : resolve(ROOT, p);
  const rest: string[] = [];
  while (!existsSync(cur)) { const d = dirname(cur); if (d === cur) break; rest.unshift(cur.slice(d.length + (d.endsWith(sep) ? 0 : 1))); cur = d; }
  const base = realpathSync(cur);
  return rest.length ? resolve(base, ...rest) : base;
}
function inside(p: string, dirs: string[]): boolean {
  return dirs.some((d) => p === d || p.startsWith(d + sep));
}
function pathOf(input: any): string {
  const p = input?.path ?? input?.file_path ?? input?.filePath;
  if (typeof p !== "string" || !p) throw new Error("sem caminho");
  if (/[\x00-\x1f\x7f]/.test(p)) throw new Error("caminho com caractere de controle");
  if (p.startsWith("~") || /^file:/i.test(p)) throw new Error("caminho com ~ ou file:");
  if (p.split(/[\\/]/).includes("..")) throw new Error("caminho com ..");
  return p;
}
function allowed(input: any, dirs: string[], files: string[]): string {
  const p = pathOf(input);
  for (const v of variants(p)) {
    const r = real(v);
    if (!(inside(r, dirs) || files.includes(r))) return r;
  }
  return "";
}
export function bashOk(cmd: string): string {
  if (typeof cmd !== "string" || !cmd.trim()) return "comando inválido";
  for (const c of RULES.refused) if (cmd.includes(c)) return `o caractere ${JSON.stringify(c)} é recusado`;
  const t = cmd.trim();
  if (/^sleep [0-9]{1,3}(\.[0-9]+)?$/.test(t)) return "";
  for (const prefix of RULES.commands) {
    const head = prefix.join(" ");
    if (t === head || t.startsWith(head + " ")) return "";
  }
  return "só estes comandos rodam: " + RULES.commands.map((c: string[]) => c.join(" ") + " ...").join("; ") + "; sleep N";
}
export async function decide(name: string, input: any): Promise<{ block: true; reason: string } | undefined> {
  if (!RULES.tools.includes(name)) return { block: true, reason: "pi_agent: ferramenta não permitida: " + name };
  if (name === "bash") {
    const why = bashOk(input?.command);
    return why ? { block: true, reason: "pi_agent: comando recusado: " + why } : undefined;
  }
  if (name === "read") {
    const bad = allowed(input, RULES.readDirs, RULES.readFiles);
    return bad ? { block: true, reason: "pi_agent: leitura fora do permitido: " + bad } : undefined;
  }
  if (name === "write" || name === "edit") {
    const bad = allowed(input, name === "write" ? RULES.writeDirs : RULES.editDirs, []);
    return bad ? { block: true, reason: "pi_agent: escrita fora do permitido: " + bad } : undefined;
  }
  return { block: true, reason: "pi_agent: ferramenta não permitida: " + name };
}
export default function (pi: any) {
  pi.on("tool_call", async (event: any) => {
    try {
      return await decide(event.toolName, event.input ?? {});
    } catch (e: any) {
      return { block: true, reason: "pi_agent: recusado: " + (e?.message ?? String(e)) };
    }
  });
}
"""


def guard_rules(root, commands, reads, writes, edits, tools):
    def r(p):
        return str((root / p).resolve())
    def is_file(p):
        return (root / p).is_file() or (not (root / p).exists() and bool(Path(p).suffix))
    write_dirs = sorted({r(w) for w in writes})
    edit_dirs = sorted({r(e) for e in edits} | set(write_dirs))
    read_dirs = sorted({r(p) for p in reads if not is_file(p)} | set(edit_dirs))
    read_files = sorted({r(p) for p in reads if is_file(p)})
    return {"root": str(root), "tools": tools, "commands": commands, "refused": list(REFUSED),
            "readDirs": read_dirs, "readFiles": read_files, "writeDirs": write_dirs, "editDirs": edit_dirs}


def models_json(base_url, model, key_file):
    """models.json do agent-dir descartável: um provedor OpenAI Responses só com o modelo da rodada."""
    provider, _, mid = model.partition("/")
    api_key = ("!cat " + shlex.quote(str(key_file))) if key_file else NO_KEY
    return {"providers": {provider: {
        "name": provider, "baseUrl": base_url, "api": "openai-responses", "apiKey": api_key, "authHeader": True,
        "headers": {"User-Agent": USER_AGENT},
        "models": [{"id": mid, "name": mid, "reasoning": True, "contextWindow": 1050000, "maxTokens": 128000,
                    "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0}, "input": ["text", "image"]}]}}}


def check_base_url(raw):
    """URL base OpenAI-compatível: http só pra host interno sem ponto (llm, localhost) ou 127.0.0.1."""
    from urllib.parse import urlsplit
    url = (raw or "").strip().rstrip("/")
    p = urlsplit(url)
    if not url or any(c.isspace() for c in url) or p.username or p.password or p.query or p.fragment or not p.hostname:
        raise SystemExit("pi_agent: --base-url inválida (sem credencial, query ou fragmento)")
    internal = p.hostname in ("localhost", "127.0.0.1", "::1") or "." not in p.hostname
    if p.scheme != "https" and not (p.scheme == "http" and internal):
        raise SystemExit("pi_agent: --base-url tem de ser https:// (http só pro proxy interno, ex. http://llm:8317/v1)")
    if p.path.endswith(("/chat/completions", "/responses")):
        raise SystemExit("pi_agent: --base-url é a base /v1, não o endpoint")
    return url


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else 0


def summary(events, model, stopped, code, errors, seconds, why_stopped="max_turns"):
    """Um resultado no formato de `claude -p --output-format json` a partir dos eventos do Pi."""
    turns, last, failure, retry_err = 0, "", "", ""
    usage = {"input_tokens": 0, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 0}
    cost, settled, aborted = 0.0, False, False
    for e in events:
        if not isinstance(e, dict):
            continue
        kind = e.get("type")
        if kind == "tool_execution_start" and not e.get("parentToolCallId"):
            turns += 1
        elif kind == "message_end":
            m = e.get("message") if isinstance(e.get("message"), dict) else {}
            if m.get("role") != "assistant":
                continue
            u = m.get("usage") if isinstance(m.get("usage"), dict) else {}
            usage["input_tokens"] += int(_num(u.get("input")))
            usage["output_tokens"] += int(_num(u.get("output")))
            usage["cache_read_input_tokens"] += int(_num(u.get("cacheRead")))
            usage["cache_creation_input_tokens"] += int(_num(u.get("cacheWrite")))
            c = u.get("cost") if isinstance(u.get("cost"), dict) else {}
            cost += float(_num(c.get("total")))
            texts = [b.get("text", "") for b in (m.get("content") or []) if isinstance(b, dict) and b.get("type") == "text"]
            if any(isinstance(t, str) and t.strip() for t in texts):
                last = "\n".join(t for t in texts if isinstance(t, str) and t.strip())
            if m.get("stopReason") in ("error", "aborted"):
                failure = f"Pi {m.get('stopReason')}: {m.get('errorMessage') or ''}".strip()
            else:
                failure = ""   # uma resposta boa depois de uma falha com retry: a falha passou
        elif kind == "auto_retry_start" and e.get("errorMessage"):
            retry_err = str(e.get("errorMessage"))
        elif kind == "agent_settled":
            settled = True
            aborted = bool(e.get("aborted"))
    err_tail = (errors if isinstance(errors, str) else "".join(errors))[-2000:]
    if not failure and not turns and not last:
        failure = err_tail.strip() or retry_err or "Pi terminou sem comando e sem resposta"
    if stopped:
        subtype = "error_max_turns" if why_stopped == "max_turns" else "error_during_execution"
    elif settled and not aborted and not failure and code == 0:
        subtype = "success"
    else:
        subtype = "error"
    result_text = failure or last or err_tail
    if stopped and why_stopped == "timeout":
        result_text = f"pi_agent: parado pelo --timeout ({int(seconds)} s). " + (last or result_text)
    result = {"type": "result", "agent": "pi", "subtype": subtype, "is_error": subtype != "success",
              "num_turns": turns, "duration_ms": int(seconds * 1000),
              "result": result_text, "usage": usage,
              "modelUsage": {model: {"inputTokens": usage["input_tokens"], "outputTokens": usage["output_tokens"],
                                     "cacheReadInputTokens": usage["cache_read_input_tokens"],
                                     "cacheCreationInputTokens": usage["cache_creation_input_tokens"]}}}
    if cost > 0:   # 0 numa assinatura/proxy: sem preço pra mostrar
        result["total_cost_usd"] = cost
    return result


def _signal(proc, sig):
    try:
        os.killpg(proc.pid, sig)
    except OSError:
        pass


def _drain(stream, into):
    t = threading.Thread(target=lambda: into.extend(stream), daemon=True)
    t.start()
    return t


def read_key(args):
    """A chave do modelo: --key-file, ou LLM_API_KEY (compatível com o workflow do mobile). Nunca vai pro Pi pelo ambiente."""
    if args.key_file:
        try:
            key = Path(args.key_file).read_text(encoding="utf-8").strip()
        except OSError as e:
            raise SystemExit(f"pi_agent: não li --key-file: {e.strerror}")
        if not key:
            raise SystemExit("pi_agent: --key-file vazio")
        return key
    return (os.environ.get("LLM_API_KEY") or "").strip()


def child_env(home, agent):
    """O ambiente do Pi e dos comandos: sem chave, token, segredo, senha nem PI_*; HOME e agent-dir descartáveis."""
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("PI_") and not any(fnmatch.fnmatchcase(k.upper(), p) for p in NOT_FOR_COMMANDS)}
    env.update(PI_CODING_AGENT_DIR=str(agent), PI_TELEMETRY="0", DO_NOT_TRACK="1", PI_OFFLINE="1",
               HOME=str(home), XDG_CONFIG_HOME=str(home / ".config"), XDG_CACHE_HOME=str(home / ".cache"),
               XDG_DATA_HOME=str(home / ".local" / "share"), XDG_STATE_HOME=str(home / ".local" / "state"))
    return env


def build(args, root, tmp):
    """Monta o diretório descartável e devolve (cmd, env, rules). Separado do run() pros testes."""
    if "/" not in args.model:
        raise SystemExit(f"pi_agent: o modelo é provedor/modelo, por exemplo cliproxy/gpt-6.2-sol, não '{args.model}'")
    if re.search(r"[\s\"'*?\[\]{}\\$`<>;&|]", str(root)):
        raise SystemExit(f"pi_agent: rode de uma pasta sem espaço, aspas ou curinga: {root}")
    if args.results_root:
        rr = Path(args.results_root).resolve()
        if root == rr or not root.is_relative_to(rr):
            raise SystemExit(f"pi_agent: a pasta da rodada ({root}) tem de ficar dentro de --results-root ({rr})")
    commands, reads, writes, edits = grants(args.allowed, root)
    if not writes:
        raise SystemExit("pi_agent: sem Write() na --allowed: o agente não teria onde escrever o relatório")
    for w in writes + edits:
        (root / w).mkdir(parents=True, exist_ok=True)
    tools = tools_for(commands, reads, writes, edits)
    base_url = check_base_url(args.base_url or "http://llm:8317/v1")
    key = read_key(args)
    home, agent, sec = tmp / "home", tmp / "agent", tmp / "sec"
    for d in (home, agent, sec):
        d.mkdir(mode=0o700)
    key_file = None
    if key:
        key_file = sec / "key"
        fd = os.open(key_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(key)
    (agent / "models.json").write_text(json.dumps(models_json(base_url, args.model, key_file), indent=1), encoding="utf-8")
    (agent / "settings.json").write_text(json.dumps({"packages": [], "skills": [], "quietStartup": True}), encoding="utf-8")
    rules = guard_rules(root, commands, reads, writes, edits, tools)
    guard = tmp / "guarda.ts"
    guard.write_text(GUARD_TS.replace("__RULES__", json.dumps(rules)), encoding="utf-8")
    cmds = "; ".join("`" + " ".join(c) + " ...`" for c in commands)
    note = PI_NOTE.format(
        root=root,
        write_tools=", write them with the write tool" + (" or the edit tool" if edits else "") if writes else "",
        bash_tool=", and run commands with the bash tool" if commands else "",
        commands_line=(f"Commands run only in this form, one command per call: {cmds}; `sleep N`. Write the script "
                       "paths in full, as shown. Pipes, chained commands, redirections, `$`, `&`, `;` and "
                       "backticks are refused. ") if commands else "There is no shell here. ",
        reads=", ".join(reads + writes + edits),
        writes_line=f"Write your files only under {', '.join(writes + edits)}.")
    system = Path(args.system_prompt_file).read_text(encoding="utf-8") if args.system_prompt_file else ""
    sp = tmp / "system.md"
    sp.write_text((system + "\n\n" + note).strip() + "\n", encoding="utf-8")
    pi = shutil.which(args.pi) or (args.pi if os.path.isfile(args.pi) and os.access(args.pi, os.X_OK) else None)
    if not pi:
        raise SystemExit(f"pi_agent: {args.pi} não está no PATH (npm i @earendil-works/pi-coding-agent@1.11.0)")
    cmd = [pi, "--mode", "json", "--no-session", "--agent-dir", str(agent),
           "--no-extensions", "-e", str(guard), "--no-skills", "--no-prompt-templates", "--no-themes",
           "--no-context-files", "--no-mcp", "--no-approve", "--offline",
           "--tools", ",".join(tools), "--system-prompt", str(sp),
           "--model", args.model, "--thinking", args.thinking, "--", args.prompt]
    return cmd, child_env(home, agent), rules


def run(args, out=sys.stdout):
    root = Path.cwd().resolve()
    tmp = Path(tempfile.mkdtemp(prefix="pi-agent-"))
    os.chmod(tmp, 0o700)
    events_file = None
    events, stopped, why, done, start = [], False, "max_turns", 0, time.time()
    try:
        cmd, env, _ = build(args, root, tmp)
        events_file = open(args.events, "w", encoding="utf-8") if args.events else None
        # grupo de processos próprio: parar o Pi também para os comandos que ele abriu
        proc = subprocess.Popen(cmd, cwd=root, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                                start_new_session=True)
        errors = []
        reader = _drain(proc.stderr, errors)
        fired = threading.Event()
        timer = None
        if args.timeout:
            def on_timeout():
                fired.set()
                _signal(proc, signal.SIGTERM)
            timer = threading.Timer(args.timeout, on_timeout)
            timer.daemon = True
            timer.start()
        for line in proc.stdout:
            if events_file:
                events_file.write(line)
                events_file.flush()
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            events.append(event)
            if event.get("type") == "tool_execution_start" and not event.get("parentToolCallId"):
                done += 1
            if args.max_turns and done >= args.max_turns:
                stopped = True
                _signal(proc, signal.SIGTERM)
                break
        if timer:
            timer.cancel()
        if fired.is_set() and not stopped:
            stopped, why = True, "timeout"
        try:
            code = proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            _signal(proc, signal.SIGKILL)
            code = proc.wait()
        reader.join(timeout=5)
        for stream in (proc.stdout, proc.stderr):
            try:
                stream.close()
            except OSError:
                pass
        err_text = "".join(errors)
        sys.stderr.write(err_text)
        result = summary(events, args.model, stopped, code, err_text, time.time() - start, why)
        out.write(json.dumps(result) + "\n")
        out.flush()
        return result
    finally:
        if events_file:
            events_file.close()
        shutil.rmtree(tmp, ignore_errors=True)


def parser():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--model", default="cliproxy/gpt-6.2-sol", help="provedor/modelo (o provedor vira o nome no models.json)")
    ap.add_argument("--thinking", default="medium", choices=["off", "minimal", "low", "medium", "high", "xhigh", "max"])
    ap.add_argument("--prompt", required=True)
    ap.add_argument("--allowed", required=True, help="a string --allowedTools do Claude Code da rodada")
    ap.add_argument("--max-turns", type=int, default=400)
    ap.add_argument("--timeout", type=int, default=0, help="segundos; 0 = sem limite")
    ap.add_argument("--system-prompt-file", default="")
    ap.add_argument("--events", help="onde vão os eventos do Pi (JSONL)")
    ap.add_argument("--base-url", default=None, help="URL base OpenAI Responses (padrão: proxy llm do app, http://llm:8317/v1)")
    ap.add_argument("--key-file", default="", help="arquivo com a chave do modelo (fora da pasta da rodada); sem ele, LLM_API_KEY ou nenhuma")
    ap.add_argument("--results-root", default="", help="a pasta da rodada (cwd) tem de ficar dentro desta")
    ap.add_argument("--pi", default="pi", help=argparse.SUPPRESS)
    return ap


def main(argv=None):
    result = run(parser().parse_args(argv))
    return 0 if result["subtype"] == "success" else 1


if __name__ == "__main__":
    sys.exit(main())
