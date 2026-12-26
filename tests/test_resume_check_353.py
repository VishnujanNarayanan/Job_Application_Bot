"""#353: the résumé a form carries is checked by its content, not its (shared) file name."""

from __future__ import annotations

import base64

from src.atsapply import apply as ats
from src.resume_fingerprint import fingerprint


def _pdf(body: bytes, stamp: bytes, doc_id: bytes) -> bytes:
    """A PDF as LibreOffice writes it: the same body, fresh dates and ID on every render."""
    return (b"%PDF-1.7\n" + body + b"\n<xmp:CreateDate>" + stamp + b"</xmp:CreateDate>"
            b"<xmp:ModifyDate>" + stamp + b"</xmp:ModifyDate><xmp:MetadataDate>" + stamp + b"</xmp:MetadataDate>"
            b"/CreationDate(D:" + stamp + b")>>\n/ID [ <" + doc_id + b">\n<" + doc_id + b"> ]\n"
            b"/DocChecksum /" + doc_id + b"\n>>\n%%EOF")


MINE = _pdf(b"Data Engineer at Acme: Spark, Airflow", b"2026-12-24T13:09:24+05:30", b"D897FA40482510940980D1ECA3837A19")
MINE_AGAIN = _pdf(b"Data Engineer at Acme: Spark, Airflow", b"2026-12-24T13:12:01+05:30", b"0A1B2C3D4E5F60718293A4B5C6D7E8F9")
OTHER = _pdf(b"DevOps Engineer at Beta: Terraform, AWS", b"2026-12-24T13:09:24+05:30", b"D897FA40482510940980D1ECA3837A19")


def test_two_renders_of_one_resume_share_a_fingerprint() -> None:
    assert MINE != MINE_AGAIN
    assert fingerprint(MINE) == fingerprint(MINE_AGAIN)


def test_another_jobs_resume_never_does() -> None:
    assert fingerprint(MINE) != fingerprint(OTHER)


class _Page:
    def __init__(self, files: list[bytes] | Exception):
        self.files = files

    def evaluate(self, js):
        if isinstance(self.files, Exception):
            raise self.files
        enc = lambda fs: [base64.b64encode(f).decode() for f in fs]  # noqa: E731
        return {"boxed": enc(self.files), "attached": enc(self.attached)}

    attached: list[bytes] = []


class _Served:
    def __init__(self, data: bytes):
        self.data = data

    def read(self):
        return self.data

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _serve(monkeypatch, data: bytes) -> None:
    import urllib.request

    monkeypatch.setattr(urllib.request, "urlopen", lambda url, timeout=0: _Served(data))


def test_the_jobs_own_resume_in_the_box_is_verified(monkeypatch) -> None:
    _serve(monkeypatch, MINE_AGAIN)  # re-rendered since the upload: still this job's
    assert ats.resume_check(_Page([MINE]), "j1") == ("verified", fingerprint(MINE))


def test_another_resume_in_the_box_is_wrong(monkeypatch) -> None:
    _serve(monkeypatch, MINE)
    seen, detail = ats.resume_check(_Page([OTHER]), "j1")
    assert seen == "wrong" and fingerprint(OTHER) in detail


def test_a_box_the_site_emptied_is_unread_not_wrong(monkeypatch) -> None:
    _serve(monkeypatch, MINE)
    assert ats.resume_check(_Page([]), "j1")[0] == "unread"
    assert ats.resume_check(_Page(RuntimeError("detached")), "j1")[0] == "unread"


def test_the_outcome_record_keeps_which_resume_went(monkeypatch, tmp_path) -> None:
    import src.autoapply.run as li
    from src.atsapply import run as runner
    from src.autoapply.linkedin import Outcome

    monkeypatch.setattr(runner, "STATE", tmp_path / "state.json")
    for name in ("notify", "tell", "mark_applied"):
        monkeypatch.setattr(li, name, lambda *a, **k: None)
    job = {"job_id": "greenhouse-acme-1", "site": "ats:greenhouse", "url": "u", "role": "r", "company": "c"}
    state: dict = {}
    runner.report(state, job, Outcome("applied", "ok", resume="verified 0062bd03a73fa189"), dry=False)
    assert state["tried"]["greenhouse-acme-1"]["resume"] == "verified 0062bd03a73fa189"


def test_a_box_the_site_emptied_is_judged_by_what_was_attached(monkeypatch) -> None:
    _serve(monkeypatch, MINE)
    page = _Page([])
    page.attached = [MINE_AGAIN]
    assert ats.resume_check(page, "j1") == ("attached", fingerprint(MINE))
    page.attached = [OTHER]
    assert ats.resume_check(page, "j1")[0] == "wrong"


# LinkedIn: the selected résumé card is checked by its file before Submit.

class _Radio:
    def __init__(self, modal, i):
        self.modal, self.i = modal, i

    def click(self, force=False):
        self.modal.selected = self.i


class _Modal:
    """Résumé cards as LinkedIn lists them: (link to its file or "" for a fresh upload, text)."""

    def __init__(self, cards, selected):
        self.cards, self.selected = cards, selected

    def evaluate(self, js, pick):
        if pick is None:
            return None if self.selected is None else self.cards[self.selected][0]
        return [{"href": h, "text": t} for h, t in self.cards]

    def query_selector_all(self, sel):
        return [_Radio(self, i) for i in range(len(self.cards))]


TODAY = "PDF Vishnujan_Narayanan_Resume.pdf 12/24/2026"


def _li(monkeypatch, files):
    from src.autoapply import linkedin as L

    monkeypatch.setattr(L, "_card_file", lambda page, href: files.get(href))
    monkeypatch.setattr(L.time, "sleep", lambda s: None)
    return L


def _check(L, modal):
    return L.selected_is_mine(None, modal, "j1", MINE, "12/24/2026", "Vishnujan_Narayanan_Resume")


def test_the_selected_card_holding_this_jobs_file_passes(monkeypatch) -> None:
    L = _li(monkeypatch, {"a": MINE_AGAIN})
    assert _check(L, _Modal([("a", TODAY)], 0)) is True
    assert L.RESUME_SEEN["j1"] == f"verified {fingerprint(MINE)}"


def test_another_jobs_card_from_today_is_swapped_for_the_fresh_upload(monkeypatch) -> None:
    # 2026-12-24: right after the upload, the 13:16 job's card was still the selected one.
    L = _li(monkeypatch, {"old": OTHER})
    modal = _Modal([("", TODAY), ("old", TODAY)], 1)
    assert _check(L, modal) is True and modal.selected == 0
    assert L.RESUME_SEEN["j1"] == "uploaded"


def test_another_jobs_card_is_never_kept(monkeypatch) -> None:
    L = _li(monkeypatch, {"old": OTHER, "older": OTHER})
    assert _check(L, _Modal([("old", TODAY), ("older", TODAY)], 0)) is False
    assert L.RESUME_SEEN["j1"] == "wrong"


def test_a_card_whose_file_cant_be_read_is_asked_again(monkeypatch) -> None:
    L = _li(monkeypatch, {})
    assert _check(L, _Modal([("a", TODAY)], 0)) is None
    assert _check(L, _Modal([("a", TODAY)], None)) is None
