#!/usr/bin/env bash
# Install the session-handoff skill as a self-contained personal skill so it is
# available in EVERY project for this user. No repo path dependency.
set -euo pipefail

REPO="$(cd "$(dirname "$0")" && pwd)"
NAME="session-handoff"
SCOPE="codex"      # codex | agents
ACTION="install"
WITH_TESTS=1
FORCE=0

usage() {
  cat <<EOF
Usage: ./install.sh [options]

  --scope codex|agents   where to install (default: codex -> ~/.codex/skills)
  --no-tests             skip copying tests/ (smaller bundle)
  --uninstall            remove the installed skill
  --force                overwrite an existing install
  -h, --help             show this help

Env:
  CODEX_HOME             codex home (default: ~/.codex)

After install, open a NEW Codex session (or restart the app) so the skill index
reloads, then type:  \$session-handoff
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --scope)
      if [ $# -lt 2 ] || [ -z "${2:-}" ] || [[ "${2:-}" == -* ]]; then
        echo "error: --scope requires a value (codex|agents)" >&2
        usage >&2
        exit 2
      fi
      SCOPE="$2"; shift 2 ;;
    --no-tests) WITH_TESTS=0; shift ;;
    --uninstall) ACTION="uninstall"; shift ;;
    --force) FORCE=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown arg: $1" >&2; usage; exit 2 ;;
  esac
done

CODEX_HOME_DIR="${CODEX_HOME:-$HOME/.codex}"
case "$SCOPE" in
  codex) ROOT="$CODEX_HOME_DIR/skills" ;;
  agents) ROOT="$HOME/.agents/skills" ;;
  *) echo "bad --scope: $SCOPE" >&2; exit 2 ;;
esac
DEST="$ROOT/$NAME"

if [ "$ACTION" = "uninstall" ]; then
  if [ -e "$DEST" ] || [ -L "$DEST" ]; then
    rm -rf "$DEST"
    echo "removed: $DEST"
  else
    echo "not installed: $DEST"
  fi
  exit 0
fi

if [ ! -f "$REPO/skills/session-handoff/SKILL.md" ]; then
  echo "error: run from the repo (skills/session-handoff/SKILL.md not found)" >&2
  exit 1
fi

if [ -e "$DEST" ]; then
  if [ "$FORCE" -ne 1 ]; then
    echo "already exists: $DEST (use --force to overwrite)" >&2
    exit 1
  fi
  rm -rf "$DEST"
fi

mkdir -p "$DEST/scripts" "$DEST/lib"

cp "$REPO/skills/session-handoff/SKILL.md" "$DEST/SKILL.md"
cp "$REPO/README.md" "$DEST/README.md"
cp -R "$REPO/src/session_handoff" "$DEST/lib/session_handoff"

# strip caches
find "$DEST/lib" -type d -name '__pycache__' -prune -exec rm -rf {} + 2>/dev/null || true
find "$DEST/lib" -type f -name '*.pyc' -delete 2>/dev/null || true

cp "$REPO/scripts/collect_handoff.py" "$REPO/scripts/handoff.py" "$REPO/scripts/eval_quality.py" "$DEST/scripts/"
chmod +x "$DEST/scripts/"*.py

if [ "$WITH_TESTS" -eq 1 ]; then
  mkdir -p "$DEST/tests"
  cp "$REPO/tests/"*.py "$DEST/tests/"
fi

cat > "$DEST/Makefile" <<'MAKE'
PYTHONPATH := lib
export PYTHONPATH
.PHONY: quality test check demo
quality:
	python3 scripts/eval_quality.py
test:
	python3 -m unittest discover -s tests -p 'test_*.py' -v
demo:
	python3 scripts/handoff.py --cwd "$$(pwd)"
check: test quality
MAKE

echo "installed: $DEST"

if [ "$WITH_TESTS" -eq 1 ]; then
  if ( cd "$DEST" && PYTHONPATH=lib python3 -m unittest discover -s tests -p 'test_*.py' >/tmp/sh_install_test.log 2>&1 ); then
    count="$(grep -oE 'Ran [0-9]+ tests' /tmp/sh_install_test.log 2>/dev/null | grep -oE '[0-9]+' | tail -1 || true)"
    echo "self-check tests: OK (${count:-?} tests)"
  else
    echo "self-check tests: FAIL"; tail -20 /tmp/sh_install_test.log; exit 1
  fi
fi

if ( cd "$DEST" && PYTHONPATH=lib python3 scripts/eval_quality.py >/tmp/sh_install_quality.log 2>&1 ); then
  echo "self-check quality: OK"
else
  echo "self-check quality: FAIL"; tail -20 /tmp/sh_install_quality.log; exit 1
fi

echo
echo "done. Open a NEW Codex session (or restart), then type: \$session-handoff"
