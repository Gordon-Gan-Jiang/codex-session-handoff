#!/usr/bin/env python3
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve()
for _cand in (HERE.parents[1] / "src", HERE.parents[1] / "lib"):
    if _cand.exists():
        sys.path.insert(0, str(_cand))
        break

from session_handoff.cli import quality_main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(quality_main(sys.argv[1:]))
