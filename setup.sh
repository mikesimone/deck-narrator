#!/usr/bin/env bash
# One-time, re-runnable setup for deck-narrator on Debian/Ubuntu or macOS (with Homebrew).
#   ./setup.sh             system packages (apt, or brew on a Mac), Python deps in ./.venv (uv), wrapper on PATH
#   ./setup.sh --ms-fonts  also install Microsoft's core fonts (Georgia, Arial, Times, Verdana),
#                          accepting their EULA, so decks made on Windows render in their own fonts
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [[ "$(uname)" == "Darwin" ]]; then
    # macOS: Homebrew for ffmpeg and LibreOffice (uv's Python already includes Tk).
    if ! command -v brew >/dev/null; then
        echo "Homebrew is needed: see https://brew.sh, then run this again." >&2
        exit 1
    fi
    command -v ffmpeg >/dev/null || brew install ffmpeg
    if [[ ! -d /Applications/LibreOffice.app && ! -d "$HOME/Applications/LibreOffice.app" ]] \
            && ! brew install --cask libreoffice; then
        # Homebrew's cask can point at a release the download site doesn't have yet (a 404):
        # take the newest stable LibreOffice that is there, straight from documentfoundation.org.
        echo "Homebrew couldn't download LibreOffice; getting it from documentfoundation.org instead." >&2
        lo_base=https://download.documentfoundation.org/libreoffice/stable
        if [[ "$(uname -m)" == arm64 ]]; then lo_dir=aarch64 lo_arch=aarch64; else lo_dir=x86_64 lo_arch=x86-64; fi
        lo_tmp="$(mktemp -d)"
        lo_done=
        for v in $(curl -fsSL "$lo_base/" | grep -oE 'href="[0-9]+(\.[0-9]+)+/"' | grep -oE '[0-9]+(\.[0-9]+)+' \
                   | sort -u -t. -k1,1nr -k2,2nr -k3,3nr); do
            curl -fL --retry 2 -o "$lo_tmp/lo.dmg" "$lo_base/$v/mac/$lo_dir/LibreOffice_${v}_MacOS_${lo_arch}.dmg" || continue
            hdiutil attach -nobrowse -quiet -mountpoint "$lo_tmp/mnt" "$lo_tmp/lo.dmg"
            cp -R "$lo_tmp/mnt/LibreOffice.app" /Applications/ 2>/dev/null \
                || { mkdir -p "$HOME/Applications" && cp -R "$lo_tmp/mnt/LibreOffice.app" "$HOME/Applications/"; }
            hdiutil detach -quiet "$lo_tmp/mnt"
            echo "LibreOffice $v installed." >&2
            lo_done=1
            break
        done
        rm -rf "$lo_tmp"
        [[ -n "$lo_done" ]] || { echo "Couldn't download LibreOffice. Install it from libreoffice.org, then run this again." >&2; exit 1; }
    fi
else
    # Refresh the package lists first: a stale list asks mirrors for package versions they no longer have.
    sudo apt-get update -q
    sudo DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        libreoffice-impress libreoffice-core ffmpeg \
        fonts-dejavu fonts-liberation fonts-crosextra-carlito fonts-crosextra-caladea \
        python3-tk
    if [[ "${1:-}" == "--ms-fonts" ]]; then
        echo ttf-mscorefonts-installer msttcorefonts/accepted-mscorefonts-eula select true | sudo debconf-set-selections
        sudo DEBIAN_FRONTEND=noninteractive apt-get install -y ttf-mscorefonts-installer
    fi
fi

if ! command -v uv >/dev/null; then
    curl -LsSf https://astral.sh/uv/install.sh | sh
    export PATH="$HOME/.local/bin:$PATH"
fi
[[ -x "$here/.venv/bin/python" ]] || uv venv --python 3.12 "$here/.venv"
# The built-in voices run on ONNX Runtime, so no PyTorch here (your own voice gets its own,
# in a separate Python, when you set it up).
uv pip install --python "$here/.venv/bin/python" -r "$here/requirements.txt"

mkdir -p "$HOME/.local/bin"
ln -sf "$here/deck-narrator" "$HOME/.local/bin/deck-narrator"
ln -sf "$here/deck-narrator-gui" "$HOME/.local/bin/deck-narrator-gui"

# Pre-fetch the model + default voice so the first real run doesn't stall on a download.
(cd "$here" && .venv/bin/python - <<'PY'
from huggingface_hub import hf_hub_download
import narrate
for f in ("config.json", "voices/af_heart.pt"):
    hf_hub_download(narrate.REPO_ID, f)
narrate.fetch_onnx(narrate.model_cache_dir())
print("Kokoro-82M cached.")
PY
)
echo "OK: run  deck-narrator path/to/deck.pptx   (~/.local/bin must be on PATH)"
