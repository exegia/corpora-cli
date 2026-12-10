from __future__ import annotations

import json
from typing import Any

from .models import JobError

PROTOCOL = 1
MAX_FRAME_BYTES = 1024 * 1024


def _encode(message: dict[str, Any]) -> bytes:
    payload = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    frame = payload + b"\n"
    if len(frame) > MAX_FRAME_BYTES:
        raise JobError("diagnostic_too_large", "A protocol message exceeds the frame limit.")
    return frame
