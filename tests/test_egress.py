"""The per-statement egress count (#201): exact DataRow bytes, grouped."""

from types import SimpleNamespace

from src.state import egress


class _Result:
    def __init__(self, rows):
        self.rows = rows
        self.ntuples, self.nfields = len(rows), len(rows[0]) if rows else 0

    def get_value(self, r, c):
        v = self.rows[r][c]
        return None if v is None else v.encode()


def test_result_bytes_counts_headers_and_values():
    assert egress.result_bytes(_Result([("abc", "de"), ("f", None)])) == (2 * (7 + 8) + 6, 2)
    assert egress.result_bytes(_Result([])) == (0, 0)
    assert egress.result_bytes(None) == (0, 0)


def test_statements_group_by_what_they_read_and_report_the_worst():
    egress.reset()
    cur = SimpleNamespace(pgresult=_Result([("x" * 1000,)] * 3))
    sql = "SELECT master_bullets.text, master_bullets.embedding FROM master_bullets WHERE master_bullets.is_active"
    egress._after(None, cur, sql, {}, None, False)
    egress._after(None, cur, sql.replace("  ", " "), {}, None, False)
    egress._after(None, SimpleNamespace(pgresult=None), "UPDATE ats_boards SET x = 1", {}, None, False)
    events = []
    log = SimpleNamespace(info=lambda e, **kw: events.append((e, kw)))
    total = egress.report(log)
    assert total == 2 * 3 * (7 + 4 + 1000)
    (event, kw), = events
    assert event == "db_egress" and kw["top"][0]["calls"] == 2 and kw["top"][0]["rows"] == 6
    assert kw["top"][0]["sql"].endswith("FROM master_bullets")
    egress.reset()


def test_both_entry_points_report_the_runs_transfer():
    import inspect

    import src.ats_pipeline as ats_pipeline
    import src.main as main

    for mod in (main, ats_pipeline):
        src = inspect.getsource(mod.main)
        assert "egress.report(log)" in src and "neon_budget.log_run_transfer(usage" in src
