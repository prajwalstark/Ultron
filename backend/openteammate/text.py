"""Text from people, models, commands and other systems, made safe to store and to send on."""

from __future__ import annotations

import json
from typing import Any


def clean(text: str) -> str:
    """Replace what PostgreSQL cannot store (NUL) and what UTF-8 cannot encode (half an emoji).

    Two halves that a model server sent one after the other become one character again.
    """
    text = text.replace("\0", "\ufffd")
    try:
        text.encode()
    except UnicodeEncodeError:
        return text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
    return text


def clean_json(value: Any) -> Any:
    """The same for every text in decoded JSON, except that NUL stays: files may contain it."""
    return json.loads(clean(json.dumps(value, ensure_ascii=False)))
