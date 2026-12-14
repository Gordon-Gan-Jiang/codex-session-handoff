#!/bin/sh
# Install the session-handoff skill as a self-contained personal skill so it is
# available in EVERY project for this user. No repo path dependency.
#
# From a local checkout:   ./install.sh [--force]
# One-liner (macOS / Linux / WSL / Git Bash):
#   curl -fsSL https://raw.githubusercontent.com/Gordon-Gan-Jiang/codex-session-handoff/main/install.sh | sh
set -eu

REPO_SLUG="${SESSION_HANDOFF_REPO:-Gordon-Gan-Jiang/codex-session-handoff}"
REF="${SESSION_HANDOFF_REF:-main}"

NAME="session-handoff"
SCOPE="codex"      # codex | agents
ACTION="install"
WITH_TESTS=1
FORCE=0

usage() {
  cat <<EOF
Usage: ./install.sh [options]
       curl -fsSL https://raw.githubusercontent.com/${REPO_SLUG}/main/install.sh | sh
       curl -fsSL .../install.sh | sh -s -- --force --no-tests

  --scope codex|agents   where to install (default: codex -> ~/.codex/skills)
  --no-tests             skip copying tests/ (smaller bundle)
  --uninstall            remove the installed skill
  --force                overwrite an existing install
  -h, --help             show this help

Env:
  CODEX_HOME             codex home (default: ~/.codex)
  PYTHON                 python 3.8+ executable (default: python3, then python)
  SESSION_HANDOFF_REPO   GitHub owner/repo (default: ${REPO_SLUG})
  SESSION_HANDOFF_REF    branch, tag or commit (default: main)

After install, open a NEW Codex session (or restart the app) so the skill index
reloads, then type:  \$session-handoff
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --scope)
      if [ $# -lt 2 ] || [ -z "${2:-}" ]; then
        echo "error: --scope requires a value (codex|agents)" >&2
        usage >&2
        exit 2
      fi
      case "$2" in
        -*)
          echo "error: --scope requires a value (codex|agents)" >&2
          usage >&2
          exit 2
          ;;
      esac
      SCOPE="$2"; shift 2 ;;
    --no-tests) WITH_TESTS=0; shift ;;
    --uninstall) ACTION="uninstall"; shift ;;
    --force) FORCE=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown arg: $1" >&2; usage >&2; exit 2 ;;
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

TMP_DIR=""
TEST_LOG=""
QUAL_LOG=""
cleanup() {
  if [ -n "$TEST_LOG" ]; then rm -f "$TEST_LOG"; fi
  if [ -n "$QUAL_LOG" ]; then rm -f "$QUAL_LOG"; fi
  if [ -n "$TMP_DIR" ] && [ -d "$TMP_DIR" ]; then rm -rf "$TMP_DIR"; fi
}
trap cleanup EXIT HUP INT TERM

# Local checkout when the script sits next to the repo; otherwise bootstrap
# from a GitHub archive tarball (branch, tag or commit).
REPO=""
if [ -f "$0" ]; then
  SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
  if [ -f "$SCRIPT_DIR/skills/session-handoff/SKILL.md" ]; then
    REPO="$SCRIPT_DIR"
  fi
fi

if [ -z "$REPO" ]; then
  if ! command -v tar >/dev/null 2>&1; then
    echo "error: tar is required for remote install" >&2
    exit 1
  fi
  if command -v curl >/dev/null 2>&1; then
    download() { curl -fsSL "$1" -o "$2"; }
  elif command -v wget >/dev/null 2>&1; then
    download() { wget -qO "$2" "$1"; }
  else
    echo "error: curl or wget is required for remote install" >&2
    exit 1
  fi
  TMP_DIR="$(mktemp -d 2>/dev/null || mktemp -d -t session-handoff)"
  URL="https://github.com/${REPO_SLUG}/archive/${REF}.tar.gz"
  echo "downloading: $URL"
  if ! download "$URL" "$TMP_DIR/repo.tar.gz"; then
    echo "error: failed to download $URL" >&2
    exit 1
  fi
  mkdir -p "$TMP_DIR/repo"
  tar -xzf "$TMP_DIR/repo.tar.gz" -C "$TMP_DIR/repo" --strip-components=1
  REPO="$TMP_DIR/repo"
fi

if [ ! -f "$REPO/skills/session-handoff/SKILL.md" ]; then
  echo "error: skills/session-handoff/SKILL.md not found (run from the repo or use the one-liner)" >&2
  exit 1
fi

# Resolve Python before touching an existing install, so a missing interpreter
# does not destroy a working copy.
PY="${PYTHON:-}"
if [ -n "$PY" ]; then
  if ! "$PY" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 8) else 1)' >/dev/null 2>&1; then
    echo "error: PYTHON=$PY is not a usable Python 3.8+ interpreter" >&2
    exit 1
  fi
else
  for cand in python3 python; do
    if command -v "$cand" >/dev/null 2>&1 && "$cand" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 8) else 1)' >/dev/null 2>&1; then
      PY="$cand"
      break
    fi
  done
  if [ -z "$PY" ]; then
    echo "error: Python 3.8+ not found (tried python3, python); set PYTHON=/path/to/python" >&2
    exit 1
  fi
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
PY ?= python3
PYTHONPATH := lib
export PYTHONPATH
.PHONY: quality test check demo
quality:
	$(PY) scripts/eval_quality.py
test:
	$(PY) -m unittest discover -s tests -p 'test_*.py' -v
demo:
	$(PY) scripts/handoff.py --cwd "$$(pwd)"
check: test quality
MAKE

echo "installed: $DEST"

TEST_LOG="${TMPDIR:-/tmp}/sh_install_test_$$.log"
QUAL_LOG="${TMPDIR:-/tmp}/sh_install_quality_$$.log"

if [ "$WITH_TESTS" -eq 1 ]; then
  if ( cd "$DEST" && PYTHONPATH=lib PYTHONUTF8=1 "$PY" -m unittest discover -s tests -p 'test_*.py' >"$TEST_LOG" 2>&1 ); then
    count="$(grep -oE 'Ran [0-9]+ tests' "$TEST_LOG" 2>/dev/null | grep -oE '[0-9]+' | tail -1 || true)"
    echo "self-check tests: OK (${count:-?} tests)"
  else
    echo "self-check tests: FAIL"; tail -20 "$TEST_LOG" || true; exit 1
  fi
fi

if ( cd "$DEST" && PYTHONPATH=lib PYTHONUTF8=1 "$PY" scripts/eval_quality.py >"$QUAL_LOG" 2>&1 ); then
  echo "self-check quality: OK"
else
  echo "self-check quality: FAIL"; tail -20 "$QUAL_LOG" || true; exit 1
fi

echo
echo "done. Open a NEW Codex session (or restart), then type: \$session-handoff"
