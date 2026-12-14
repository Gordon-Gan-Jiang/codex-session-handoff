import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
for _cand in (ROOT / "src", ROOT / "lib"):
    if _cand.exists():
        if str(_cand) not in sys.path:
            sys.path.insert(0, str(_cand))
        break


def write_session(path, events, cwd="", thread_id="t", model="gpt-test", provider="test"):
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    meta = {
        "session_id": thread_id,
        "cwd": cwd,
        "model": model,
        "model_provider": provider,
        "cli_version": "test",
        "history_mode": "paginated",
    }
    lines = [json.dumps({"type": "session_meta", "payload": meta}, ensure_ascii=False)]
    lines += [json.dumps(e, ensure_ascii=False) for e in events]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def fake_git_runner(overrides=None):
    table = {
        "rev-parse --is-inside-work-tree": (0, "true\n"),
        "rev-parse --abbrev-ref": (0, "main\n"),
        "rev-parse --short HEAD": (0, "abc1234\n"),
        "status --porcelain": (0, " M a.py\n?? b.py\n"),
        "diff --stat": (0, " a.py | 2 ++\n"),
        "log -1 --oneline": (0, "abc1234 init commit\n"),
    }
    if overrides:
        table.update(overrides)

    def run(args):
        joined = " ".join(args)
        for key, value in table.items():
            if key in joined:
                return value
        return (0, "")

    return run
