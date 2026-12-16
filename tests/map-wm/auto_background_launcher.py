"""Run the real desktop launcher with synthetic phone/provider inputs only."""
from contextlib import contextmanager
import io
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root / "app/map"))
import auto_background


@contextmanager
def live_fix(update):
    update(dict(status="fix", latitude=60.02, longitude=30.32, accuracyM=5))
    yield SimpleNamespace(phone_host="127.0.0.1:0")


def static_image(plan):
    picture = Image.new("RGB", auto_background.SIZE, (80, 120, 200))
    picture.paste((12, 220, 34), (0, 420, 650, 450))
    output = io.BytesIO()
    picture.save(output, "PNG")
    return output.getvalue()


if __name__ == "__main__":
    profile, vm, bytecode, host = sys.argv[1:]
    launcher = root / "app/map/launch_session.py"
    sys.argv = [str(launcher), "--client-dir", profile, "--team-color", "red",
                "--live-phone-position", "--auto-background", "--", vm, bytecode, "--config", host]
    with patch("desktop_session.live_phone_positions", live_fix), \
            patch("auto_background.fetch_map", static_image), \
            patch("urllib.request.urlopen", side_effect=AssertionError("unexpected external network")):
        runpy.run_path(str(launcher), run_name="__main__")
