#!/bin/sh
# Carregado com ponto; publica só o arquivo completo e verificado.
baixa() (
  url=$1 dest=$2 sha=$3 tamanho=${4-}
  tmp=$(mktemp "$dest.parcial.XXXXXX") || { echo 'baixa: não criou temporário' >&2; exit 1; }
  trap 'rm -f "$tmp"' EXIT
  trap 'exit 1' HUP INT TERM
  n=1
  while [ "$n" -le 3 ]; do
    if ! curl --fail -sSL --connect-timeout 15 --max-time 300 -o "$tmp" "$url"; then
      motivo='download falhou'
    elif [ -n "$tamanho" ] && [ "$(wc -c < "$tmp" | tr -d ' ')" != "$tamanho" ]; then
      motivo='tamanho não confere'
    elif ! printf '%s  %s\n' "$sha" "$tmp" | sha256sum -c --status; then
      motivo='sha256 não confere'
    elif mv -fT "$tmp" "$dest"; then
      exit 0
    else
      motivo='não moveu para o destino'
    fi
    printf 'baixa: %s (tentativa %s/3)\n' "$motivo" "$n" >&2
    [ "$n" -eq 3 ] || sleep "$n"
    n=$((n + 1))
  done
  exit 1
)
