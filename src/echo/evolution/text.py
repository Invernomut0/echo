"""Reading what a model wrote."""

from __future__ import annotations

import json
import re
from typing import Any


def parse_json(reply: str) -> dict[str, Any]:
    """The JSON object in *reply*, {} if there is none that parses."""
    text = re.sub(r"<think>.*?</think>", "", reply, flags=re.DOTALL)
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        return {}
    try:
        data = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}
