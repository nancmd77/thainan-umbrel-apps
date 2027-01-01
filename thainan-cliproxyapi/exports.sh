# Umbrel carrega antes do compose up. Chave da API nasce do APP_SEED (única por máquina, nunca no repo).
export APP_THAINAN_CLIPROXYAPI_API_KEY="$(derive_entropy "env-thainan-cliproxyapi-api_key")"
# Senha do noVNC do serviço desk (porta 8318): 16 caracteres do APP_SEED. HTTP Basic usa os 16 (usuário nan);
# a senha VNC usa os 8 primeiros (limite do protocolo), então digitar os 16 nas duas telas funciona.
export APP_THAINAN_CLIPROXYAPI_NOVNC_PASSWORD="$(printf '%s' "$(derive_entropy "env-thainan-cliproxyapi-novnc_password")" | cut -c1-16)"
