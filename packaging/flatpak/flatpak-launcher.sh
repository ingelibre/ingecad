#!/bin/sh
# IngeCAD's launcher inside the Flatpak sandbox.
#
# Qt is left to auto-detect the platform, and core.gl_fallback re-execs us
# under xcb if this driver's EGL cannot serve the canvas's context. That
# escape needs a DISPLAY to exist, which is why the manifest asks for
# --socket=x11 rather than --socket=fallback-x11: the "fallback" form hands
# over nothing while Wayland is up. Do NOT force xcb from here — native
# Wayland is the better session when it works, which is nearly always.
#
# pip installed the dependencies under /app's prefix; the runtime's python
# does not look there on its own, whatever its version happens to be.
PYVER=$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])')
export PYTHONPATH="/app/lib/python${PYVER}/site-packages:${PYTHONPATH}"
# The runtime's fontconfig turns subpixel smoothing off (10-sub-pixel-none)
# whatever the desktop is set to, and the text looks blurred on a monitor at
# 100 %, next to the same text on a scaled laptop screen. Ask the desktop,
# through the settings portal, and follow it; no answer leaves all as it was.
desktop_font_setting() {
  timeout 2 gdbus call --session --dest org.freedesktop.portal.Desktop \
    --object-path /org/freedesktop/portal/desktop \
    --method org.freedesktop.portal.Settings.Read \
    org.gnome.desktop.interface "$1" 2>/dev/null | sed -n "s/.*'\([a-z]*\)'.*/\1/p"
}
if [ -z "${FONTCONFIG_FILE:-}" ] \
    && [ "$(desktop_font_setting font-antialiasing)" = rgba ]; then
  ORDER=$(desktop_font_setting font-rgba-order)
  case "$ORDER" in
    rgb|bgr|vrgb|vbgr)
      FONTS="${XDG_CACHE_HOME:-$HOME/.cache}/ingecad-fonts.conf"
      if cat > "$FONTS" 2>/dev/null <<EOF
<?xml version="1.0"?>
<!DOCTYPE fontconfig SYSTEM "fonts.dtd">
<fontconfig>
  <include>/etc/fonts/fonts.conf</include>
  <match target="pattern"><edit name="rgba" mode="assign"><const>$ORDER</const></edit></match>
  <match target="font"><edit name="rgba" mode="assign"><const>$ORDER</const></edit></match>
</fontconfig>
EOF
      then export FONTCONFIG_FILE="$FONTS"; fi ;;
  esac
fi
# Work from the user's own directory, NOT from /app. Anything that resolves a
# relative path against the working directory — a file dialog above all — would
# otherwise hand the host a sandbox-only path: the portal draws the chooser
# outside the sandbox and answers "/app/ingecad not found". Python puts the
# script's own directory on sys.path, so the imports do not need the cd.
cd "${HOME:-/}" 2>/dev/null || cd /
exec python3 /app/ingecad/main.py "$@"
