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
        os.environ.get("TACOS_VISION_MODEL") or "nvidia/nemotron-3.5-super-vl:free", "-timeout", "15s",
    ]
    if sys.argv[1:] != expected_args or "OPENROUTER_API_KEY" in os.environ:
        sys.exit(2)

    mode = os.environ["TACOS_TEST_VISION_MODE"]
    if mode in {"present", "absent", "uncertain"}:
        box = {"x": 0.1, "y": 0.2, "w": 0.3, "h": 0.4} if mode == "present" else None
        # A bracelet color is reported only for a confirmed person (FR-6).
        color = (os.environ.get("TACOS_TEST_VISION_COLOR") or None) if mode == "present" else None
        print(json.dumps({"status": mode, "bbox": box, "teamColor": color}))
    elif mode == "present-no-box":
        print('{"status":"present","bbox":null,"teamColor":"red"}')
    elif mode == "present-far":
        # A box this low puts the person beyond the 100 m range of the Analyzer.
        print('{"status":"present","bbox":{"x":0.45,"y":0.5,"w":0.1,"h":0.01},"teamColor":"red"}')
    elif mode == "invalid":
        print("private-provider-output")
    elif mode == "invalid-schema":
        print('{"status":"present","bbox":null,"teamColor":null,"id":17}')
    elif mode == "legacy-schema":
        print('{"status":"present","bbox":null}')
    elif mode == "invalid-color":
        print('{"status":"present","bbox":null,"teamColor":"green"}')
    elif mode == "color-without-player":
        print('{"status":"absent","bbox":null,"teamColor":"red"}')
    elif mode == "oversize":
        print("x" * 4096)
    elif mode == "api-error":
        print("private-provider-error", file=sys.stderr)
        print('{"status":"absent","bbox":null,"teamColor":null}')
        sys.exit(1)
    elif mode in ("http-429", "timeout", "empty-content"):
        # The real helper's diagnostics; Runtime reduces them to fixed codes (#193).
        message = {"http-429": "vision API returned HTTP 429",
                   "timeout": "vision API unavailable or timed out",
                   "empty-content": "vision model returned empty content (check reasoning and token limit)"}
        print("openrouter-vision:", message[mode], file=sys.stderr)
        sys.exit(1)
    elif mode == "stall-after-output":
        print('{"status":"present","bbox":null,"teamColor":"red"}', flush=True)
        # Also exercise a stalled helper after EOF, before successful process exit.
        os.close(sys.stdout.fileno())
        time.sleep(60)
    elif mode != "empty":
        sys.exit(2)


if __name__ == "__main__":
    main()
