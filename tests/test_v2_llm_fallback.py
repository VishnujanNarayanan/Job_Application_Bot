"""Layer 3 — provider fallback.

Both LLM failures on 2026-08-08 were provider-wide rather than per-job: a
retired model 404'd every request, and hours later a spend cap 429'd every
request. Either would have taken a whole run down. These tests pin the
behaviour that turns those into a slower run instead.

The distinction that matters: a *provider-wide* failure switches providers, a
*transient* one does not. Switching on ordinary rate limiting would send steady
traffic to the secondary for no reason.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from pydantic import BaseModel

from src.llm import client as llm_client
from src.llm.client import LLMBudgetError, LLMError


class Dummy(BaseModel):
    value: str


@pytest.fixture(autouse=True)
def _clean_clients():
    """Clients are cached per provider; don't leak between tests."""
    llm_client.reset_clients()
    yield
    llm_client.reset_clients()


# The first fallback (OpenRouter), named in error messages.
_HOSTED = "fallback:0"


def _split(primary, fallback):
    """Patch get_client so each provider gets its own stub."""
    return patch.object(
        llm_client,
        "get_client",
        side_effect=lambda which="primary": primary if which == "primary" else fallback,
    )


def _client(*, returns=None, raises=None):
    stub = MagicMock()
    if raises is not None:
        stub.chat.completions.create.side_effect = raises
    else:
        stub.chat.completions.create.return_value = returns
    return stub


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

def test_fallback_is_enabled_and_points_elsewhere():
    assert llm_client.fallback_enabled() is True

    primary = llm_client.provider_config("primary")
    fallback = llm_client.provider_config("fallback")
    assert str(fallback.base_url) != str(primary.base_url)
    assert str(fallback.api_key_env) != str(primary.api_key_env)


def test_chain_is_ordered_cheapest_first():
    """Cost order: the free hosted providers, then the metered one.

    Groq and OpenRouter are free (each capped); Gemini is metered and already
    hit a spend cap once. Reordering these would mean paying for work a free
    provider could have done.
    """
    providers = [str(cfg.provider) for _, cfg in llm_client.provider_chain()]

    assert providers[:2] == ["groq", "openrouter"], "the free providers lead"
    assert providers[-1] == "gemini", "the metered provider must be last resort"


def test_ollama_is_gone():
    """#33: Ollama answered only while the laptop was awake, so every GitHub
    Actions run opened on `llm_provider_unusable`. It is not configured at all,
    enabled or not."""
    names = [name for name, _cfg, _enabled in llm_client.all_providers()]
    assert "ollama" not in names


def test_hosted_providers_keep_the_global_clip():
    """The clip exists to survive a hosted token budget; no provider is
    exempt from it now that the uncapped local one is gone."""
    for _, cfg in llm_client.provider_chain():
        assert cfg.get("jd_text") is None, f"{cfg.provider} overrides the clip"


# ---------------------------------------------------------------------------
# Rotation
# ---------------------------------------------------------------------------

def _leads(n):
    chain = llm_client.provider_chain()
    return [str(llm_client.rotate(chain, i)[0][1].provider) for i in range(n)]


def test_rotation_passes_the_lead_every_two_calls():
    assert _leads(12) == ["groq", "groq", "gemini-free", "gemini-free",
                          "gemini", "gemini"] * 2


def test_openrouter_is_only_the_last_resort():
    """2026-10-07: OpenRouter took 111s median (302s worst) with empty replies,
    against 2.5s for gemini-free -- so it never leads, and every rotation
    member is tried before it."""
    chain = llm_client.provider_chain()
    for i in range(6):
        order = [str(cfg.provider) for _, cfg in llm_client.rotate(chain, i)]
        assert sorted(order[:3]) == ["gemini", "gemini-free", "groq"]
        assert order[3:] == ["openrouter"]


def test_rotation_is_a_no_op_without_two_members(monkeypatch):
    chain = llm_client.provider_chain()
    monkeypatch.setitem(llm_client.settings.llm._data, "rotation",
                        {"providers": ["groq"], "every": 2})
    assert llm_client.rotate(chain, 3) == chain


def test_complete_alternates_the_serving_provider():
    """End to end: with all healthy, calls 0-1 go to Groq and 2-3 to
    gemini-free -- no provider carries the whole run."""
    served = []

    def pick(which="primary"):
        name = str(llm_client.provider_config(which).provider)
        stub = MagicMock()
        stub.chat.completions.create.side_effect = (
            lambda **_kw: served.append(name) or Dummy(value=name))
        return stub

    with patch.object(llm_client, "get_client", side_effect=pick):
        for _ in range(4):
            llm_client.complete(Dummy, "p")

    assert served == ["groq", "groq", "gemini-free", "gemini-free"]


def test_openrouter_daily_allowance_counts_as_exhausted():
    """OpenRouter words its free daily cap as a rate limit. Backing off on it
    would spend five attempts per job on a window that does not reopen."""
    exc = RuntimeError("Error code: 429 - Rate limit exceeded: "
                       "free-models-per-day. Add 10 credits to unlock 1000 "
                       "free model requests per day")
    assert llm_client._is_budget_exhausted(exc)


def test_cerebras_stays_disabled():
    """Verified 2026-08-08: the key authenticates and models list, but a real
    call returns 402 payment_required. Enabling it would put a paid provider
    in a free-tier-only pipeline (hard rule #12) — and listing models is not
    enough to notice, which is exactly why this is pinned.
    """
    entries = {name: enabled for name, _cfg, enabled in llm_client.all_providers()}

    assert entries.get("cerebras") is False
    assert "cerebras" not in [
        str(cfg.provider) for _, cfg in llm_client.provider_chain()
    ]


def test_no_provider_in_the_chain_is_a_thinking_model():
    """Reasoning tokens bill as output, on every link that can be billed.

    gemini-3.6-flash cost roughly 20x its apparent token count parsing 60 job
    ads, which is what triggered the spend cap in the first place. A `-free`
    provider is exempt: its key's project has no billing account, so it has
    nothing to bill reasoning tokens to (and new projects can't get 2.5-lite).
    """
    for _, cfg in llm_client.provider_chain():
        if str(cfg.provider).endswith("-free"):
            continue
        model = str(cfg.model)
        assert not model.startswith("gemini-3."), (
            f"{model} may emit reasoning tokens billed as output"
        )

    metered = [
        cfg for _, cfg in llm_client.provider_chain()
        if str(cfg.provider) == "gemini"
    ]
    assert metered, "the chain should still end at the metered provider"
    assert "lite" in str(metered[0].model), (
        "the one provider that costs money must be the cheapest model"
    )


def test_every_provider_has_its_own_key_and_endpoint():
    """A chain that shares a key or a host is not a chain — one outage or one
    exhausted account would take every link down together.

    The one allowed repeat is a vendor's free key beside its paid one
    (gemini-free / gemini): separate accounts, so separate quotas, and the
    other vendors still cover an outage of that host.
    """
    chain = llm_client.provider_chain()

    assert len({str(cfg.api_key_env) for _, cfg in chain}) == len(chain)
    vendors = {str(cfg.provider).removesuffix("-free") for _, cfg in chain}
    assert len({str(cfg.base_url) for _, cfg in chain}) == len(vendors)


def test_clients_are_cached_per_provider():
    """Every provider must be able to coexist within one run."""
    built: list[str] = []

    class FakeOpenAI:
        def __init__(self, **kwargs):
            built.append(kwargs["base_url"])

    # Every provider shares the OpenAI transport now. The one thing that still
    # disqualifies an entry is an unexpanded ${VAR} in its base_url — true for
    # the local model on CI, which has no .env to supply OLLAMA_BASE_URL.
    hosted = [
        (which, cfg) for which, cfg in llm_client.provider_chain()
        if "${" not in str(cfg.base_url)
    ]
    keys = {str(cfg.api_key_env): f"k{i}" for i, (_, cfg) in enumerate(hosted)}

    with patch("openai.OpenAI", FakeOpenAI), \
         patch("instructor.from_openai", side_effect=lambda c, mode: c), \
         patch.dict("os.environ", keys):
        first_which = hosted[0][0]
        clients = [llm_client.get_client(first_which), llm_client.get_client(first_which)]
        clients += [llm_client.get_client(which) for which, _ in hosted[1:]]

    expected = len(hosted)
    assert clients[0] is clients[1], "primary should be cached, not rebuilt"
    assert len({id(c) for c in clients}) == expected, "one client per provider"
    assert len(built) == expected, "each provider builds its own client"


def test_missing_key_names_the_variable_and_the_provider():
    """The commonest setup mistake should say exactly what to add.

    Asked of a hosted provider: the local one authenticates with nothing, so
    it has no key to miss.
    """
    with patch.dict("os.environ", {}, clear=True):
        with pytest.raises(LLMError) as excinfo:
            llm_client.get_client(_HOSTED)

    message = str(excinfo.value)
    assert str(llm_client.provider_config(_HOSTED).api_key_env) in message
    assert _HOSTED in message


# ---------------------------------------------------------------------------
# Failover behaviour
# ---------------------------------------------------------------------------

def test_retired_model_on_primary_falls_back():
    """The first failure of 2026-08-08: 404 'no longer available'."""
    primary = _client(raises=RuntimeError("404 model is no longer available"))
    fallback = _client(returns=Dummy(value="from-fallback"))

    with _split(primary, fallback), patch("time.sleep"):
        assert llm_client.complete(Dummy, "p").value == "from-fallback"

    primary.chat.completions.create.assert_called_once()


def test_spend_cap_on_primary_falls_back():
    """The second failure of 2026-08-08: a 429 that never clears."""
    primary = _client(raises=RuntimeError(
        "429 Your project has exceeded its monthly spending cap."
    ))
    fallback = _client(returns=Dummy(value="ok"))

    with _split(primary, fallback), patch("time.sleep"):
        assert llm_client.complete(Dummy, "p").value == "ok"


def test_missing_primary_key_falls_back():
    """A provider you haven't signed up for yet must not block the run."""
    fallback = _client(returns=Dummy(value="ok"))

    def pick(which="primary"):
        if which == "primary":
            raise LLMError("GROQ_API_KEY is not set in .env")
        return fallback

    with patch.object(llm_client, "get_client", side_effect=pick), \
         patch("time.sleep"):
        assert llm_client.complete(Dummy, "p").value == "ok"


def test_a_hosted_provider_absorbs_throttling_rather_than_escalating():
    """Rate limiting is a hosted provider's own backoff to absorb.

    The local primary is the deliberate exception (max_attempts=1): an absent
    laptop will not become present, so it escalates at once instead.
    """
    calls = {"n": 0}

    def flaky(**kwargs):
        calls["n"] += 1
        if calls["n"] < 3:
            raise RuntimeError("429 Too many requests per minute")
        return Dummy(value="hosted-recovered")

    hosted = MagicMock()
    hosted.chat.completions.create.side_effect = flaky
    downstream = MagicMock()

    with patch.object(
        llm_client, "get_client",
        side_effect=lambda which="primary": hosted if which == _HOSTED else downstream,
    ), patch("time.sleep"):
        result = llm_client._complete_with(
            _HOSTED, Dummy, [{"role": "user", "content": "p"}]
        )

    assert result.value == "hosted-recovered"
    downstream.chat.completions.create.assert_not_called()


def test_primary_exhausting_its_retries_falls_back():
    """Give-up should still try the next provider.

    The primary is local and capped at one attempt, so "exhausting its
    retries" now takes exactly one failure — which is the point.
    """
    primary = _client(raises=RuntimeError("503 service unavailable"))
    fallback = _client(returns=Dummy(value="rescued"))

    with _split(primary, fallback), patch("time.sleep"):
        assert llm_client.complete(Dummy, "p").value == "rescued"

    expected = int(llm_client.provider_config("primary").get("max_attempts", 5))
    assert primary.chat.completions.create.call_count == expected


# ---------------------------------------------------------------------------
# When both are down
# ---------------------------------------------------------------------------

def test_both_out_of_budget_raises_budget_error_to_abort_the_run():
    """src/main.py aborts on this type rather than grinding through the batch."""
    dead = _client(raises=RuntimeError("429 exceeded your current quota"))

    with _split(dead, dead), patch("time.sleep"):
        with pytest.raises(LLMBudgetError):
            llm_client.complete(Dummy, "p")


def test_fallback_budget_exhaustion_surfaces_as_budget_error():
    """Primary merely broken, fallback out of budget -> still abort the run."""
    primary = _client(raises=RuntimeError("404 not found"))
    fallback = _client(raises=RuntimeError(
        "429 Your project has exceeded its monthly spending cap."
    ))

    with _split(primary, fallback), patch("time.sleep"):
        with pytest.raises(LLMBudgetError):
            llm_client.complete(Dummy, "p")


def test_every_failure_is_named_when_the_whole_chain_is_down():
    """Without every provider's own error, debugging is guesswork — the links
    fail for different reasons."""
    primary = _client(raises=RuntimeError("404 not found"))
    fallback = _client(raises=RuntimeError("503 unavailable"))

    with _split(primary, fallback), patch("time.sleep"):
        with pytest.raises(LLMError) as excinfo:
            llm_client.complete(Dummy, "p")

    message = str(excinfo.value)
    chain = llm_client.provider_chain()
    assert f"All {len(chain)} providers failed" in message
    for _, cfg in chain:
        assert str(cfg.provider) in message


def test_a_capped_provider_does_not_stop_a_later_one_serving():
    """A spend cap is one account's problem. Gemini being capped is exactly
    why the chain exists, so it must not abort while a link remains."""
    capped = _client(raises=RuntimeError(
        "429 Your project has exceeded its monthly spending cap."
    ))
    working = _client(returns=Dummy(value="served"))

    last = llm_client.provider_chain()[-1][0]

    def pick(which="primary"):
        return working if which == last else capped

    with patch.object(llm_client, "get_client", side_effect=pick), \
         patch("time.sleep"):
        assert llm_client.complete(Dummy, "p").value == "served"


def test_disabled_fallback_propagates_the_primary_error():
    primary = _client(raises=RuntimeError("404 not found"))

    with _split(primary, MagicMock()), \
         patch.object(llm_client, "fallback_enabled", return_value=False), \
         patch("time.sleep"):
        with pytest.raises(LLMError, match="permanently"):
            llm_client.complete(Dummy, "p")


def test_system_prompt_reaches_both_providers():
    """The fallback must get the same messages, not a truncated retry."""
    primary = _client(raises=RuntimeError("404 not found"))
    fallback = _client(returns=Dummy(value="ok"))

    with _split(primary, fallback), patch("time.sleep"):
        llm_client.complete(Dummy, "user text", system="system text")

    sent = fallback.chat.completions.create.call_args.kwargs["messages"]
    assert sent[0] == {"role": "system", "content": "system text"}
    assert sent[1] == {"role": "user", "content": "user text"}


# ---------------------------------------------------------------------------
# Classification regressions from the live run of 2026-08-08
#
# Verbatim provider messages. Paraphrasing them would defeat the point: the
# bug was a substring match against wording nobody predicted.
# ---------------------------------------------------------------------------

_GROQ_TPM = (
    "Error code: 429 - {'error': {'message': 'Rate limit reached for model "
    "`llama-3.3-70b-versatile` in organization `org_01kzh` service tier "
    "`on_demand` on tokens per minute (TPM): Limit 12000, Used 10986, "
    "Requested 1621. Please try again in 3.035s. Need more tokens? Upgrade to "
    "Dev Tier today at https://console.groq.com/settings/billing', 'type': "
    "'tokens', 'code': 'rate_limit_exceeded'}}"
)


def test_groq_per_minute_limit_is_not_budget_exhaustion():
    """The bug that ended a live run after 5 of 21 jobs.

    Groq appends a billing upsell URL to every rate-limit message, and a bare
    "billing" marker matched it — so a limit that clears in three seconds was
    read as an exhausted account, which sent the run to a capped fallback and
    then abandoned it.
    """
    from src.llm.client import _is_budget_exhausted, _is_permanent

    exc = RuntimeError(_GROQ_TPM)
    assert _is_budget_exhausted(exc) is False
    assert _is_permanent(exc) is False, "it must be retried, not given up on"


def test_a_per_minute_limit_does_not_abandon_the_run():
    """End to end: throttling must cost a retry, never the batch.

    Driven against the hosted provider, which owns the retry budget.
    """
    calls = {"n": 0}

    def throttled(**kwargs):
        calls["n"] += 1
        if calls["n"] < 3:
            raise RuntimeError(_GROQ_TPM)
        return Dummy(value="recovered")

    hosted = MagicMock()
    hosted.chat.completions.create.side_effect = throttled
    downstream = MagicMock()

    with patch.object(
        llm_client, "get_client",
        side_effect=lambda which="primary": hosted if which == _HOSTED else downstream,
    ), patch("time.sleep"):
        result = llm_client._complete_with(
            _HOSTED, Dummy, [{"role": "user", "content": "p"}]
        )

    assert result.value == "recovered"
    downstream.chat.completions.create.assert_not_called(), (
        "a per-minute limit must not reach for another provider"
    )


def test_a_per_day_quota_is_still_exhaustion():
    """Daily quotas share the rate-limit wording but do NOT clear in a run,
    so they must outrank the per-minute markers."""
    from src.llm.client import _is_budget_exhausted

    exc = RuntimeError(
        "429 Rate limit reached: Limit 200 requests per day. "
        "Please try again in 3600s."
    )
    assert _is_budget_exhausted(exc) is True


def test_a_real_spend_cap_is_still_exhaustion():
    """The Gemini message from the same run must keep aborting the run."""
    from src.llm.client import _is_budget_exhausted

    exc = RuntimeError(
        "Error code: 429 - [{'error': {'code': 429, 'message': 'Your project "
        "has exceeded its monthly spending cap. Please go to AI Studio at "
        "https://ai.studio/spend to manage your project spend cap.', "
        "'status': 'RESOURCE_EXHAUSTED'}}]"
    )
    assert _is_budget_exhausted(exc) is True


def test_a_payment_wall_is_exhaustion_not_a_retry():
    """Cerebras returns this for a key that authenticates and lists models.

    Retrying a paywall never helps, so it must move the chain on rather than
    burn the backoff budget. It was briefly misread as transient when the
    over-broad "billing" marker was removed — its message says "billing tab".
    """
    from src.llm.client import _is_budget_exhausted

    exc = RuntimeError(
        "Error code: 402 - {'message': 'Payment required to access this "
        "resource. Visit your billing tab.', 'type': 'payment_required_error', "
        "'code': 'payment_required'}"
    )
    assert _is_budget_exhausted(exc) is True


# ---------------------------------------------------------------------------
# Regressions from the live run of 2026-08-08 (second attempt)
# ---------------------------------------------------------------------------

def test_throttled_primary_plus_capped_fallback_does_not_abandon_the_run():
    """The run that died at 4 of 13 jobs.

    Groq was briefly throttled and the Gemini fallback sat behind a spend cap.
    Treating "any provider out of budget" as exhaustion abandoned the batch —
    but Groq's window reopens in seconds, so the remaining 9 jobs were
    servable. Only a per-job error is correct here.
    """
    throttled = _client(raises=RuntimeError(_GROQ_TPM))
    capped = _client(raises=RuntimeError(
        "429 Your project has exceeded its monthly spending cap."
    ))

    with _split(throttled, capped), patch("time.sleep"):
        with pytest.raises(LLMError) as excinfo:
            llm_client.complete(Dummy, "p")

    assert not isinstance(excinfo.value, LLMBudgetError), (
        "a transient failure anywhere in the chain means the run continues"
    )


def test_every_provider_capped_still_abandons_the_run():
    """The counter-case must keep working: nothing can serve, so stop."""
    capped = _client(raises=RuntimeError(
        "429 Your project has exceeded its monthly spending cap."
    ))

    with _split(capped, capped), patch("time.sleep"):
        with pytest.raises(LLMBudgetError):
            llm_client.complete(Dummy, "p")


def test_the_providers_stated_wait_is_honoured():
    """Groq says "try again in 11.344999999s". Backing off on our own guess
    (2s, 4s) retries before the window reopens and spends the whole attempt
    budget being refused."""
    from src.llm.client import retry_after_seconds

    assert retry_after_seconds(RuntimeError(_GROQ_TPM)) == pytest.approx(3.535)
    assert retry_after_seconds(RuntimeError("Please try again in 11.5s")) == 12.0
    assert retry_after_seconds(RuntimeError("retry after 5 seconds")) == 5.5
    assert retry_after_seconds(RuntimeError("500 internal error")) is None


def test_an_implausible_wait_is_ignored():
    """An hours-long wait is a daily quota, handled by moving the chain on —
    never by blocking the run on a sleep."""
    from src.llm.client import retry_after_seconds

    assert retry_after_seconds(RuntimeError("try again in 3600s")) is None


def test_the_hint_is_actually_slept_on():
    """The saving is only real if the retry loop uses it."""
    waits: list[float] = []
    throttled = _client(raises=RuntimeError("429 rate limit reached; try again in 7s"))

    with patch.object(llm_client, "get_client", return_value=throttled), \
         patch("time.sleep", side_effect=waits.append):
        with pytest.raises(LLMError):
            llm_client._complete_with(
                _HOSTED, Dummy, [{"role": "user", "content": "p"}]
            )

    assert waits and all(w == 7.5 for w in waits), (
        f"expected the stated 7s (+0.5 margin) every time, got {waits}"
    )


def test_openrouter_only_ever_uses_the_free_router():
    """No surprise bill: `openrouter/free` routes each call to whichever free
    model is available at the time. A named model -- even a `:free` one --
    can be withdrawn, and a paid id here would bill the account."""
    cfg = llm_client.provider_config("openrouter")
    assert str(cfg.model) == "openrouter/free"


# ---------------------------------------------------------------------------
# Provider restriction (the ATS run: free tiers only)
# ---------------------------------------------------------------------------

def _record_providers(raises):
    """Patch get_client to note which provider each call reached."""
    reached = []

    def factory(which="primary"):
        reached.append(str(llm_client.provider_config(which).provider))
        return _client(raises=raises)

    return reached, patch.object(llm_client, "get_client", side_effect=factory)


def test_a_provider_for_form_questions_is_used_only_where_it_is_named():
    """gemini-free-2 (2027-01-02): a second free model's own day, kept for the questions of a form."""
    from src.autoapply.drafts import FREE as writer
    from src.autofill.reading import FREE as reader

    reached, patcher = _record_providers(LLMError("down"))
    with patcher, patch("time.sleep"):
        for _ in range(6):
            with pytest.raises(LLMError):
                llm_client.complete(Dummy, "p")
        with llm_client.only_providers(["groq", "gemini-free"]), pytest.raises(LLMError):
            llm_client.complete(Dummy, "p")
        assert reached and not set(reached) & set(llm_client.spare_providers())      # job matching never spends it
        for names in (writer, reader):
            reached.clear()
            llm_client.reset_clients()
            with llm_client.only_providers(names), pytest.raises(LLMError):
                llm_client.complete(Dummy, "p")
            order = list(dict.fromkeys(reached))               # one provider may be tried more than once
            assert set(order) == set(names) and "gemini" not in order
            assert set(order[:2]) == {"groq", "gemini-free"} and order[2] == "gemini-free-2"


def test_a_spare_that_failed_is_passed_over_for_a_while():
    """A slow model that stalls must not hold up every box of a form (2027-01-02)."""
    spare = llm_client.spare_providers()[0]
    reached, patcher = _record_providers(LLMError("down"))
    with patcher, patch("time.sleep"), llm_client.only_providers(["groq", spare]):
        for _ in range(2):
            with pytest.raises(LLMError) as failed:
                llm_client.complete(Dummy, "p")
        assert reached.count(spare) == 1 and spare in str(failed.value)
        llm_client._RESTING.clear()
        with pytest.raises(LLMError):
            llm_client.complete(Dummy, "p")
        assert reached.count(spare) == 2


def test_the_spares_go_quickest_first_by_how_they_did_lately():
    names = llm_client.spare_providers()
    chain = [e for e in llm_client.provider_chain(named=True) if e[1].provider != "gemini"]
    order = lambda: [str(cfg.provider) for _, cfg in llm_client._quickest_first(chain)]  # noqa: E731
    assert len(names) == 6 and [n for n in order() if n in names][0] == "gemini-free-2"
    assert order()[0] == "groq" and order().index("openrouter") > max(order().index(n) for n in names)
    last = next(e for e in chain if str(e[1].provider) == order()[order().index("openrouter") - 1])
    for _ in range(8):
        llm_client._took(*last, 0.5)
    assert [n for n in order() if n in names][0] == str(last[1].provider)      # a slow one that turned quick moves up
    assert order()[0] == "groq"


def test_only_providers_never_reaches_the_paid_gemini_key():
    reached, patcher = _record_providers(LLMError("down"))
    with patcher, patch("time.sleep"), llm_client.only_providers(["groq", "gemini-free"]):
        for _ in range(6):  # every rotation turn, including the one the paid key leads
            with pytest.raises(LLMError):
                llm_client.complete(Dummy, "p")
    assert reached, "the allowed providers were tried"
    assert set(reached) <= {"groq", "gemini-free"}
    assert "gemini" not in reached


def test_no_allowed_provider_means_no_call_and_a_budget_error():
    reached, patcher = _record_providers(LLMError("down"))
    with patcher, patch("time.sleep"), llm_client.only_providers(["no-such-provider"]):
        with pytest.raises(LLMBudgetError):
            llm_client.complete(Dummy, "p")
    assert reached == []


def test_the_restriction_ends_with_the_block():
    with llm_client.only_providers(["groq"]):
        assert llm_client._allowed.get() == frozenset({"groq"})
    assert llm_client._allowed.get() is None
