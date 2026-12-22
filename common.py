"""Small helpers shared by the LLM client and the tools."""
import http.client
import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo


@dataclass
class Result:
    """What every tool and LLM call returns. Failures are data, not exceptions."""
    ok: bool
    output: Any = None
    error_type: str | None = None


def fail(error_type, message):
    return Result(False, message, error_type)


def load_env(path=Path(__file__).with_name(".env")):
    """Read KEY=value lines into os.environ. Real environment variables win."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def missing_settings():
    return [key for key in ("DATABASE_URL", "OPENROUTER_API_KEY") if not os.environ.get(key)]


def today():
    """Today's date in TIMEZONE, or in the computer's own timezone if that is empty."""
    zone = os.environ.get("TIMEZONE")
    return datetime.now(ZoneInfo(zone) if zone else None).date()


def fetch_json(url, payload=None, headers=None, timeout=60):
    """GET, or POST when there is a payload. Returns a Result holding parsed JSON."""
    data = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(
        url, data, {"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read()
        return Result(True, json.loads(body)) if body else fail("failed", "The API returned no data")
    except urllib.error.HTTPError as error:
        detail = f"HTTP {error.code}: {error.read().decode(errors='replace')[:500]}"
        if error.code == 429:
            return fail("rate_limit", detail)
        return fail("temporary" if error.code == 408 or error.code >= 500 else "failed", detail)
    except (OSError, http.client.HTTPException, ValueError) as error:
        # No connection, a timeout, or a garbled reply.
        return fail("temporary", f"{type(error).__name__}: {error}")
