#!/bin/sh
# Roda no build da imagem do desk. Monta /rt-src, o runtime que o iniciar.sh exporta para /opt/rt/<versão>:
#   camoufox/  Camoufox oficial + wrapper camoufox-hark (põe as libs abaixo só no ambiente do navegador)
#   sys/lib    libs do Debian bookworm deste desk, SEM a glibc (o CPA usa a própria glibc, também bookworm)
#   sys/share  fontes, schemas, ícones, mime, locale do X, vendors do EGL
#   sys/etc    fontconfig de reserva
# Arquivos com @RT@ são modelos: o iniciar.sh troca @RT@ pelo caminho real (/opt/rt/<versão>) ao exportar.
set -eu
CAMOUFOX_VERSION="$1"
ML=/usr/lib/x86_64-linux-gnu
R=/rt-src
S="$R/sys"
mkdir -p "$S/lib" "$S/share" "$S/etc"

# 1) libs: cópia de /usr/lib/x86_64-linux-gnu sem a glibc nem o que o navegador não usa
cp -a "$ML/." "$S/lib/"
cd "$S/lib"
rm -rf gconv audit perl perl-base perl5 girepository-1.0 security
for p in 'ld-linux-x86-64.so*' 'libc.so*' 'libc_malloc_debug.so*' 'libm.so*' 'libmvec.so*' 'libpthread.so*' \
         'libdl.so*' 'librt.so*' 'libresolv.so*' 'libutil.so*' 'libanl.so*' 'libBrokenLocale.so*' 'libnss_*' \
         'libthread_db.so*' 'libmemusage.so' 'libpcprofile.so' 'libnsl.so.1' 'libcrypt.so*' 'libgcc_s.so*' \
         'libstdc++.so*' 'libz.so*'; do
  # libcrypt/libgcc_s/libstdc++/libz também existem na imagem do CPA (pacotes essenciais do bookworm);
  # deixar a do sistema evita duas cópias da mesma lib no mesmo processo.
  rm -f $p
done
cd /

# 2) share
for d in fonts X11/locale glib-2.0/schemas icons/hicolor icons/Adwaita mime glvnd; do
  if [ -e "/usr/share/$d" ]; then mkdir -p "$S/share/$(dirname "$d")"; cp -a "/usr/share/$d" "$S/share/$d"; fi
done
# Adwaita tem cursores e ícones grandes que o navegador não precisa (o Camoufox desenha os próprios)
rm -rf "$S/share/icons/Adwaita/cursors" 2>/dev/null || true

# 3) modelos com caminho absoluto
cp -a /etc/fonts "$S/etc/fonts"
sed -i "s#/usr/share/fonts#@RT@/sys/share/fonts#g; s#/var/cache/fontconfig#@RT@/cache/fontconfig#g" "$S/etc/fonts/fonts.conf"
: > "$R/.modelos"
echo "sys/etc/fonts/fonts.conf" >> "$R/.modelos"
pix="$ML/gdk-pixbuf-2.0/2.10.0/loaders.cache"
if [ -f "$pix" ]; then
  sed "s#$ML#@RT@/sys/lib#g" "$pix" > "$S/loaders.cache"; echo "sys/loaders.cache" >> "$R/.modelos"
fi
imm="$ML/gtk-3.0/3.0.0/immodules.cache"
if [ -f "$imm" ]; then
  sed "s#$ML#@RT@/sys/lib#g; s#/usr/share/locale#@RT@/sys/share/locale#g" "$imm" > "$S/immodules.cache"; echo "sys/immodules.cache" >> "$R/.modelos"
fi
mkdir -p "$R/cache"

# 4) versão do runtime = versão do Camoufox + hash do conteúdo (muda se pacotes ou scripts mudarem)
h=$( { dpkg-query -W -f '${Package} ${Version}\n'; cat "$R/camoufox/camoufox-hark" /usr/local/bin/montar-rt.sh /usr/local/bin/iniciar.sh; } | sha256sum | cut -c1-12)
echo "${CAMOUFOX_VERSION}-${h}" > "$R/VERSAO"
du -sh "$R/camoufox" "$S" || true
