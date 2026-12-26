"""LibreOffice is run without its printer (CUPS) lookup: with no print
server it waited 30 s on every resume."""

import subprocess
from pathlib import Path

from src.endpoint import pdf_convert


def test_libreoffice_runs_without_the_printer_lookup(tmp_path, monkeypatch):
    seen = {}
    docx = tmp_path / "r.docx"
    docx.write_bytes(b"x")

    def run(cmd, **kw):
        seen.update(kw)
        Path(cmd[cmd.index("--outdir") + 1], "r.pdf").write_bytes(b"%PDF")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(pdf_convert.shutil, "which", lambda _: "/usr/bin/soffice")
    monkeypatch.setattr(pdf_convert.subprocess, "run", run)
    monkeypatch.setenv("PATH_MARKER", "kept")
    assert pdf_convert.to_pdf(docx, tmp_path).name == "r.pdf"
    assert seen["env"]["SAL_DISABLE_CUPS"] == "1"
    assert seen["env"]["PATH_MARKER"] == "kept"


def test_two_conversions_at_once_take_turns(tmp_path, monkeypatch):
    """LibreOffice runs one instance per profile: a second started meanwhile exited 1 (a 500)."""
    import threading
    import time

    running, overlap = [0], []

    def run(cmd, **kw):
        running[0] += 1
        overlap.append(running[0])
        time.sleep(0.2)
        Path(cmd[cmd.index("--outdir") + 1], Path(cmd[-1]).stem + ".pdf").write_bytes(b"%PDF")
        running[0] -= 1
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(pdf_convert.shutil, "which", lambda _: "/usr/bin/soffice")
    monkeypatch.setattr(pdf_convert.subprocess, "run", run)
    monkeypatch.setattr(pdf_convert, "_LOCK", tmp_path / "lo.lock")
    docs = []
    for name in ("a", "b", "c"):
        d = tmp_path / f"{name}.docx"
        d.write_bytes(b"x")
        docs.append(d)
    threads = [threading.Thread(target=pdf_convert.to_pdf, args=(d, tmp_path)) for d in docs]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert max(overlap) == 1
    assert all((tmp_path / f"{d.stem}.pdf").exists() for d in docs)
