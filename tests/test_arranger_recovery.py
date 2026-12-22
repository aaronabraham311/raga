import json

from runner.arranger import digest, save
from scripts.recover_arranger import prepare


def test_recovery_preserves_failed_cell_and_original_history(tmp_path):
    source = tmp_path / "source"
    save(source / "ledger.json", {"request": dict(cost=0.1, state="settled")})
    save(source / "report.json", {})
    folder = source / "attempts/song01/argon"
    save(
        folder / "session.json",
        dict(status="failed", error="Persistent Python worker disconnected"),
    )
    save(folder / "history.json", [dict(turn=0, code="x=42", exit=0, output="")])
    original = (folder / "history.json").read_bytes()
    save(
        folder / "requests/song01-argon-01.json",
        dict(id="song01-argon-01", cost=0.1, reply="```python\nprint(x)\n```"),
    )
    destination = tmp_path / "recovery"
    result = prepare(source, destination)
    assert digest((folder / "history.json").read_bytes()) == digest(original)
    history = json.loads(
        (destination / "attempts/song01/argon/history.json").read_text()
    )
    assert len(history) == 2 and history[-1]["turn"] == 1
    assert history[-1]["code"] == "" and history[-1]["attempted_code"] == "print(x)"
    assert history[-1]["worker_lost"] and "counts toward" in history[-1]["error"]
    assert result[0]["original_history_sha256"] == digest(original)
