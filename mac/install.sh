#!/bin/bash
# Builds "Lecture Summariser.app" in /Applications from this folder and opens it.
# Run in Terminal:  bash mac/install.sh      (run it again to update; your lectures are kept)
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
APP="${LS_APP_PATH:-/Applications/Lecture Summariser.app}"
[ -w "$(dirname "$APP")" ] || APP="$HOME/Applications/Lecture Summariser.app"
[ "$(uname -m)" = arm64 ] || { echo "Lecture Summariser needs a Mac with Apple Silicon (M1 or later)."; exit 1; }
export PATH="$HOME/.local/bin:$PATH"

echo "==> Tools"
command -v uv >/dev/null || curl -LsSf https://astral.sh/uv/install.sh | sh
command -v claude >/dev/null || curl -fsSL https://claude.ai/install.sh | bash

echo "==> Building $APP"
pkill -f "$APP/Contents/MacOS/../Resources/app/server.py" 2>/dev/null || true  # unfinished jobs resume on next launch
R="$APP/Contents/Resources"
mkdir -p "$APP/Contents/MacOS" "$R/app"
cp "$HERE/mac/Info.plist" "$APP/Contents/"
cp "$HERE/mac/AppIcon.icns" "$R/"
cp "$HERE/app/server.py" "$HERE/app/index.html" "$R/app/"
uv venv -q --allow-existing --python 3.12 "$R/app/.venv"
uv pip install -q --python "$R/app/.venv/bin/python" -r "$HERE/app/requirements.txt"
# The launcher runs the venv's base Python from inside the bundle, so macOS shows the app's own name and icon.
ln -sf "$(realpath "$R/app/.venv/bin/python")" "$APP/Contents/MacOS/python"
ln -sf "$("$R/app/.venv/bin/python" -c 'import imageio_ffmpeg as f; print(f.get_ffmpeg_exe())')" "$APP/Contents/MacOS/ffmpeg"
cat > "$APP/Contents/MacOS/launcher" <<'SH'
#!/bin/sh
DIR="$(cd "$(dirname "$0")" && pwd)"
export PATH="$DIR:$HOME/.local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
exec "$DIR/python" "$DIR/../Resources/app/server.py" "$@"
SH
chmod +x "$APP/Contents/MacOS/launcher"
touch "$APP"  # refresh the Finder icon

echo "==> Downloading the Whisper model (about 1.6 GB, first time only)"
"$R/app/.venv/bin/python" -c 'from huggingface_hub import snapshot_download as d; d("mlx-community/whisper-large-v3-turbo")'

if [ -z "${LS_SKIP_LOGIN:-}" ] && ! claude auth status >/dev/null 2>&1; then
  echo "==> Sign in to Claude (your claude.ai account writes the notes)"
  claude auth login
fi
echo "==> Done. Opening Lecture Summariser."
[ -n "${LS_NO_OPEN:-}" ] || open "$APP"
