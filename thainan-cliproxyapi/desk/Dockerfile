# Serviço "desk" do thainan-cliproxyapi: tela virtual (Xvfb :99 por socket Unix, sem TCP) + noVNC
# e o runtime do Camoufox que o CPA (imagem oficial, sem mudanças) usa para o login isolado do
# plugin Gemini-Web2API Plus. O runtime é exportado no start para ${APP_DATA_DIR}/desk/rt (/opt/rt).
# Base igual à do CPA oficial (Debian bookworm), então a glibc do CPA serve para as libs exportadas.

ARG DEBIAN_REF=debian:bookworm-slim@sha256:8fc23199a66929a35c183c2592c022cd5a99f07fd512fc0e1b9cee4b7329fe2c

FROM ${DEBIAN_REF} AS fetch
ARG CAMOUFOX_VERSION=158.0.1-beta.41
# sha256 do asset oficial (digest publicado pelo GitHub na release v158.0.1-beta.41 de daijro/camoucat)
ARG CAMOUFOX_SHA256=3f2eb1d0451fa58e45e43e55f5e6181565069791ae60c0574f0ceb1f01341c33
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl unzip \
 && rm -rf /var/lib/apt/lists/*
RUN set -eux; \
    url="https://github.com/daijro/camoucat/releases/download/v${CAMOUFOX_VERSION}/camoufox-${CAMOUFOX_VERSION}-lin.x86_64.zip"; \
    curl -fsSL --retry 5 --retry-delay 5 -o /tmp/cf.zip "$url"; \
    echo "${CAMOUFOX_SHA256}  /tmp/cf.zip" | sha256sum -c -; \
    mkdir -p /cf; unzip -q /tmp/cf.zip -d /cf; rm -f /tmp/cf.zip; \
    test -x /cf/camoufox-bin; grep -q '^Vendor=Camoufox' /cf/application.ini; \
    grep -q "^Version=${CAMOUFOX_VERSION}$" /cf/application.ini

FROM ${DEBIAN_REF}
ARG CAMOUFOX_VERSION=158.0.1-beta.41
ENV DEBIAN_FRONTEND=noninteractive
# Desk: Xvfb, openbox, x11vnc, noVNC/websockify, fontconfig (fc-cache).
# Navegador (exportado para o CPA): GTK3, X11, Mesa (WebGL por software), ALSA, PCI, fontes básicas.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      xvfb openbox x11vnc novnc python3-websockify fontconfig fonts-dejavu-core fonts-liberation2 \
      libgtk-3-0 libdbus-glib-1-2 libasound2 libx11-xcb1 libxt6 libxtst6 libpci3 libxss1 \
      libegl1 libgl1 libglx-mesa0 libegl-mesa0 libgl1-mesa-dri libgbm1 \
      librsvg2-common shared-mime-info adwaita-icon-theme \
 && rm -rf /var/lib/apt/lists/*

COPY --from=fetch /cf /rt-src/camoufox
COPY camoufox-hark /rt-src/camoufox/camoufox-hark
COPY montar-rt.sh iniciar.sh /usr/local/bin/
RUN chmod 0755 /rt-src/camoufox/camoufox-hark /usr/local/bin/montar-rt.sh /usr/local/bin/iniciar.sh \
 && /usr/local/bin/montar-rt.sh "${CAMOUFOX_VERSION}" \
 && printf '<!doctype html><meta http-equiv="refresh" content="0; url=vnc.html?autoconnect=1&amp;resize=scale&amp;path=websockify">\n' > /usr/share/novnc/index.html

LABEL org.opencontainers.image.source="https://github.com/nancmd77/thainan-umbrel-apps" \
      org.opencontainers.image.description="Tela virtual + noVNC + runtime do Camoufox para o thainan-cliproxyapi" \
      org.opencontainers.image.licenses="MPL-2.0"

EXPOSE 6080
HEALTHCHECK --interval=30s --timeout=5s --start-period=180s --retries=3 \
  CMD [ -S /tmp/.X11-unix/X99 ] && [ -f /opt/rt/atual/.completo ] || exit 1
ENTRYPOINT ["/usr/local/bin/iniciar.sh"]
