"""One small door to the AI services. Every Module 1 AI call goes through ask_json().

- Models come from .env: GEMINI_MODEL (try 1) and GEMINI_BACKUP_MODEL (try 2, unless GROQ_API_KEY is set, then
  Groq is try 2). The defaults are below. Never more than two models.
- "Busy" (HTTP 503) only: wait 2 s and ask the same model once more before moving to the next one.
- Keys are read from .env and are never printed or logged.
- 6-second timeout per try, enforced here (Google refuses server deadlines under 10 s).
- "Limit reached" (HTTP 429) means: give up at once, no retry, caller uses its fallback.
- Saved answers: each good answer is kept in data/ai_cache.json, keyed by a hash of model + prompt + schema, and
  reused when exactly the same question comes again. Off unless AI_CACHE=on is set in .env.
  Errors are never saved. Pass --fresh to a script to ignore saved answers for that run.
- ask_json() never raises. It returns (answer or None, note). When answer is None the note starts with the
  reason: "no key", "limit", "too slow", "broken answer" or "failed".
"""
import hashlib
import json
import logging
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as Slow
from pathlib import Path

DEFAULT_MODEL = "gemini-3.5-flash-lite"
DEFAULT_BACKUP_MODEL = "gemini-3.1-flash-lite"
GROQ_MODEL = "openai/gpt-oss-20b"
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
KEY_NAME, GROQ_KEY_NAME = "GEMINI_API_KEY", "GROQ_API_KEY"
TIMEOUT_SECONDS = 6               # our limit, enforced here with a timer
SERVER_DEADLINE_SECONDS = 10      # Google refuses deadlines under 10 s, so the HTTP layer gets 10
TRIES = 2
LIMIT_PAUSE_SECONDS = 60          # after a 429, skip the AI for this long so parallel agents don't hammer it
BUSY_WAIT_SECONDS = 2             # after a 503, wait this long and ask the same model once more

HERE = Path(__file__).resolve().parent
_ENV = HERE.parent / ".env"
CACHE_PATH = HERE.parent / "data" / "ai_cache.json"
FRESH = "--fresh" in sys.argv

log = logging.getLogger("module1.ai")
_cache = None                     # the saved answers (key -> {"model", "answer"}), read from CACHE_PATH once
STATS = {"calls": 0, "errors": []}   # real model calls made, and what went wrong; see reset_stats()
_lock = threading.Lock()
_limit_until = 0.0                # every model is at its limit until then
_model_limited: dict = {}         # model -> time its own limit pause ends (each model has its own quota)
_client = None
_pool = ThreadPoolExecutor(max_workers=8)


def _env(name):
    if os.environ.get(name):
        return os.environ[name]
    if _ENV.exists():
        for line in _ENV.read_text(encoding="utf-8").splitlines():
            k, _, v = line.partition("=")
            if k.strip() == name and v.strip():
                return v.strip().strip('"').strip("'")
    return None


MODEL = _env("GEMINI_MODEL") or DEFAULT_MODEL
BACKUP_MODEL = _env("GEMINI_BACKUP_MODEL") or DEFAULT_BACKUP_MODEL


def cache_on() -> bool:
    """Saved answers are used only when turned on on purpose: AI_CACHE=on."""
    return (_env("AI_CACHE") or "off").strip().lower() in ("on", "1", "yes", "true")


def reset_stats():
    with _lock:
        STATS["calls"], STATS["errors"] = 0, []


def _key():
    return _env(KEY_NAME)


def _groq_key():
    return _env(GROQ_KEY_NAME)


def has_key() -> bool:
    return bool(_key() or _groq_key())


def _models():
    tries = [MODEL] if _key() else []
    if _groq_key():
        tries.append(GROQ_MODEL)
    elif _key():
        tries.append(BACKUP_MODEL)
    return tries[:TRIES]


def _get_client():
    global _client
    if _client is None:
        from google import genai
        from google.genai import types
        _client = genai.Client(api_key=_key(),
                               http_options=types.HttpOptions(timeout=SERVER_DEADLINE_SECONDS * 1000,
                                                              # no hidden SDK retries: our two tries are the only ones
                                                              retry_options=types.HttpRetryOptions(attempts=1)))
    return _client


class LimitReached(Exception):
    code = 429


def _is_limit(err) -> bool:
    return getattr(err, "code", None) == 429 or "RESOURCE_EXHAUSTED" in str(err)


def _is_busy(err) -> bool:
    """HTTP 503 only (the model is overloaded). 504 and others are not retried."""
    return getattr(err, "code", None) == 503 or "503 UNAVAILABLE" in str(err)


def _call_groq(system, user, schema):
    import httpx
    r = httpx.post(GROQ_URL, timeout=SERVER_DEADLINE_SECONDS,
                   headers={"Authorization": f"Bearer {_groq_key()}"},
                   json={"model": GROQ_MODEL, "temperature": 0,
                         "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                         "response_format": {"type": "json_schema", "json_schema": {
                             "name": "answer", "strict": True, "schema": schema}}})
    if r.status_code == 429:
        raise LimitReached("groq 429")
    if r.status_code >= 400:
        err = RuntimeError(f"groq HTTP {r.status_code}")
        err.code = r.status_code
        raise err
    return json.loads(r.json()["choices"][0]["message"]["content"])


def _call(model, system, user, schema):
    if model == GROQ_MODEL:
        return _call_groq(system, user, schema)
    from google.genai import types
    r = _get_client().models.generate_content(
        model=model, contents=user,
        config=types.GenerateContentConfig(system_instruction=system, temperature=0,
                                           response_mime_type="application/json",
                                           response_json_schema=schema))
    return json.loads(r.text)


# ---------- saved answers ----------
def _cache_key(model, system, user, schema):
    return hashlib.sha256(json.dumps([model, system, user, schema], sort_keys=True).encode()).hexdigest()


def _load_cache():
    global _cache
    if _cache is None:
        try:
            _cache = json.loads(CACHE_PATH.read_text(encoding="utf-8")) if CACHE_PATH and CACHE_PATH.exists() else {}
        except (OSError, ValueError):
            _cache = {}
    return _cache


def _save(key, answer, model):
    """Only good answers reach here: errors and broken answers are never saved."""
    with _lock:
        _load_cache()[key] = {"model": model, "answer": answer}
        if CACHE_PATH:
            CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
            tmp = CACHE_PATH.with_suffix(".tmp")
            tmp.write_text(json.dumps(_cache, indent=1, sort_keys=True), encoding="utf-8")
            tmp.replace(CACHE_PATH)


def _saved_answer(system, user, schema, check):
    """The saved answer for this question from the first model in today's order that has one, or None."""
    if FRESH or not cache_on():
        return None
    for model in _models() or [MODEL, BACKUP_MODEL]:
        with _lock:
            hit = _load_cache().get(_cache_key(model, system, user, schema))
        if hit is None:
            continue
        try:
            if check:
                check(hit["answer"])
            return hit
        except ValueError:
            continue                                     # a saved answer that no longer passes is not used
    return None


def _ask_once(model, system, user, schema):
    """One real call, timed by us. A 503 gets one more try on the same model after a short wait."""
    for attempt in (1, 2):
        with _lock:
            STATS["calls"] += 1
        try:
            return _pool.submit(_call, model, system, user, schema).result(timeout=TIMEOUT_SECONDS)
        except Exception as e:
            with _lock:
                STATS["errors"].append(f"{model}: {_kind(e)}")
            if attempt == 1 and _is_busy(e):
                log.info("%s busy (503); asking it once more in %s s", model, BUSY_WAIT_SECONDS)
                time.sleep(BUSY_WAIT_SECONDS)
                continue
            raise


def _kind(e):
    if _is_limit(e):
        return "429"
    if isinstance(e, Slow):
        return "too slow"
    code = getattr(e, "code", None)
    return str(code) if code else type(e).__name__


def _safe(text):
    for k in (_key(), _groq_key()):
        if k:
            text = text.replace(k, "***")
    return text


def ask_json(system: str, user: str, schema: dict, check=None):
    """Ask for JSON matching schema. check(answer) may raise ValueError to count the answer as broken.
    Returns (answer, note). answer is None when the caller must use its fallback.
    A note starting "saved answer" means no model was asked: the answer came from data/ai_cache.json."""
    global _limit_until
    hit = _saved_answer(system, user, schema, check)
    if hit is not None:
        return hit["answer"], f"saved answer from {hit['model']}"
    if not has_key():
        return None, f"no key: no {KEY_NAME} or {GROQ_KEY_NAME} in .env"
    if time.time() < _limit_until:
        return None, "limit: AI limit reached earlier; not asking again yet"
    problems, kinds = [], []
    for model in _models():
        if time.time() < _model_limited.get(model, 0):
            continue                                     # this model is resting; its backup has its own quota
        try:
            if model != GROQ_MODEL:
                _get_client()                            # set up outside the 6 s timer: start-up is not slowness
            answer = _ask_once(model, system, user, schema)
            if check:
                check(answer)
            if cache_on():
                _save(_cache_key(model, system, user, schema), answer, model)
            return answer, model
        except Exception as e:                           # never let the AI break the control room
            if _is_limit(e):
                _model_limited[model] = time.time() + LIMIT_PAUSE_SECONDS
                problems.append(f"{model}: at its limit")
                kinds.append("limit")
                continue
            if isinstance(e, Slow) or "timeout" in str(e).lower() or "Timeout" in type(e).__name__:
                kinds.append("too slow")
                problems.append(f"{model}: too slow (over {TIMEOUT_SECONDS} s)")
                continue
            kinds.append("broken answer" if isinstance(e, ValueError) else "failed")
            text = type(e).__name__ + (f" {e.code}" if hasattr(e, "code") else "")
            msg = str(getattr(e, "message", "") or (e if isinstance(e, ValueError) else ""))
            if msg:
                text += f": {msg[:120]}"
            problems.append(_safe(f"{model}: {text}"))
    if kinds and all(k == "limit" for k in kinds) or (not kinds and _models()):
        _limit_until = min(_model_limited.values(), default=time.time() + LIMIT_PAUSE_SECONDS)
        note = "limit: AI limit reached (" + ", ".join(_models()) + "); fallback used at once"
        log.warning(note)
        return None, note
    kind = kinds[-1] if kinds else "failed"
    note = f"{kind}: AI failed {len(problems)}x (" + "; ".join(problems) + ")"
    log.warning(note)
    return None, note
