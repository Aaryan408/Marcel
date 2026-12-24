"""LLM access: one shared limiter for all processes, model fallback, response cache for ingestion, and usage records."""
import base64
import hashlib
import json
import time
from datetime import datetime, timedelta
from typing import Iterator
from zoneinfo import ZoneInfo

import httpx

from . import db
from .config import settings
from .queue import RetryLater

PACIFIC = ZoneInfo("America/Los_Angeles")  # Gemini daily quotas reset at midnight Pacific


class ProviderError(Exception):
    def __init__(self, status: int, message: str, wait: float, daily: bool = False):
        super().__init__(f"{status}: {message[:300]}")
        self.status, self.wait, self.daily = status, wait, daily


class Interrupted(RetryLater):
    """The provider stopped in the middle of an answer. The model is marked as unavailable, so asking again uses another one."""


def next_reset() -> datetime:
    now = datetime.now(PACIFIC)
    return (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)


def day_start() -> datetime:
    return datetime.now(PACIFIC).replace(hour=0, minute=0, second=0, microsecond=0)


def _keys(provider: str) -> list[str]:
    raw = {"gemini": settings.gemini_api_key}.get(provider, "")
    return [k.strip() for k in raw.split(",") if k.strip()]


def models() -> list[str]:
    """Every model with every key, in the order they are tried. The second key of a provider is written "gemini@2:model"."""
    out = []
    for m in filter(None, (x.strip() for x in settings.llm_models.split(","))):
        provider, model = m.split(":", 1)
        out += [f"{provider}{f'@{i}' if i > 1 else ''}:{model}" for i in range(1, len(_keys(provider)) + 1)]
    return out


def _split(name: str) -> tuple[str, str, str]:
    """Provider, key and model of a name returned by models()."""
    source, model = name.split(":", 1)
    provider, _, n = source.partition("@")
    return provider, _keys(provider)[int(n or 1) - 1], model


def day_used(name: str, c=None) -> tuple[int, datetime]:
    """Requests used today and when capacity returns."""
    sql, args = "SELECT count(*) AS n FROM llm_reservations WHERE model = %s AND at >= %s", (name, day_start())
    return (c.execute(sql, args).fetchone() if c else db.row(sql, args))["n"], next_reset()


def reserve(model: str, tokens: int, interactive: bool) -> tuple[int | None, float, str]:
    """Book capacity before calling. Returns (reservation id, seconds to wait, reason)."""
    rpm, tpm, rpd = settings.llm_rpm, settings.llm_tpm, settings.llm_rpd
    with db.tx() as c:
        c.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (model,))
        b = c.execute("SELECT extract(epoch FROM until - now())::float AS s, reason FROM llm_blocks WHERE model = %s AND until > now()", (model,)).fetchone()
        if b:
            return None, b["s"] + 0.5, b["reason"]
        m = c.execute("""SELECT count(*) AS n, coalesce(sum(tokens), 0) AS t, extract(epoch FROM min(at) + interval '60 seconds' - now())::float AS s
                         FROM llm_reservations WHERE model = %s AND at > now() - interval '60 seconds'""", (model,)).fetchone()
        if m["n"] >= rpm or (m["n"] and m["t"] + tokens > tpm):
            return None, max(m["s"], 0.5), "per-minute limit"
        used, resets = day_used(model, c)
        if used >= (rpd if interactive else int(rpd * (1 - settings.query_reserve))):
            return None, max((resets - datetime.now(PACIFIC)).total_seconds(), 1), "daily limit"
        r = c.execute("INSERT INTO llm_reservations (model, tokens) VALUES (%s, %s) RETURNING id", (model, tokens)).fetchone()
        return r["id"], 0, ""


def _raise_for(r: httpx.Response) -> None:
    if r.status_code == 200:
        return
    r.read()
    wait, daily, msg = 30.0, False, r.text
    try:
        err = r.json()["error"]
        msg = err.get("message", msg)
        daily = "per day" in msg.lower()
        for d in err.get("details", []):
            if "retryDelay" in d:
                wait = float(d["retryDelay"].rstrip("s"))
            daily = daily or any("PerDay" in v.get("quotaId", "") for v in d.get("violations", []))
    except (ValueError, KeyError, TypeError, AttributeError):
        pass
    if r.headers.get("retry-after", "").replace(".", "").isdigit():
        wait = float(r.headers["retry-after"])
    raise ProviderError(r.status_code, msg, wait, daily)


def _gemini(http: httpx.Client, key: str, model: str, prompt: str, image: bytes | None, as_json: bool, usage: dict) -> Iterator[str]:
    parts: list[dict] = [{"text": prompt}]
    if image:
        parts.append({"inlineData": {"mimeType": "image/png", "data": base64.b64encode(image).decode()}})
    cfg: dict = {"temperature": 0, "maxOutputTokens": 8192}
    if as_json:
        cfg["responseMimeType"] = "application/json"
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:streamGenerateContent?alt=sse"
    with http.stream("POST", url, headers={"x-goog-api-key": key},
                     json={"contents": [{"role": "user", "parts": parts}], "generationConfig": cfg}) as r:
        _raise_for(r)
        for line in r.iter_lines():
            if not line.startswith("data:"):
                continue
            d = json.loads(line[5:])
            u = d.get("usageMetadata", {})
            usage["in"] = u.get("promptTokenCount", usage["in"])
            usage["out"] = u.get("candidatesTokenCount", 0) + u.get("thoughtsTokenCount", 0) or usage["out"]
            for cand in d.get("candidates", []):
                for p in cand.get("content", {}).get("parts", []):
                    if p.get("text") and not p.get("thought"):
                        yield p["text"]


PROVIDERS = {"gemini": _gemini}  # another provider needs one function with these arguments and its key in _keys()


def _record(model, purpose, usage, ms, outcome, error=None, document_id=None, query_id=None) -> None:
    db.run("""INSERT INTO llm_calls (document_id, query_id, model, purpose, tokens_in, tokens_out, ms, outcome, error)
              VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""", (document_id, query_id, model, purpose, usage["in"], usage["out"], ms, outcome, error))


def stream(purpose: str, prompt: str, *, image: bytes | None = None, as_json: bool = False, document_id=None, query_id=None, wait: float = 60) -> Iterator[str]:
    """Yield text. Questions wait up to "wait" seconds for capacity; ingestion raises RetryLater so its worker can do something else."""
    interactive = query_id is not None
    estimate = len(prompt) // 4 + (1100 if image else 0) + 800
    usable = models()
    if not usable:
        raise RetryLater(3600, "no AI key is configured")
    deadline = time.monotonic() + (wait if interactive else 0)
    while True:
        waits: list[tuple[float, str]] = []
        refused: Exception | None = None
        for name in usable:
            rid, free_in, why = reserve(name, estimate, interactive)
            if rid is None:
                waits.append((free_in, why))
                continue
            provider, api_key, model = _split(name)
            usage, t0, started = {"in": 0, "out": 0}, time.monotonic(), False
            ms = lambda: int((time.monotonic() - t0) * 1000)
            try:
                patience = 45 if not interactive else max(min(settings.first_reply_seconds, deadline - time.monotonic()), 3)
                with httpx.Client(timeout=httpx.Timeout(patience, connect=min(patience, 8))) as http:
                    for piece in PROVIDERS[provider](http, api_key, model, prompt, image, as_json, usage):
                        started = True
                        yield piece
                if not started:
                    raise ProviderError(502, "empty response", 5)
                db.run("UPDATE llm_reservations SET tokens = %s WHERE id = %s", (usage["in"] + usage["out"] or estimate, rid))
                _record(name, purpose, usage, ms(), "ok", None, document_id, query_id)
                return
            except (ProviderError, httpx.HTTPError) as e:
                status = getattr(e, "status", 0)
                _record(name, purpose, usage, ms(), "rate_limited" if status == 429 else "error", str(e)[:300], document_id, query_id)
                if status in (400, 413) and not started:  # this request is wrong for this model; another one may accept it
                    refused = e
                    continue
                pause = e.wait if status == 429 else 10
                if status != 429:  # an overloaded model is left alone for longer each time it fails in a row
                    n = db.row("""SELECT count(*) AS n FROM llm_calls WHERE model = %s AND outcome = 'error' AND at > now() - interval '10 minutes'
                                  AND at > coalesce((SELECT max(at) FROM llm_calls WHERE model = %s AND outcome = 'ok'), '-infinity')""", (name, name))["n"]
                    # A silent model costs the reader the whole wait each time, so it is left alone for longer than one that says it is busy.
                    pause = min(120, (5 if isinstance(e, httpx.TimeoutException) else 3) * 2 ** (n - 1))
                if getattr(e, "daily", False):
                    pause = (next_reset() - datetime.now(PACIFIC)).total_seconds()
                if status in (401, 403, 404):
                    pause = 600
                why = {429: "daily limit" if getattr(e, "daily", False) else "provider rate limit", 401: "key rejected", 403: "key rejected"}.get(status, "provider unavailable")
                # A limit or a rejection belongs to one key. An overloaded model is overloaded for every key, so the others are not tried either.
                for same in [name] if status in (401, 403, 429) else [m for m in usable if m.split(":", 1)[1] == model]:
                    db.run("""INSERT INTO llm_blocks VALUES (%s, now() + make_interval(secs => %s), %s)
                              ON CONFLICT (model) DO UPDATE SET until = excluded.until, reason = excluded.reason""", (same, pause, why))
                if started:
                    raise Interrupted(pause, why) from e  # part of the answer was already used; the caller decides what to do
                waits.append((pause, why))
        if not waits:
            raise refused
        pause, why = min(waits)
        if time.monotonic() + pause > deadline:
            raise RetryLater(pause, why)
        time.sleep(pause)


def _whole(purpose: str, prompt: str, **k) -> str:
    try:
        return "".join(stream(purpose, prompt, **k))
    except Interrupted:
        return "".join(stream(purpose, prompt, **k))


def complete(purpose: str, prompt: str, *, image: bytes | None = None, document_id=None, query_id=None, wait: float = 60) -> dict:
    """A JSON answer. Ingestion answers are cached so a crash after the reply does not spend quota twice."""
    key = hashlib.sha256(json.dumps([purpose, prompt, hashlib.sha256(image or b"").hexdigest()]).encode()).hexdigest()
    if document_id:
        hit = db.row("SELECT response FROM llm_cache WHERE key = %s", (key,))
        if hit:
            _record("cache", purpose, {"in": 0, "out": 0}, 0, "cache", None, document_id, query_id)
            return json.loads(hit["response"])
    text = _whole(purpose, prompt, image=image, as_json=True, document_id=document_id, query_id=query_id, wait=wait)
    try:
        data = json.loads(text)
    except ValueError:
        text = _whole(purpose, prompt + "\n\nYour last reply was not valid JSON. Reply with one valid JSON object only.",
                      image=image, as_json=True, document_id=document_id, query_id=query_id, wait=wait)
        try:
            data = json.loads(text)
        except ValueError:
            if document_id:
                raise  # counts as a failed attempt, so a page cannot be tried for ever
            raise RetryLater(5, "the AI reply could not be read")  # a question goes on without the AI
    if isinstance(data, list):
        data = data[0] if data and isinstance(data[0], dict) else {}
    if document_id:
        db.run("INSERT INTO llm_cache (key, response) VALUES (%s, %s) ON CONFLICT DO NOTHING", (key, json.dumps(data)))
    return data
