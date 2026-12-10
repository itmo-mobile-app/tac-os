"""Run the Map launcher with an optional IP response or phone position fixture."""

import io
import json
from pathlib import Path
import runpy
import sys
from unittest.mock import patch


def main():
    reply = sys.argv[1]
    sys.argv = sys.argv[2:]
    launcher = Path(sys.argv[0])
    sys.path.insert(0, str(launcher.parent))
    phone = "--phone-position" in sys.argv
    responses = [io.BytesIO(reply.encode())] if reply and not phone else []
    positions = [json.loads(reply)] if phone else []
    with patch("urllib.request.urlopen", side_effect=responses), \
         patch("phone_position.read_phone_position", side_effect=positions):
        runpy.run_path(str(launcher), run_name="__main__")


if __name__ == "__main__":
    main()
