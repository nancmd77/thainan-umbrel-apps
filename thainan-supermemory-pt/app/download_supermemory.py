#!/usr/bin/env python3
"""
download_supermemory.py - Garante a presença e integridade do binário oficial
supermemory-server (Linux x64) da release server-v0.0.9.

Patches de mesmo tamanho aplicados no binário:
1. noSleep (schema e fábrica de atores): atores não dormem (1.0.3+).
2. Intervalo do despejo do banco (1.0.13): `oq5=1e4` (10 s) -> `oq5=6e5` (10 min).
   O servidor regrava o banco inteiro (~260 MB, tar gzip do PGlite) a cada `oq5` ms
   enquanto houver mudança; com 10 s isso era a maior escrita do SSD do Nonve.
   A doc oficial diz que o intervalo não é configurável
   (https://supermemory.ai/docs/self-hosting/configuration.md, "Database snapshots").
   Esse patch é obrigatório: se a sequência não aparecer exatamente 1 vez, o script
   sai com erro e o container não sobe com o binário errado.
"""

import hashlib
import os
import sys
import urllib.request

EXPECTED_SHA256 = "d7987ecbf2b024c6de9d167becbcfcaabce447169b41d6f56db86f87d5187984"
# Binário com os 3 patches (noSleep x2 + despejo a cada 10 min), 1.0.13+.
PATCHED_SHA256 = "66386fc5a9b54e25df052bb9d0cc10191c128bf77b73290580351f50dfdff3d1"
# Binário só com os patches noSleep (1.0.3 a 1.0.12): ainda precisa do patch do despejo.
LEGACY_PATCHED_SHA256 = "379d840001ee900fc23686fd0b4cacb3ad5b186fef3bf27f73661667744880fe"
DOWNLOAD_URL = "https://github.com/supermemoryai/supermemory/releases/download/server-v0.0.9/supermemory-server-linux-x64"
DEFAULT_BIN_PATH = "/data/bin/supermemory-server"

ORIGINAL_TARGET = b"noSleep:x.boolean().default(!1)"
PATCHED_TARGET = b"noSleep:x.boolean().default(!0)"

ORIGINAL_CALLER_TARGET = b"noSleep:$.noSleep"
PATCHED_CALLER_TARGET = b"noSleep:!0       "

# Intervalo do despejo (snapshot) do banco, em ms. Contexto completo da declaração
# (offset ~293.193.436 no binário v0.0.9) pra não casar outro `oq5`.
DUMP_SEQ_ORIGINAL = b"oq5=1e4"
DUMP_SEQ_PATCHED = b"oq5=6e5"
DUMP_ORIGINAL_TARGET = b'bp0="supermemory-pglite-v1",oq5=1e4;'
DUMP_PATCHED_TARGET = b'bp0="supermemory-pglite-v1",oq5=6e5;'

assert len(ORIGINAL_TARGET) == len(PATCHED_TARGET)
assert len(ORIGINAL_CALLER_TARGET) == len(PATCHED_CALLER_TARGET)
assert len(DUMP_SEQ_ORIGINAL) == len(DUMP_SEQ_PATCHED)
assert len(DUMP_ORIGINAL_TARGET) == len(DUMP_PATCHED_TARGET)


class DumpPatchError(RuntimeError):
    """O patch do intervalo de despejo não pode ser aplicado com segurança."""


def dump_patch_state(content: bytes) -> str:
    """
    Diz em que estado está o patch do despejo:
    - "original": sequência original exatamente 1 vez (e nenhuma patchada);
    - "patched": sequência patchada exatamente 1 vez (e nenhuma original).
    Qualquer outra contagem levanta DumpPatchError (abortar).
    """
    n_seq_orig = content.count(DUMP_SEQ_ORIGINAL)
    n_seq_pat = content.count(DUMP_SEQ_PATCHED)
    n_orig = content.count(DUMP_ORIGINAL_TARGET)
    n_pat = content.count(DUMP_PATCHED_TARGET)
    if n_seq_orig == 1 and n_orig == 1 and n_seq_pat == 0 and n_pat == 0:
        return "original"
    if n_seq_pat == 1 and n_pat == 1 and n_seq_orig == 0 and n_orig == 0:
        return "patched"
    raise DumpPatchError(
        "patch do despejo: contagem inesperada "
        f"({DUMP_SEQ_ORIGINAL.decode()} x{n_seq_orig}, {DUMP_SEQ_PATCHED.decode()} x{n_seq_pat}, "
        f"contexto original x{n_orig}, contexto patchado x{n_pat}); "
        "esperado exatamente 1 ocorrência. Abortando para não subir o servidor com o intervalo de 10 s."
    )


def apply_dump_patch(content: bytes) -> tuple[bytes, bool]:
    """Troca oq5=1e4 por oq5=6e5 (1 vez). Retorna (conteúdo, mudou). Levanta DumpPatchError."""
    state = dump_patch_state(content)
    if state == "patched":
        return content, False
    new = content.replace(DUMP_ORIGINAL_TARGET, DUMP_PATCHED_TARGET, 1)
    if len(new) != len(content) or dump_patch_state(new) != "patched":
        raise DumpPatchError("patch do despejo: verificação depois da troca falhou. Abortando.")
    return new, True


def patch_binary(bin_path: str, expected_sha256: str | None = None) -> bool:
    """
    Aplica os patches de mesmo tamanho no binário (cada alvo uma vez).
    Idempotente se o binário já estiver patchado.
    Escreve via arquivo temporário + os.replace e mantém chmod 755.
    noSleep ausente: aviso alto e retorna False.
    Despejo fora do esperado (0 ou 2+ ocorrências): levanta DumpPatchError sem tocar no arquivo.
    Com expected_sha256: o resultado só é gravado se tiver esse sha256; senão retorna False sem escrever.
    """
    if not os.path.exists(bin_path):
        print(f"[download_supermemory] AVISO: Arquivo {bin_path} não encontrado para aplicação de patch.", file=sys.stderr, flush=True)
        return False

    with open(bin_path, "rb") as f:
        content = f.read()

    # Obrigatório: confere o despejo antes de qualquer escrita.
    content, dump_changed = apply_dump_patch(content)

    modified = dump_changed
    if dump_changed:
        print(
            f"[download_supermemory] Patch do despejo aplicado em {bin_path}: "
            f"'{DUMP_SEQ_ORIGINAL.decode()}' (10 s) -> '{DUMP_SEQ_PATCHED.decode()}' (10 min).",
            flush=True,
        )

    if ORIGINAL_TARGET in content:
        content = content.replace(ORIGINAL_TARGET, PATCHED_TARGET, 1)
        modified = True
        print(
            f"[download_supermemory] Patch schema aplicado com sucesso em {bin_path}: "
            f"trocado '{ORIGINAL_TARGET.decode('latin1', errors='replace')}' por '{PATCHED_TARGET.decode('latin1', errors='replace')}'.",
            flush=True,
        )

    if ORIGINAL_CALLER_TARGET in content:
        content = content.replace(ORIGINAL_CALLER_TARGET, PATCHED_CALLER_TARGET, 1)
        modified = True
        print(
            f"[download_supermemory] Patch fábrica de atores aplicado com sucesso em {bin_path}: "
            f"trocado '{ORIGINAL_CALLER_TARGET.decode('latin1', errors='replace')}' por '{PATCHED_CALLER_TARGET.decode('latin1', errors='replace')}'.",
            flush=True,
        )

    nosleep_ok = (PATCHED_TARGET in content or ORIGINAL_TARGET not in content) and PATCHED_CALLER_TARGET in content

    if expected_sha256 is not None:
        got = hashlib.sha256(content).hexdigest()
        if got != expected_sha256:
            print(
                f"[download_supermemory] AVISO: resultado do patch em {bin_path} com sha256 {got[:16]}..., "
                f"esperado {expected_sha256[:16]}...; nada gravado.",
                file=sys.stderr,
                flush=True,
            )
            return False

    if modified:
        tmp_path = bin_path + ".patch.tmp"
        with open(tmp_path, "wb") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, bin_path)
        os.chmod(bin_path, 0o755)
    else:
        os.chmod(bin_path, 0o755)

    if nosleep_ok:
        if not modified:
            print(
                f"[download_supermemory] Binário em {bin_path} já está com os patches aplicados.",
                flush=True,
            )
        return True

    print(
        f"[download_supermemory] AVISO: Alvos de patch noSleep não encontrados em {bin_path}!",
        file=sys.stderr,
        flush=True,
    )
    return False


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def check_cache_and_patch(bin_path: str) -> bool:
    """
    Verifica se o binário já existe em cache e é válido.
    Só aceita sha256 conhecidos: final (pronto), oficial ou 1.0.12 (recebem os patches que faltam,
    conferidos contra PATCHED_SHA256 antes de gravar). Qualquer outro = False (o main baixa de novo),
    sem reescrever o arquivo.
    Retorna True só se o binário em cache terminar com o sha256 final.
    Pode levantar DumpPatchError.
    """
    if not os.path.exists(bin_path) or os.path.getsize(bin_path) == 0:
        return False

    digest = _sha256_file(bin_path)

    if digest == PATCHED_SHA256:
        os.chmod(bin_path, 0o755)
        print(f"[download_supermemory] Binário supermemory-server patchado (despejo a cada 10 min) já presente e verificado em {bin_path}.", flush=True)
        return True

    if digest == EXPECTED_SHA256:
        print(f"[download_supermemory] Binário oficial supermemory-server já presente em cache em {bin_path}.", flush=True)
        return patch_binary(bin_path, PATCHED_SHA256)

    if digest == LEGACY_PATCHED_SHA256:
        print(f"[download_supermemory] Binário com patches antigos (sem o do despejo) em {bin_path}. Aplicando o patch do despejo...", flush=True)
        return patch_binary(bin_path, PATCHED_SHA256)

    print(f"[download_supermemory] AVISO: binário em cache em {bin_path} com sha256 desconhecido ({digest[:16]}...); será baixado de novo.", file=sys.stderr, flush=True)
    return False


def check_sha256(path: str) -> bool:
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        return False
    return _sha256_file(path) == EXPECTED_SHA256


def verify_final(bin_path: str) -> None:
    """Confere o binário final: sha256 dos 3 patches. Diferente = aborta."""
    digest = _sha256_file(bin_path)
    if digest != PATCHED_SHA256:
        raise DumpPatchError(
            f"binário final em {bin_path} com sha256 {digest}, esperado {PATCHED_SHA256} "
            "(oficial v0.0.9 + noSleep + despejo a cada 10 min). Abortando."
        )
    print(f"[download_supermemory] Binário final verificado (sha256 {digest[:16]}..., despejo a cada 10 min).", flush=True)


def main():
    bin_path = os.environ.get("SUPERMEMORY_BIN_PATH", DEFAULT_BIN_PATH)
    bin_dir = os.path.dirname(bin_path)
    os.makedirs(bin_dir, exist_ok=True)

    try:
        # True só com o sha256 final já conferido (sem reler o arquivo depois).
        ready = check_cache_and_patch(bin_path)
    except DumpPatchError as e:
        # Cache estranho: descarta e baixa o oficial. Só aborta se o oficial também falhar.
        print(f"[download_supermemory] AVISO: cache descartado ({e}).", file=sys.stderr, flush=True)
        ready = False
    if not ready:
        if os.path.exists(bin_path):
            os.remove(bin_path)
        print(f"[download_supermemory] Baixando binário oficial Linux x64 de {DOWNLOAD_URL}...", flush=True)
        tmp_path = bin_path + ".tmp"
        h = hashlib.sha256()
        total_bytes = 0

        req = urllib.request.Request(DOWNLOAD_URL, headers={"User-Agent": "umbrel-thainan-supermemory/1.0.13"})
        with urllib.request.urlopen(req, timeout=300) as resp, open(tmp_path, "wb") as f:
            while chunk := resp.read(65536):
                h.update(chunk)
                f.write(chunk)
                total_bytes += len(chunk)

        digest = h.hexdigest()
        if digest != EXPECTED_SHA256:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
            raise RuntimeError(f"Checksum mismatch! Esperado {EXPECTED_SHA256}, obtido {digest}")

        os.replace(tmp_path, bin_path)
        os.chmod(bin_path, 0o755)
        print(f"[download_supermemory] Download concluído com sucesso ({total_bytes} bytes). SHA256 verificado: {digest}", flush=True)

        patch_binary(bin_path, PATCHED_SHA256)
        verify_final(bin_path)


def cli() -> int:
    """Ponto de entrada: 0 pronto; 3 se o patch do despejo não puder ser aplicado (o servidor não sobe)."""
    try:
        main()
    except DumpPatchError as e:
        print(f"[download_supermemory] ERRO: {e}", file=sys.stderr, flush=True)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(cli())
