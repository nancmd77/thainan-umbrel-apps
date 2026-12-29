#!/usr/bin/env python3
"""Robô do thainan-nod (Nod da n8n). Usado por .github/workflows/thainan-nod.yml.

detect: acha a release estável mais nova do n8n-io/nod (tag nod-vX.Y.Z, sem draft nem prerelease) e compara
        com thainan-nod/image/UPSTREAM_TAG. Só segue release, nunca cada commit da main. Nunca volta versão.
        FORCE=true refaz a versão atual como <versão>-rN (ex.: mudança no modelo do compose).
        TAG=nod-vX.Y.Z escolhe uma release específica (também não volta versão sem FORCE).
apply:  grava a versão nova: docker-compose.yml gerado do modelo (image/docker-compose.template.yml) com as
        imagens fixadas por digest, version/releaseNotes no umbrel-app.yml, UPSTREAM_TAG/UPSTREAM_COMMIT.
"""
import json, os, re, sys, urllib.request

UP = "n8n-io/nod"
APP = "thainan-nod"
IMG = "ghcr.io/nancmd77/thainan-nod"
TAG_RE = re.compile(r"nod-v(\d+)\.(\d+)\.(\d+)")


def api(path):
    h = {"Accept": "application/vnd.github+json", "User-Agent": "thainan-nod-robo"}
    if os.environ.get("GITHUB_TOKEN"):
        h["Authorization"] = "Bearer " + os.environ["GITHUB_TOKEN"]
    with urllib.request.urlopen(urllib.request.Request("https://api.github.com" + path, headers=h), timeout=30) as r:
        return json.loads(r.read())


def api_list(path):
    r = api(path)
    return r if isinstance(r, list) else []


def ver(tag):
    m = TAG_RE.fullmatch(tag or "")
    return tuple(int(x) for x in m.groups()) if m else None


def read(path, default=""):
    try:
        return open(path).read().strip()
    except FileNotFoundError:
        return default


def out(**kw):
    with open(os.environ.get("GITHUB_OUTPUT", "/dev/null"), "a") as f:
        for k, v in kw.items():
            f.write(f"{k}={v}\n")
    for k, v in kw.items():
        print(f"{k}={v}")


def detect():
    cur_tag = read(f"{APP}/image/UPSTREAM_TAG")
    cur_commit = read(f"{APP}/image/UPSTREAM_COMMIT")
    meta = open(f"{APP}/umbrel-app.yml").read()
    cur_version = re.search(r'^version:\s*"?([^"\n]+)"?', meta, re.M)[1]
    force = os.environ.get("FORCE", "false") == "true"
    want = (os.environ.get("TAG") or "").strip()

    rels = []
    for page in (1, 2, 3):
        batch = api(f"/repos/{UP}/releases?per_page=100&page={page}")
        rels += batch
        if len(batch) < 100:
            break
    stable = {r["tag_name"]: r for r in rels if not r["draft"] and not r["prerelease"] and ver(r["tag_name"])}
    if not stable:
        sys.exit("nenhuma release estável nod-vX.Y.Z encontrada")
    if want:
        if want not in stable:
            sys.exit(f"{want} não é release estável do {UP}")
        tag = want
    else:
        tag = max(stable, key=ver)

    if tag == cur_tag and not force:
        print(f"{tag} já está publicada ({cur_version}); nada a fazer")
        out(changed="false", tag=tag, current=cur_tag or cur_commit)
        return
    if cur_tag and ver(tag) < ver(cur_tag) and not force:
        print(f"{tag} é mais velha que {cur_tag}; não volto versão")
        out(changed="false", tag=tag, current=cur_tag)
        return

    commit = api(f"/repos/{UP}/commits/{tag}")["sha"]
    base = tag[len("nod-v"):]
    if tag == cur_tag:  # FORCE na mesma release: <versão>-rN
        m = re.fullmatch(re.escape(base) + r"(?:-r(\d+))?", cur_version)
        version = f"{base}-r{int(m[1] or 0) + 1}" if m else f"{base}-r1"
    else:
        version = base
    # nunca reaproveita tag git da loja (ex.: depois de reverter um bump): pula para o próximo -rN livre
    repo = os.environ.get("GITHUB_REPOSITORY", "nancmd77/thainan-umbrel-apps")
    used = {r["ref"].rsplit("/", 1)[1] for r in api_list(f"/repos/{repo}/git/matching-refs/tags/{APP}-v{base}")}
    n = int(re.search(r"-r(\d+)$", version)[1]) if re.search(r"-r(\d+)$", version) else 0
    while f"{APP}-v{version}" in used:
        n += 1
        version = f"{base}-r{n}"
    out(changed="true", tag=tag, commit=commit, short=commit[:7], version=version,
        current=cur_tag or cur_commit, release_url=stable[tag]["html_url"])


def apply():
    tag, commit, version, url = (os.environ[k] for k in ("TAG", "COMMIT", "VERSION", "RELEASE_URL"))
    short = commit[:7]
    refs = {}
    for name in ("server", "browser", "workspace", "runtime"):
        d = os.environ[f"DIGEST_{name.upper()}"].strip()
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", d):
            sys.exit(f"digest inválido para {name}: {d!r}")
        refs[name] = f"{IMG}:{name}-{short}@{d}"
    comp = open(f"{APP}/image/docker-compose.template.yml").read()
    for name, ref in refs.items():
        comp = comp.replace(f"__IMG_{name.upper()}__", ref)
    if "__IMG_" in comp:
        sys.exit("modelo do compose tem marcador sem imagem")
    open(f"{APP}/docker-compose.yml", "w").write(comp)

    meta = open(f"{APP}/umbrel-app.yml").read()
    meta = re.sub(r"^version:.*$", f'version: "{version}"', meta, count=1, flags=re.M)
    nota = (f"Nod {version}: release {tag} do n8n-io/nod (commit {short}), publicada pelo robô diário da loja. "
            f"Notas da release: {url}")
    meta = re.sub(r"^releaseNotes:.*?(?=^\S|\Z)", f"releaseNotes: >-\n  {nota}\n", meta, count=1, flags=re.M | re.S)
    open(f"{APP}/umbrel-app.yml", "w").write(meta)
    open(f"{APP}/image/UPSTREAM_TAG", "w").write(tag + "\n")
    open(f"{APP}/image/UPSTREAM_COMMIT", "w").write(commit + "\n")
    if os.path.exists(f"{APP}/docker-proxy.mjs"):  # desde 0.11.4 vai dentro da imagem runtime
        os.remove(f"{APP}/docker-proxy.mjs")
    print(f"{APP} -> {version} ({tag}, {short})")


if __name__ == "__main__":
    {"detect": detect, "apply": apply}[sys.argv[1]]()
