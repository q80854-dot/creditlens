import json
import logging
from datetime import datetime, timezone

_CTRL = {i: f"\\u{i:04x}" for i in range(32)}


def safe_text(value) -> str:
    """Encode CR/LF and other control chars so log lines cannot be forged."""
    return str(value).translate(_CTRL).replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": safe_text(record.getMessage()),
        }
        rid = getattr(record, "request_id", None)
        if rid:
            payload["request_id"] = safe_text(rid)
        if record.exc_info:
            # exception type only; stack traces are not written to shared logs
            payload["exc_type"] = record.exc_info[0].__name__ if record.exc_info[0] else None
        return json.dumps(payload, ensure_ascii=True)
