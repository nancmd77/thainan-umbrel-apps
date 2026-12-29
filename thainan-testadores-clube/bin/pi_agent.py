"""Runs a web tester with Pi (pi-coding-agent 1.11.0) instead of Claude Code.

Molde: scripts/codex_agent.py e scripts/opencode_agent.py do mobile-agent-testers
(https://github.com/pierridotite/mobile-agent-testers, MIT, commit 5d7ccc9). Mesma missão (o brief do
web-tester do web-agent-testers), mesmos comandos permitidos (a string --allowed no formato
--allowedTools do Claude Code) e o mesmo resultado no stdout (um objeto JSON no formato de
`claude -p --output-format json`: type, subtype, is_error, num_turns, duration_ms, result, usage,
modelUsage), que agent_status.py e ecr_trace.py leem.

Uso: python3 pi_agent.py --model cliproxy/gpt-6.2-sol --thinking medium --prompt TEXTO --allowed "$ALLOWED"
         [--max-turns 400] [--system-prompt-file brief.md] [--events runs/<p>/agent-events.jsonl]
         [--base-url http://llm:8317/v1] [--pi /caminho/pi]

O Pi não tem sandbox nem trava de comandos própria. Este adaptador põe as mesmas regras dos outros dois:
- Uma extensão (guarda.ts) num diretório de agente descartável bloqueia, no evento tool_call, tudo que as
  regras não liberam (o Pi trata erro no tool_call como bloqueio, fail-safe):
  - bash: só os prefixos Bash(<comando>:*) da --allowed, script pelo caminho absoluto, mais `sleep`.
    Recusa ; & | > < $ ` e quebra de linha em qualquer lugar do comando (encadear, redirecionar, ler o
    ambiente). `ls` e `mkdir` ficam de fora, como no opencode_agent.py.
  - read: só os arquivos Read() e as pastas Read()/Write(), sem `..`, conferindo o caminho real (symlink).
  - write/edit: só dentro das pastas Write()/Edit().
  - qualquer outra ferramenta: recusada (só read, bash, write e edit são oferecidas ao modelo).
- O Pi roda sem sessão gravada, sem extensões, skills, prompts, temas, AGENTS.md/CLAUDE.md, MCP nem
  confiança de projeto (--no-extensions -e guarda.ts --no-skills --no-prompt-templates --no-themes
  --no-context-files --no-mcp --no-approve --no-session), com --agent-dir descartável.
- Ambiente: os comandos não recebem variável com nome de chave, token, segredo ou senha (lista do
  codex_agent.py). A chave do modelo (LLM_API_KEY), se houver, vai num arquivo do diretório
  descartável que a guarda não deixa ler e nenhum comando permitido copia. No app do Nonve não há chave
  nenhuma no contêiner: o proxy `llm` injeta o Authorization, e o Pi manda um valor fictício.
- Isolamento de verdade é o contêiner (sem segredos, rede interna só até o clube local e o proxy do
  modelo): docs/security.md do Pi diz que regra de ferramenta não é fronteira de segurança.

Os eventos do Pi (`pi --mode json`) vão pra --events. --max-turns para o Pi depois desse número de
chamadas de ferramenta (SIGTERM no grupo de processos).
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

NOT_FOR_COMMANDS = ["OPENAI_*", "CODEX_*", "ANTHROPIC_*", "CLAUDE_*", "LLM_*", "GITHUB_*", "ACTIONS_*",
                    "ARTIFACT_*", "RESULTS_*", "*KEY*", "*TOKEN*", "*SECRET*", "*PASSPHRASE*", "*PASSWORD*"]
REFUSED = (";", "&", "|", ">", "<", "$", "`", "\n", "\r")
SKIP = ("ls", "mkdir")
TOOLS = "read,bash,write,edit"
PI_NOTE = ("Pi runs this tester, not Claude Code. Read files with the read tool (it also shows you a screenshot), "
           "write them with the write or edit tool, and run commands with the bash tool. The working directory is "
           "{root}: keep it. Commands run only in this form, one command per call: {commands}. Write the script "
           "paths in full, as shown. Pipes, chained commands, redirections, `$`, `&`, `;` and backticks are "
           "refused. Read only under {reads}. Write your files only under {writes}.")


def grants(allowed, root=None, skip=SKIP, who="pi_agent"):
    """(prefixos de comando, caminhos de leitura, caminhos de escrita) de uma string --allowedTools.

    Igual ao grants() do codex_agent.py: arquivo do repositório num prefixo ganha caminho absoluto;
    caminho de Read/Write só simples e dentro da raiz."""
    root = Path(root or Path.cwd()).resolve()
    commands, reads, writes = [], [], []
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
        target = reads if kind == "Read" else writes
        if path not in target:
            target.append(path)
    return commands, [p for p in reads if p not in writes], writes


GUARD_TS = r"""// Guarda do pi_agent.py: libera só o que a string --allowed libera. Erro aqui bloqueia (fail-safe).
import { realpathSync, existsSync } from "node:fs";
import { resolve, dirname, sep } from "node:path";
const RULES = __RULES__;
const ROOT = RULES.root;
function real(p: string): string {
  // caminho real do arquivo, ou da pasta existente mais próxima (arquivo novo de write)
  let cur = resolve(ROOT, p);
  const rest: string[] = [];
  while (!existsSync(cur)) { const d = dirname(cur); if (d === cur) break; rest.unshift(cur.slice(d.length + 1)); cur = d; }
  const base = realpathSync(cur);
  return rest.length ? resolve(base, ...rest) : base;
}
function inside(p: string, dirs: string[]): boolean {
  return dirs.some((d) => p === d || p.startsWith(d + sep));
}
function pathOf(input: any): string {
  const p = input?.path ?? input?.file_path ?? input?.filePath;
  if (typeof p !== "string" || !p) throw new Error("sem caminho");
  if (p.split(/[\\/]/).includes("..")) throw new Error("caminho com ..");
  return p;
}
function bashOk(cmd: string): string {
  if (typeof cmd !== "string") return "comando inválido";
  for (const c of RULES.refused) if (cmd.includes(c)) return `o caractere ${JSON.stringify(c)} é recusado`;
  const t = cmd.trim();
  if (/^sleep [0-9]{1,3}(\.[0-9]+)?$/.test(t)) return "";
  for (const prefix of RULES.commands) {
    const head = prefix.join(" ");
    if (t === head || t.startsWith(head + " ")) return "";
  }
  return "só estes comandos rodam: " + RULES.commands.map((c: string[]) => c.join(" ") + " ...").join("; ") + "; sleep N";
}
export default function (pi: any) {
  pi.on("tool_call", async (event: any) => {
    const name = event.toolName;
    const input = event.input ?? {};
    if (name === "bash") {
      const why = bashOk(input.command);
      if (why) return { block: true, reason: "pi_agent: comando recusado: " + why };
      return;
    }
    if (name === "read") {
      const p = real(pathOf(input));
      if (inside(p, RULES.readDirs) || RULES.readFiles.includes(p)) return;
      return { block: true, reason: "pi_agent: leitura fora do permitido: " + p };
    }
    if (name === "write" || name === "edit") {
      const p = real(pathOf(input));
      if (inside(p, RULES.writeDirs)) return;
      return { block: true, reason: "pi_agent: escrita fora do permitido: " + p };
    }
    return { block: true, reason: "pi_agent: ferramenta não permitida: " + name };
  });
}
"""


def guard_rules(root, commands, reads, writes):
    def r(p):
        return str((root / p).resolve())
    read_dirs = [r(p) for p in reads if (root / p).is_dir() or not Path(p).suffix] + [r(w) for w in writes]
    read_files = [r(p) for p in reads if (root / p).is_file() or Path(p).suffix]
    return {"root": str(root), "commands": commands, "refused": list(REFUSED),
            "readDirs": sorted(set(read_dirs)), "readFiles": sorted(set(read_files)), "writeDirs": [r(w) for w in writes]}


def models_json(base_url, model, key_file):
    provider, _, mid = model.partition("/")
    api_key = ("!cat " + shlex.quote(str(key_file))) if key_file else "sem-chave-o-proxy-injeta"
    return {"providers": {provider: {
        "name": provider, "baseUrl": base_url, "api": "openai-responses", "apiKey": api_key, "authHeader": True,
        "headers": {"User-Agent": "thainan-testadores-clube/0.1 (pi_agent)"},
        "models": [{"id": mid, "name": mid, "reasoning": True, "contextWindow": 1050000, "maxTokens": 128000,
                    "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0}, "input": ["text", "image"]}]}}}


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else 0


def summary(events, model, stopped, code, errors, seconds):
    """Um resultado no formato de `claude -p --output-format json` a partir dos eventos do Pi."""
    turns, last, failure = 0, "", ""
    usage = {"input_tokens": 0, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 0}
    cost, settled = 0.0, False
    for e in events:
        kind = e.get("type")
        if kind == "tool_execution_start":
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
            if any(t.strip() for t in texts):
                last = "\n".join(t for t in texts if t.strip())
            if m.get("stopReason") in ("error", "aborted"):
                failure = f"Pi {m.get('stopReason')}: {m.get('errorMessage') or ''}".strip()
            else:
                failure = ""   # uma resposta boa depois de uma falha com retry: a falha passou
        elif kind == "agent_settled":
            settled = True
    if not failure and not turns and not last:
        failure = errors[-2000:] or "Pi terminou sem comando e sem resposta"
    if stopped:
        subtype = "error_max_turns"
    elif settled and not failure and code == 0:
        subtype = "success"
    else:
        subtype = "error"
    result = {"type": "result", "agent": "pi", "subtype": subtype, "is_error": subtype != "success",
              "num_turns": turns, "duration_ms": int(seconds * 1000),
              "result": failure or last or errors[-2000:], "usage": usage,
              "modelUsage": {model: {"inputTokens": usage["input_tokens"], "outputTokens": usage["output_tokens"],
                                     "cacheReadInputTokens": usage["cache_read_input_tokens"],
                                     "cacheCreationInputTokens": usage["cache_creation_input_tokens"]}}}
    if cost > 0:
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


def run(args, out=sys.stdout):
    pi = shutil.which(args.pi) or (args.pi if os.path.isfile(args.pi) else None)
    if not pi:
        raise SystemExit(f"pi_agent: {args.pi} não está no PATH (npm i @earendil-works/pi-coding-agent@1.11.0)")
    if "/" not in args.model:
        raise SystemExit(f"pi_agent: o modelo é provedor/modelo, por exemplo cliproxy/gpt-6.2-sol, não '{args.model}'")
    root = Path.cwd().resolve()
    if re.search(r"[\s\"'*?\[\]{}\\$`<>]", str(root)):
        raise SystemExit(f"pi_agent: rode de uma pasta sem espaço, aspas ou curinga: {root}")
    commands, reads, writes = grants(args.allowed, root)
    if not writes:
        raise SystemExit("pi_agent: sem Write() na --allowed: o agente não teria onde escrever o relatório")
    for w in writes:
        (root / w).mkdir(parents=True, exist_ok=True)
    base_url = args.base_url or os.environ.get("PI_BASE_URL") or "http://llm:8317/v1"
    key = os.environ.get("LLM_API_KEY") or ""
    home = Path(tempfile.mkdtemp(prefix="pi-agent-"))
    os.chmod(home, 0o700)
    events_file = None
    events, stopped, done, start = [], False, 0, time.time()
    try:
        events_file = open(args.events, "w", encoding="utf-8") if args.events else None
        key_file = None
        if key:
            key_file = home / "key"
            key_file.touch(mode=0o600)
            key_file.write_text(key, encoding="utf-8")
        agent = home / "agent"
        agent.mkdir()
        (agent / "models.json").write_text(json.dumps(models_json(base_url, args.model, key_file), indent=1), encoding="utf-8")
        (agent / "settings.json").write_text(json.dumps({"defaultProjectTrust": "never", "quietStartup": True}), encoding="utf-8")
        rules = guard_rules(root, commands, reads, writes)
        guard = home / "guarda.ts"
        guard.write_text(GUARD_TS.replace("__RULES__", json.dumps(rules)), encoding="utf-8")
        note = PI_NOTE.format(root=root, commands="; ".join("`" + " ".join(c) + " ...`" for c in commands) or "none",
                              reads=", ".join(reads + writes), writes=", ".join(writes))
        system = Path(args.system_prompt_file).read_text(encoding="utf-8") if args.system_prompt_file else ""
        sp = home / "system.md"
        sp.write_text((system + "\n\n" + note).strip() + "\n", encoding="utf-8")
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("PI_") and not any(fnmatch.fnmatchcase(k.upper(), p) for p in NOT_FOR_COMMANDS)}
        env.update(PI_CODING_AGENT_DIR=str(agent), PI_TELEMETRY="0", DO_NOT_TRACK="1", PI_OFFLINE="1",
                   HOME=str(home))
        cmd = [pi, "--mode", "json", "--no-session", "--agent-dir", str(agent),
               "--no-extensions", "-e", str(guard), "--no-skills", "--no-prompt-templates", "--no-themes",
               "--no-context-files", "--no-mcp", "--no-approve", "--offline",
               "--tools", TOOLS, "--system-prompt", str(sp),
               "--model", args.model, "--thinking", args.thinking, "--", args.prompt]
        proc = subprocess.Popen(cmd, cwd=root, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                                start_new_session=True)
        errors = []
        reader = _drain(proc.stderr, errors)
        deadline = start + args.timeout if args.timeout else None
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
            if event.get("type") == "tool_execution_start":
                done += 1
            if (args.max_turns and done >= args.max_turns) or (deadline and time.time() > deadline):
                stopped = True
                _signal(proc, signal.SIGTERM)
                break
        try:
            code = proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            _signal(proc, signal.SIGKILL)
            code = proc.wait()
        reader.join(timeout=5)
        err_text = "".join(errors)
        sys.stderr.write(err_text)
        result = summary(events, args.model, stopped, code, err_text, time.time() - start)
        out.write(json.dumps(result) + "\n")
        return result
    finally:
        if events_file:
            events_file.close()
        shutil.rmtree(home, ignore_errors=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--model", default="cliproxy/gpt-6.2-sol", help="provedor/modelo do models.json")
    ap.add_argument("--thinking", default="medium")
    ap.add_argument("--prompt", required=True)
    ap.add_argument("--allowed", required=True, help="a string --allowedTools do Claude Code da rodada")
    ap.add_argument("--max-turns", type=int, default=400)
    ap.add_argument("--timeout", type=int, default=0, help="segundos; 0 = sem limite")
    ap.add_argument("--system-prompt-file", default="")
    ap.add_argument("--events", help="onde vão os eventos do Pi (JSONL)")
    ap.add_argument("--base-url", default=None, help="URL base OpenAI Responses (padrão: proxy llm do app)")
    ap.add_argument("--pi", default="pi", help=argparse.SUPPRESS)
    result = run(ap.parse_args(argv))
    return 0 if result["subtype"] == "success" else 1


if __name__ == "__main__":
    sys.exit(main())
