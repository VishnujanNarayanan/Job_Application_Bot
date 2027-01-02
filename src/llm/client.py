"""LLM transport — one structured call, any OpenAI-compatible provider.

Every call returns a Pydantic model: Instructor enforces the schema at the API
boundary so we never hand-parse JSON out of a model string (CLAUDE.md
tech-stack rule). Only Call 1a (the JD parse) remains — Call 1b became
deterministic maths in ``src/builder/deterministic.py``.

**The provider is configuration, not code.** Two failures on 2026-08-08 forced
this: ``gemini-2.5-flash`` was retired mid-run (every call 404'd), and hours
later the project hit its monthly spend cap (every call 429'd). Both were
single-vendor outages for a task — extracting fields from a job ad — that any
competent instruct model handles. ``base_url`` + ``model`` + ``api_key_env`` in
config means switching provider, or escaping one, is an edit rather than a
rewrite.

Cost lesson from the same day: prefer a **non-thinking** model. Reasoning
tokens bill as output, and a reasoning model parsing 60 job ads cost roughly
20x what the token count suggested.

Providers are reached through their OpenAI-compatible endpoints (Groq,
Cerebras, OpenRouter natively; Gemini via
``/v1beta/openai/``), so one code path serves all of them. Heavy imports stay
inside ``get_client`` so importing this module is cheap and unit tests can
patch ``complete`` without a key or a network.
"""

from __future__ import annotations

import os
import re
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from typing import Callable, TypeVar

import structlog
from pydantic import BaseModel, ValidationError
from tenacity import Retrying, retry_if_exception_type, stop_after_attempt

from src.config import Section, settings

log = structlog.get_logger(__name__)

T = TypeVar("T", bound=BaseModel)


class LLMError(RuntimeError):
    """Raised when a call fails after exhausting retries."""


class LLMConfigError(LLMError):
    """A provider is misconfigured — it cannot serve ANY call this run.

    Separate from a failed call because it is a property of the process, not
    of the request: an unset ``${OLLAMA_BASE_URL}`` is exactly as broken on job
    25 as on job 1. The chain remembers it (see ``_DEAD_PROVIDERS``) and skips
    the provider for the rest of the run instead of rediscovering it per job —
    the 2026-08-09 Actions run logged the same traceback 25 times.
    """


class LLMDeadlineError(LLMError):
    """A call produced no reply within ``call_deadline_seconds``.

    ``request_timeout_seconds`` cannot catch this: it bounds the gap between
    bytes, not the whole request, and OpenRouter keeps a queued free-model
    request alive by sending blank padding. On 2026-10-06/07 that held single
    calls for 5-10 minutes before they ended in an empty body. A deadline is
    per call and per job, not proof the provider is broken, so the chain moves
    on without retrying and the provider stays usable for the next job.
    """


class LLMBudgetError(LLMError):
    """The account cannot serve any more calls — stop the run.

    Distinct from ``LLMError`` because it is not a per-job problem: a spend cap
    or exhausted daily quota fails every remaining job in the run identically,
    so the orchestrator should abandon the run rather than march through the
    rest of the batch collecting PARSE_FAILUREs.
    """


# Substrings identifying failures that will NEVER succeed on retry: a retired
# or misspelled model, a malformed request, a bad or unauthorised key. Retrying
# these burns the whole backoff budget (minutes per job, every job) on an
# outcome that cannot change — exactly what a retired model did before this
# guard existed.
_PERMANENT_ERROR_MARKERS = (
    "is no longer available",
    "not found for api version",
    "is not found",
    "does not exist",
    "model_not_found",
    "404",
    "api key not valid",
    "api_key_invalid",
    "invalid_api_key",
    "incorrect api key",
    "permission denied",
    "permission_denied",
    "403",
    "401",
    "invalid argument",
    "invalid_argument",
    # The provider validated the model's tool call against the schema and threw
    # it away (Groq: 400 tool_use_failed, "did not match schema"). This is an
    # API error, not a ValidationError, so Instructor's reask never sees it,
    # and re-sending the identical prompt reproduces it: 2026-10-07 spent 5
    # attempts on one job, then handed it to the slowest provider. Permanent
    # for THIS job only -- the chain moves on, the provider stays in play.
    "tool_use_failed",
    "tool call validation failed",
    "did not match schema",
)

# Account-level exhaustion. These arrive as 429/RESOURCE_EXHAUSTED, the same
# status as ordinary rate limiting, but they do NOT clear on their own within a
# run: a spend cap holds until the operator raises it or the month rolls over,
# and a daily quota until the quota window resets. Treating them as transient
# cost a full 5-attempt backoff on every job of a 25-job run.
_BUDGET_ERROR_MARKERS = (
    "spending cap",
    "spend cap",
    "exceeded your current quota",
    "insufficient_quota",
    "free_tier_requests",
    # A hard paywall: the account cannot serve at all until someone pays.
    # Cerebras returns this for a key that authenticates and lists models
    # perfectly happily (verified 2026-08-08).
    "payment_required",
    "payment required",
)

# A quota measured PER DAY does not clear inside a run, so it counts as
# exhaustion even though it arrives worded as a rate limit.
_DAILY_QUOTA_MARKERS = (
    "requests per day",
    "tokens per day",
    "per_day",
    # OpenRouter's free-model allowance: "Rate limit exceeded:
    # free-models-per-day" (50/day, or 1,000 once $10 of credit is bought).
    "per-day",
)

# A quota measured PER MINUTE clears in seconds — the backoff exists for
# exactly this. These must never be mistaken for exhaustion.
#
# Groq appends "Upgrade to Dev Tier today at .../settings/billing" to EVERY
# per-minute rate-limit message. A bare "billing" marker therefore matched
# routine throttling and abandoned a live run after 5 of 21 jobs on
# 2026-08-08, sending it to a capped fallback for a limit that would have
# cleared in 3 seconds. That marker is gone; these take precedence instead.
_TRANSIENT_RATE_MARKERS = (
    "tokens per minute",
    "requests per minute",
    "rate limit reached",
    "rate_limit_exceeded",
    "please try again in",
)


# Providers that throttle usually say exactly how long to wait. Groq returns
# "Please try again in 11.344999999s"; others phrase it "retry after 5
# seconds". Guessing instead — 2s, 4s, 8s — retries before the window has
# reopened, so every guess is refused and the attempt budget is spent on
# nothing. That is what exhausted 5 attempts and ended a run on 2026-08-08.
_RETRY_AFTER = re.compile(
    r"(?:try again in|retry after|retry in)\s+([0-9]+(?:\.[0-9]+)?)\s*(m?s|seconds?|secs?)?",
    re.IGNORECASE,
)

# Never sleep longer than this on a provider's say-so. A limit measured in
# hours is a daily quota, which is classified as exhaustion and moves the
# chain on rather than blocking a run.
_MAX_HINTED_WAIT_SECONDS = 60.0


def retry_after_seconds(exc: Exception) -> float | None:
    """How long the provider asked us to wait, if it said.

    Returns None when there is no usable hint, leaving exponential backoff to
    decide.
    """
    match = _RETRY_AFTER.search(str(exc))
    if not match:
        return None

    value = float(match.group(1))
    if (match.group(2) or "").lower() == "ms":
        value /= 1000.0
    if value <= 0 or value > _MAX_HINTED_WAIT_SECONDS:
        return None
    # A shade past the stated window: retrying on the exact boundary is
    # routinely a hair too early.
    return value + 0.5


def _is_budget_exhausted(exc: Exception) -> bool:
    """True when the account itself is out of budget or daily quota.

    Order matters: a daily quota outranks the rate-limit wording it shares,
    and per-minute throttling outranks any billing chatter in the message.
    """
    message = str(exc).casefold()
    if any(marker in message for marker in _DAILY_QUOTA_MARKERS):
        return True
    if any(marker in message for marker in _TRANSIENT_RATE_MARKERS):
        return False
    return any(marker in message for marker in _BUDGET_ERROR_MARKERS)


def _is_permanent(exc: Exception) -> bool:
    """True when retrying ``exc`` cannot possibly help.

    Matched on message text rather than exception type because the SDK,
    Instructor and the transport each raise their own classes and wrap one
    another; the status text is the one thing that survives the layers.
    """
    message = str(exc).casefold()
    if _is_budget_exhausted(exc):
        return True    # a 429, but nothing about it changes on retry
    if "429" in message or "resource_exhausted" in message:
        return False   # ordinary rate limiting — transient, keep retrying
    return any(marker in message for marker in _PERMANENT_ERROR_MARKERS)


def _fallback_blocks() -> list:
    """The enabled fallback providers, in the order they should be tried.

    ``llm.fallbacks`` is a list so the chain can be as long as the operator
    wants; a single ``llm.fallback`` mapping is still accepted so an existing
    instance's config keeps working.

    Order is the operator's cost preference, not ours: free providers first,
    metered ones last, so a metered account is only ever reached when every
    free one has failed.
    """
    return [cfg for cfg in _configured_fallbacks() if bool(cfg.get("enabled", False))]


def _configured_fallbacks() -> list:
    """Every fallback block in config, enabled or not."""
    raw = settings.llm.get("fallbacks")
    if raw is None:
        single = settings.llm.get("fallback")
        raw = [single] if single else []
    return [Section(entry) if isinstance(entry, dict) else entry for entry in raw]


def all_providers() -> list[tuple[str, object, bool]]:
    """``[(provider_name, config, enabled)]`` for every configured provider.

    Includes disabled entries, which ``provider_chain`` deliberately omits —
    tooling needs to inspect a candidate provider before it is switched on.
    Keyed by provider name rather than chain position, because a disabled
    entry has no position.
    """
    providers = [(str(settings.llm.provider), settings.llm, True)]
    providers += [
        (str(cfg.provider), cfg, bool(cfg.get("enabled", False)))
        for cfg in _configured_fallbacks()
    ]
    return providers


def provider_chain(*, named: bool = False) -> list[tuple[str, object]]:
    """``[(name, config)]`` for every provider, primary first. One marked ``only_when_named`` is
    left out unless ``named``: only a block that names it may use it (:func:`only_providers`)."""
    chain: list[tuple[str, object]] = [("primary", settings.llm)]
    chain += [(f"fallback:{i}", cfg) for i, cfg in enumerate(_fallback_blocks())
              if named or not cfg.get("only_when_named", False)]
    return chain


def spare_providers() -> list[str]:
    """The free providers kept for the questions of a form (``only_when_named``), in the order they are tried."""
    return [str(cfg.provider) for cfg in _fallback_blocks() if cfg.get("only_when_named", False)]


#: {chain position: until when (monotonic) a provider with ``rest_seconds`` is passed over after a failure}.
_RESTING: dict[str, float] = {}
#: {chain position: the seconds an answer of it takes lately}.
_SECONDS: dict[str, float] = {}


def provider_config(which: str = "primary"):
    """The config block for ``primary``, ``fallback:N``, or ``fallback``.

    Bare ``fallback`` means the first enabled one — the next provider that
    would actually be tried. A provider NAME also resolves, including a
    disabled one, so tooling can address a candidate before switching it on.
    """
    if which == "primary":
        return settings.llm

    blocks = _fallback_blocks()
    index = 0
    if which.startswith("fallback:"):
        index = int(which.split(":", 1)[1])
    elif which != "fallback":
        for name, cfg, _enabled in all_providers():
            if name == which:
                return cfg
        raise ValueError(f"Unknown provider selector: {which!r}")

    try:
        return blocks[index]
    except IndexError as exc:
        raise LLMError(
            f"No fallback provider at position {index}; "
            f"{len(blocks)} are enabled in config.yaml under llm.fallbacks."
        ) from exc


def fallback_enabled() -> bool:
    """True when at least one secondary provider is configured and on."""
    return bool(_fallback_blocks())


def _api_key(cfg, which: str) -> str:
    """Read a provider's key from the env var named in its config block."""
    var = str(cfg.api_key_env)
    key = os.environ.get(var, "").strip()
    if not key:
        # LLMConfigError, not LLMError: a missing key is missing for every job,
        # so the provider is marked unusable for the run instead of being
        # retried five times per job (a local run on 2026-10-05 spent ~45s a
        # job on two absent keys before falling through).
        raise LLMConfigError(
            f"{var} is not set in .env. The {which} LLM provider is "
            f"'{cfg.provider}'; see .env.example."
        )
    return key


# Cached per provider rather than with a single-slot lru_cache, so the primary
# and the fallback can both be live in one run.
_CLIENTS: dict[str, object] = {}

# `${VAR}` left intact by src.config._expand_env — i.e. the variable is unset.
_UNEXPANDED_ENV = re.compile(r"\$\{([A-Z_][A-Z0-9_]*)\}")

# Providers found structurally unusable this run: {which: reason}. Populated by
# LLMConfigError and never retried, so a misconfigured provider costs one log
# line per run instead of one per job.
_DEAD_PROVIDERS: dict[str, str] = {}

# Completions started this run, for `llm.rotation`. One per job: the JD parse
# is the only LLM call (llm.max_calls_per_job).
_CALLS = 0


def get_client(which: str = "primary"):
    """Build and cache the Instructor-wrapped chat client for one provider.

    Any OpenAI-compatible endpoint works, so a provider is entirely determined
    by its ``base_url`` and ``model`` in config.
    """
    if which in _CLIENTS:
        return _CLIENTS[which]

    cfg = provider_config(which)

    import instructor
    from openai import OpenAI

    base_url = str(cfg.base_url)
    # A `${VAR}` that survived expansion means the variable is unset. Catch it
    # here, where the provider and the missing name can both be named, instead
    # of letting httpx raise "Request URL is missing an 'http://' protocol"
    # once per job. On the GitHub Actions run of 2026-08-09 that produced 25
    # identical tracebacks and sent every parse to Groq, which then exhausted
    # its daily token budget mid-run.
    if _UNEXPANDED_ENV.search(base_url):
        missing = ", ".join(_UNEXPANDED_ENV.findall(base_url))
        raise LLMConfigError(
            f"{cfg.provider}: base_url still contains {base_url!r} — "
            f"environment variable(s) not set: {missing}"
        )

    mode = getattr(instructor.Mode, str(cfg.instructor_mode))
    client = OpenAI(
        api_key=_api_key(cfg, which),
        base_url=base_url,
        timeout=float(cfg.get("request_timeout_seconds", 60)),
        max_retries=0,   # retries and backoff are handled below, not by the SDK
    )
    wrapped = instructor.from_openai(client, mode=mode)
    _CLIENTS[which] = wrapped
    log.info(
        "llm_client_built",
        which=which,
        provider=str(cfg.provider),
        model=str(cfg.model),
        base_url=str(cfg.base_url),
    )
    return wrapped


# Live progress for a caller that shows it (the Tailor page and CLI, #20): which
# provider is being tried, which served, and any fallback. A ContextVar, so an
# observer set by one request never sees another's calls.
_observer: ContextVar[Callable[[str, dict], None] | None] = ContextVar(
    "llm_observer", default=None)


@contextmanager
def observe(fn: Callable[[str, dict], None]):
    """Call ``fn(event, fields)`` for provider attempts made inside the block.

    Events: ``trying`` (provider, model), ``fallback`` (from_provider,
    to_provider, reason), ``served`` (provider, seconds).
    """
    token = _observer.set(fn)
    try:
        yield
    finally:
        _observer.reset(token)


#: Providers a block of code may use, or None for the whole chain. A run with its
#: own cost rule sets it: the ATS run may use only the free tiers
#: (``ats_poll.llm_providers``); the paid Gemini account is for the main run alone.
#: A provider marked ``only_when_named`` is used only where such a block names it.
_allowed: ContextVar[frozenset[str] | None] = ContextVar("llm_allowed_providers", default=None)


@contextmanager
def only_providers(names):
    """Restrict every completion inside the block to providers named in ``names``.

    Providers outside the list are dropped from the chain before any call, so
    they are never tried, not even as a last resort. When none of the listed
    providers is in the chain, :func:`complete` raises :class:`LLMBudgetError`,
    which callers already treat as "no LLM for the rest of this run".
    ``names`` of None leaves the chain alone.
    """
    token = _allowed.set(frozenset(str(n) for n in names) if names is not None else None)
    try:
        yield
    finally:
        _allowed.reset(token)


def _emit(event: str, **fields) -> None:
    fn = _observer.get()
    if fn is None:
        return
    try:
        fn(event, fields)
    except Exception:  # a display hook must never fail the call
        log.warning("llm_observer_failed", event=event, exc_info=True)


def reset_clients() -> None:
    """Drop cached clients (tests, and after a config change)."""
    global _CALLS
    _CLIENTS.clear()
    _DEAD_PROVIDERS.clear()
    _RESTING.clear()
    _SECONDS.clear()
    _CALLS = 0


def _quickest_first(chain: list[tuple[str, object]]) -> list[tuple[str, object]]:
    """The rotation's providers as they stand, then the spares by how long they took lately, then the
    last resorts (OpenRouter)."""
    main = [str(n) for n in (settings.llm.get("rotation") or {}).get("providers") or []]
    spares = [entry for entry in chain if entry[1].get("only_when_named", False)]
    spares.sort(key=lambda entry: _SECONDS.get(entry[0], float(entry[1].get("usual_seconds", 60))))
    first = [entry for entry in chain if str(entry[1].provider) in main]
    return first + spares + [entry for entry in chain if entry not in first and entry not in spares]


def _took(which: str, cfg, seconds: float) -> None:
    """Half what it took now, half what it took before: one slow answer moves a provider, not for good."""
    _SECONDS[which] = (_SECONDS.get(which, float(cfg.get("usual_seconds", seconds))) + seconds) / 2


def _rest(which: str, cfg) -> None:
    if seconds := float(cfg.get("rest_seconds", 0) or 0):
        _RESTING[which] = time.monotonic() + seconds


def rotate(chain: list[tuple[str, object]], call_index: int) -> list[tuple[str, object]]:
    """Reorder ``chain`` so the rotation's current leader goes first.

    ``llm.rotation.providers`` names the providers that take turns leading,
    and the lead passes to the next one every ``llm.rotation.every`` calls.
    The others in the rotation follow the leader in their listed order, then
    every provider outside it (the metered tail) in chain order -- so a job
    still tries each free provider before anything that costs money.

    A rotation naming fewer than two providers present in the chain is a
    no-op, as is a missing ``rotation`` block.
    """
    rotation = settings.llm.get("rotation") or {}
    names = [str(n) for n in (rotation.get("providers") or [])]
    members = [entry for entry in chain if str(entry[1].provider) in names]
    if len(members) < 2:
        return chain
    members.sort(key=lambda entry: names.index(str(entry[1].provider)))
    every = max(1, int(rotation.get("every") or 1))
    k = (call_index // every) % len(members)
    lead = members[k:] + members[:k]
    lead_ids = {which for which, _cfg in lead}
    return lead + [entry for entry in chain if entry[0] not in lead_ids]


# The bespoke Ollama transport that used to live here is gone. It existed
# because /v1 was measured as ignoring `response_format`, so Instructor's
# JSON_SCHEMA mode "changed nothing" — that is no longer true (and may have
# been an artefact of an older Ollama). Re-measured 2026-08-09 against Ollama
# 0.32.6: /v1 honours `response_format: {"type": "json_schema", ...}`,
# respecting both `required` and `minItems`, so every provider now shares one
# OpenAI-compatible transport and Instructor owns validation.
#
# Dropping it also fixed the extraction bug. The native path sent the raw
# schema and nothing else, and a 7B model omitted required_skills,
# nice_to_have and responsibilities on 71% of real JDs because the schema made
# them optional. Instructor's JSON_SCHEMA mode also states the schema in the
# prompt, so the model is told the fields exist rather than left to infer it
# from a grammar: 5/5 populated on the same JDs.


def _reask_policy(cfg):
    """Instructor's reask budget for THIS provider — validation errors only.

    Instructor's reask re-sends the request with the validation error appended,
    so the model is told what it got wrong. That is the only retry that helps a
    schema mistake: `max_attempts` above re-sends the identical prompt, which a
    model that just answered wrongly will usually answer wrongly again.

    Measured 2026-08-19: qwen2.5:7b put `hybrid` (a location_type value) into
    `job_type`, and with `max_attempts: 1` the run abandoned a healthy local
    model on its first slip and fell through to a hosted provider.

    Scoped to ValidationError on purpose. Handing Instructor a plain integer
    would also retry connection failures, and the local provider's whole reason
    for `max_attempts: 1` is that an unreachable laptop must fail FAST — three
    reasks against a 180s timeout would cost nine minutes per job.
    """
    reasks = int(cfg.get("validation_reask", 0) or 0)
    if reasks <= 0:
        return 0
    return Retrying(
        stop=stop_after_attempt(reasks + 1),
        retry=retry_if_exception_type(ValidationError),
        reraise=True,
    )


def _sampling(cfg) -> dict:
    """Per-provider sampling knobs, omitted entirely when unset.

    Parsing a job ad has one right answer, so the default creative sampling
    temperature is wrong for it. Measured 2026-08-19 on qwen2.5:3b: dropping
    to 0 cut a parse from 7.0s to 2.6s AND found one more technology — it is
    not a speed/accuracy trade, it is better on both axes.

    Omitted-when-unset on purpose. `temperature` is not universally accepted
    (Anthropic's own 4.7+ models reject it outright), so a provider that
    cannot take it simply leaves the key out of its config block rather than
    needing a code change here.
    """
    temperature = cfg.get("temperature")
    return {} if temperature is None else {"temperature": float(temperature)}


def _with_deadline(fn, seconds: float):
    """Run ``fn()`` but stop waiting for it after ``seconds`` (0 = no limit).

    The call runs on a daemon thread because Python cannot interrupt a thread
    blocked in a socket read. When the deadline passes we stop WAITING -- the
    thread is abandoned, finishes or dies on its own, and its result is
    dropped -- and a daemon thread can't hold the process open at exit. The
    main thread waits on an Event, so Ctrl+C still works mid-call.
    """
    if not seconds or seconds <= 0:
        return fn()
    box: dict = {}
    done = threading.Event()

    def target():
        try:
            box["value"] = fn()
        except BaseException as exc:  # noqa: BLE001 - re-raised on the caller's thread
            box["error"] = exc
        finally:
            done.set()

    threading.Thread(target=target, name="llm-call", daemon=True).start()
    if not done.wait(seconds):
        raise LLMDeadlineError(f"no reply within {seconds:g}s")
    if "error" in box:
        raise box["error"]
    return box["value"]


def _call_once(which: str, cfg, response_model: type[T], messages) -> T:
    """One attempt, through the single client seam every test patches."""
    return get_client(which).chat.completions.create(
        model=str(cfg.model),
        messages=messages,
        response_model=response_model,
        max_retries=_reask_policy(cfg),
        **_sampling(cfg),
    )


def _complete_with(
    which: str, response_model: type[T], messages: list[dict[str, str]]
) -> T:
    """Run one provider's attempt sequence. Raises on give-up."""
    # Already proved unusable this run — don't rebuild the client, don't call,
    # don't log another traceback. Just hand the chain the reason so it moves
    # to the next provider immediately.
    if which in _DEAD_PROVIDERS:
        raise LLMConfigError(_DEAD_PROVIDERS[which])

    cfg = provider_config(which)
    backoff = settings.llm.backoff
    delay = float(backoff.initial_seconds)
    max_delay = float(backoff.max_seconds)
    # A provider may cap its own attempts. A local model is either there or it
    # is not: on a GitHub Actions runner the laptop is unreachable, and the
    # generous retry budget meant for a throttled hosted API would spend five
    # backoffs per job discovering that, before every job.
    attempts = int(cfg.get("max_attempts", backoff.max_attempts))

    last_error: Exception | None = None

    deadline = float(cfg.get("call_deadline_seconds",
                             settings.llm.get("call_deadline_seconds", 0)) or 0)

    for attempt in range(1, attempts + 1):
        try:
            return _with_deadline(
                lambda: _call_once(which, cfg, response_model, messages), deadline
            )
        except LLMDeadlineError as exc:
            # Don't spend the attempt budget waiting out the same stall again:
            # hand the job to the next provider now. Marked transient so it
            # never counts towards abandoning the run.
            log.warning(
                "llm_deadline_exceeded",
                which=which,
                provider=str(cfg.provider),
                model=str(cfg.model),
                attempt=attempt,
                deadline_seconds=deadline,
            )
            exc.transient = True
            raise
        except LLMConfigError as exc:
            # Misconfiguration, not a failed request. Retrying cannot fix it
            # and neither can the next job, so record it once and retire the
            # provider for the run.
            _DEAD_PROVIDERS[which] = str(exc)
            log.error(
                "llm_provider_unusable",
                which=which,
                provider=str(cfg.provider),
                error=str(exc),
            )
            raise
        except Exception as exc:  # noqa: BLE001 - many wrapped types; classify by text
            last_error = exc

            # Account out of budget — no amount of retrying or waiting helps.
            if _is_budget_exhausted(exc):
                log.error(
                    "llm_budget_exhausted",
                    which=which,
                    provider=str(cfg.provider),
                    model=str(cfg.model),
                    attempt=attempt,
                    error=str(exc),
                )
                raise LLMBudgetError(
                    f"{cfg.provider} account is out of budget or quota: {exc}"
                ) from exc

            if _is_permanent(exc):
                log.error(
                    "llm_failure",
                    which=which,
                    provider=str(cfg.provider),
                    model=str(cfg.model),
                    attempt=attempt,
                    permanent=True,
                    error=str(exc),
                    exc_info=exc,
                )
                raise LLMError(
                    f"Call failed permanently "
                    f"(provider={cfg.provider}, model={cfg.model}): {exc}"
                ) from exc

            if attempt < attempts:
                # The provider's own figure beats our guess: it knows when the
                # window reopens, and retrying early just spends an attempt.
                hinted = retry_after_seconds(exc)
                wait = hinted if hinted is not None else delay
                log.warning(
                    "llm_retry",
                    which=which,
                    provider=str(cfg.provider),
                    attempt=attempt,
                    max_attempts=attempts,
                    wait_seconds=round(wait, 2),
                    hinted=hinted is not None,
                    error=str(exc),
                )
                time.sleep(wait)
                if hinted is None:
                    delay = min(delay * 2, max_delay)

    # exc_info=last_error (the captured instance), NOT True — we are outside
    # the except block here, so sys.exc_info() is already cleared.
    log.error(
        "llm_failure",
        which=which,
        provider=str(cfg.provider),
        model=str(cfg.model),
        attempts=attempts,
        error=str(last_error),
        exc_info=last_error,
    )
    exhausted = LLMError(
        f"Call failed after {attempts} attempts "
        f"(provider={cfg.provider}, model={cfg.model})"
    )
    # Retryable errors ran out of attempts rather than proving hopeless: the
    # window may well have reopened by the next job. Marked so the chain can
    # tell "this might work again" from "this cannot".
    exhausted.transient = True
    raise exhausted from last_error


def complete(
    response_model: type[T],
    prompt: str | None = None,
    *,
    system: str | None = None,
    prompt_fn=None,
) -> T:
    """Run one completion and return ``response_model``.

    Walks the configured provider chain in order, each with its own backoff
    budget, and returns the first success.

    The chain exists because both of the day's failures were provider-wide,
    not per-job: a retired model 404'd every request, and a spend cap 429'd
    every request. Either would have taken the whole run down; another
    provider turns that into a slower run instead. Ordinary rate limiting is
    NOT a trigger to move on — the current provider's own backoff handles
    that, and switching on it would send steady traffic down the chain for no
    reason.

    Budget exhaustion moves to the next provider rather than aborting: a spend
    cap is one account's problem, and the whole point of a chain is that
    another account can still serve. :class:`LLMBudgetError` is raised only
    when EVERY provider failed and at least one was out of budget, since the
    next job would hit the same wall — src/main.py abandons the run on it.
    """
    def build(cfg) -> list[dict[str, str]]:
        """The messages for one provider.

        ``prompt_fn`` lets the prompt depend on WHICH provider is about to be
        called, because how much job description to send is a property of the
        provider: a local model has no token budget and should read the whole
        ad, while a metered one further down the chain still needs it bounded.
        Building once up front would send whichever size to both.
        """
        body = prompt_fn(cfg) if prompt_fn is not None else prompt
        messages: list[dict[str, str]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": body})
        return messages

    global _CALLS
    chain = provider_chain(named=_allowed.get() is not None) if fallback_enabled() else [("primary", settings.llm)]
    call_index, _CALLS = _CALLS, _CALLS + 1
    chain = rotate(chain, call_index)

    allowed = _allowed.get()
    if allowed is not None:
        chain = [entry for entry in chain if str(entry[1].provider) in allowed]
        if not chain:
            raise LLMBudgetError(
                f"No allowed LLM provider is configured (allowed: {sorted(allowed)})."
            )
        chain = _quickest_first(chain)

    # Nothing to fall back to: let the provider's own error through untouched,
    # rather than wrapping a single failure in chain language.
    if len(chain) == 1:
        which, cfg = chain[0]
        return _complete_with(which, response_model, build(cfg))

    failures: list[tuple[object, Exception]] = []
    budget_failures = 0

    for position, (which, cfg) in enumerate(chain):
        if position:
            previous_cfg, previous_error = failures[-1]
            log.warning(
                "llm_fallback_engaged",
                from_provider=str(previous_cfg.provider),
                to_provider=str(cfg.provider),
                to_model=str(cfg.model),
                reason=str(previous_error)[:200],
            )
            _emit("fallback", from_provider=str(previous_cfg.provider),
                  to_provider=str(cfg.provider), reason=str(previous_error)[:200])
        started = time.monotonic()
        if started < _RESTING.get(which, 0.0):
            resting = LLMError(f"{cfg.provider} failed a moment ago and is passed over for now")
            resting.transient = True
            failures.append((cfg, resting))
            continue
        _emit("trying", provider=str(cfg.provider), model=str(cfg.model))
        try:
            result = _complete_with(which, response_model, build(cfg))
        except LLMBudgetError as exc:
            budget_failures += 1
            failures.append((cfg, exc))
            _rest(which, cfg)
        except LLMError as exc:
            failures.append((cfg, exc))
            _rest(which, cfg)
        else:
            _took(which, cfg, time.monotonic() - started)
            if position:
                log.info(
                    "llm_fallback_succeeded",
                    provider=str(cfg.provider),
                    position=position,
                )
            # Which provider actually served the call, and which one was
            # meant to lead it -- the only way to see the rotation in a log.
            log.info(
                "llm_served",
                provider=str(cfg.provider),
                lead=str(chain[0][1].provider),
                call=call_index,
                seconds=round(time.monotonic() - started, 2),
            )
            _emit("served", provider=str(cfg.provider),
                  seconds=round(time.monotonic() - started, 2))
            return result

    detail = " | ".join(
        f"{cfg.provider}: {error}" for cfg, error in failures
    )
    summary = f"All {len(chain)} providers failed. {detail}"
    last_error = failures[-1][1]

    # Abandon the run only when nothing here can succeed for the NEXT job
    # either — that is, some account is out of budget and no provider merely
    # ran out of patience. A retired model plus a capped fallback qualifies:
    # both fail every job identically.
    #
    # A transient failure anywhere disqualifies it. A run on 2026-08-08 was
    # abandoned after 4 of 13 jobs because Groq was briefly throttled while
    # Gemini sat behind a spend cap; Groq's window reopens in seconds, so the
    # remaining 9 jobs were perfectly servable.
    any_transient = any(
        getattr(error, "transient", False) for _cfg, error in failures
    )
    if budget_failures and not any_transient:
        raise LLMBudgetError(summary) from last_error
    raise LLMError(summary) from last_error
