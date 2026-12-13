#!/usr/bin/env python3
"""Copy the Kokoro-82M model (ONNX) and every voice into a folder, for bundling.

  python packaging/fetch_model.py dist/deck-narrator/model

narrate.py uses a model/ folder next to the program instead of downloading (see
local_model_dir), so an install that ships one works offline from the first run.
The Windows installer (MSI) and the Mac app are built this way.
"""
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import narrate  # noqa: E402
from huggingface_hub import snapshot_download  # noqa: E402

dest = Path(sys.argv[1])
snapshot_download(narrate.REPO_ID, local_dir=dest, allow_patterns=["config.json", "voices/*.pt"])
shutil.rmtree(dest / ".cache", ignore_errors=True)     # huggingface_hub's download bookkeeping
narrate.fetch_onnx(dest)
(dest / (narrate.ONNX_MODEL + ".sha256")).unlink(missing_ok=True)
voices = sorted((dest / "voices").glob("*.pt"))
for v in voices:                                       # each must load without PyTorch
    narrate.read_voice(v)
size = sum(p.stat().st_size for p in dest.rglob("*") if p.is_file()) / 2**20
print(f"{dest}: model + {len(voices)} voices, {size:.0f} MB")
if not voices or not (dest / narrate.ONNX_MODEL).is_file():
    sys.exit("fetch_model: incomplete download")
