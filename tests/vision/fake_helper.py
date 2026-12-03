#!/usr/bin/env python3
"""Deterministic local substitute for the OpenRouter CLI executable."""
import json
import os
from pathlib import Path
import sys
import time


def main():
    Path(os.environ["TACOS_TEST_VISION_STARTED"]).write_text(str(os.getpid()), encoding="ascii")
    expected_args = [
        "-image", os.environ["TACOS_VISION_IMAGE"], "-send-image", "-model",
        "nvidia/nemotron-3.5-super-vl:free", "-timeout", "15s",
    ]
    if sys.argv[1:] != expected_args or "OPENROUTER_API_KEY" in os.environ:
        sys.exit(2)

    mode = os.environ["TACOS_TEST_VISION_MODE"]
    if mode in {"present", "absent", "uncertain"}:
        box = {"x": 0.1, "y": 0.2, "w": 0.3, "h": 0.4} if mode == "present" else None
        print(json.dumps({"status": mode, "bbox": box}))
    elif mode == "invalid":
        print("private-provider-output")
    elif mode == "invalid-schema":
        print('{"status":"present","bbox":null,"id":17}')
    elif mode == "oversize":
        print("x" * 4096)
    elif mode == "api-error":
        print("private-provider-error", file=sys.stderr)
        print('{"status":"absent","bbox":null}')
        sys.exit(1)
    elif mode == "stall-after-output":
        print('{"status":"present","bbox":null}', flush=True)
        # Also exercise a stalled helper after EOF, before successful process exit.
        os.close(sys.stdout.fileno())
        time.sleep(60)
    elif mode != "empty":
        sys.exit(2)


if __name__ == "__main__":
    main()
