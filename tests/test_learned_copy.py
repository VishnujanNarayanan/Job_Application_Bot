"""A practice run reads and writes its own copy of the learned answers (JAB_LEARNED)."""
import os
import subprocess
import sys

CODE = """
from src.autofill import facts, learn
import inspect
print(facts.LEARNED_PATH)
print(inspect.signature(learn.record_submission).parameters['path'].default)
print(any('zzqq' in a for e in facts.load_facts().answers for a in e['asks']))
"""


def test_a_practice_run_uses_its_own_copy(tmp_path) -> None:
    mine = tmp_path / "mine.yaml"
    mine.write_text("learned:\n- {id: l1, ask: What is your zzqq, answer: '5', type: text}\n")
    env = {**os.environ, "JAB_LEARNED": str(mine)}
    out = subprocess.run([sys.executable, "-c", CODE], env=env, capture_output=True, text=True, check=True).stdout.split("\n")
    assert out[-4:-1] == [str(mine), str(mine), "True"]
