#!/bin/bash
# ---------------------------------------------------------------------------
#  Mailex - macOS build. Double-click this file.
#  Installs Homebrew and Python if they are missing, installs every
#  dependency, and produces dist/Mailex.app.
# ---------------------------------------------------------------------------
cd "$(dirname "$0")" || exit 1
HERE="$(pwd)"
LOG="$HERE/build-mac-log.txt"
: > "$LOG"
exec > >(tee -a "$LOG") 2>&1

# A double-clicked .command starts with a bare PATH that has no Homebrew in it.
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
export HOMEBREW_NO_AUTO_UPDATE=1
export HOMEBREW_NO_INSTALL_CLEANUP=1

echo "==============================================="
echo "  Building Mailex for macOS"
echo "  Full log: app/build-mac-log.txt"
echo "==============================================="
echo

die() {
  echo
  echo "==============================================="
  echo "  BUILD FAILED: $*"
  echo "==============================================="
  echo
  echo "Press return to close."
  read -r
  exit 1
}

ensure_brew() {
  if command -v brew >/dev/null 2>&1; then return 0; fi
  echo "Homebrew is not installed. Installing it now - it will ask for your password once."
  /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)" < /dev/tty \
    || die "Homebrew would not install."
  export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
  command -v brew >/dev/null 2>&1 || die "Homebrew installed but brew is still not on the PATH."
}

brew_install() {
  ensure_brew
  echo "  brew install $*"
  brew install "$@" < /dev/null || die "brew install $* failed."
}

# Apple's /usr/bin/python3 links against system Tk 8.5, which PyInstaller
# cannot bundle: the app builds and then never opens a window. Only accept an
# interpreter whose tkinter reports 8.6 or newer. Resolve candidates with
# readlink rather than running python3, because on a clean Mac running
# python3 pops up the Xcode command line tools installer.
pick_python() {
  local c real
  if [ -n "$MAILEX_BUILD_PYTHON" ] && [ -x "$MAILEX_BUILD_PYTHON" ]; then
    if "$MAILEX_BUILD_PYTHON" -c 'import tkinter,sys;sys.exit(0 if tkinter.TkVersion>=8.6 else 1)' 2>/dev/null; then
      echo "$MAILEX_BUILD_PYTHON"; return 0
    fi
  fi
  for c in /opt/homebrew/bin/python3.14 /opt/homebrew/bin/python3.13 /opt/homebrew/bin/python3.12 \
           /opt/homebrew/bin/python3.11 /opt/homebrew/bin/python3.10 /opt/homebrew/bin/python3.9 \
           /usr/local/bin/python3.14 /usr/local/bin/python3.13 /usr/local/bin/python3.12 \
           /usr/local/bin/python3.11 /usr/local/bin/python3.10 /usr/local/bin/python3.9 \
           /Library/Frameworks/Python.framework/Versions/3.14/bin/python3 \
           /Library/Frameworks/Python.framework/Versions/3.13/bin/python3 \
           /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 \
           /Library/Frameworks/Python.framework/Versions/3.11/bin/python3 \
           /Library/Frameworks/Python.framework/Versions/3.10/bin/python3 \
           /Library/Frameworks/Python.framework/Versions/3.9/bin/python3; do
    [ -e "$c" ] || continue
    real="$(readlink -f "$c" 2>/dev/null || echo "$c")"
    [ -x "$real" ] || continue
    case "$real" in /usr/bin/python3) continue ;; esac
    if "$real" -c 'import tkinter,sys;sys.exit(0 if tkinter.TkVersion>=8.6 else 1)' 2>/dev/null; then
      echo "$real"; return 0
    fi
  done
  return 1
}

echo "[1/7] Finding a Python with a usable Tk..."
PY="$(pick_python)" || {
  echo "      None found. Installing Python and Tk through Homebrew..."
  brew_install python python-tk
  PY="$(pick_python)" || die "Even after installing python and python-tk, no interpreter reports Tk 8.6+."
}
echo "      using $PY"
"$PY" -c 'import sys,tkinter;print("      python",sys.version.split()[0],"tk",tkinter.TkVersion)'

echo "[2/7] Creating a clean build environment..."
VENV="$HERE/.venv-build-mac"
rm -rf "$VENV"
"$PY" -m venv "$VENV" || die "Could not create the build environment."
VPY="$VENV/bin/python"

echo "[3/7] Installing dependencies (wheels only, no compiling)..."
"$VPY" -m pip install --upgrade pip wheel >/dev/null || die "pip would not upgrade."
"$VPY" -m pip install --only-binary :all: -r "$HERE/requirements.txt" || die "A dependency has no wheel for this Mac."
"$VPY" -m pip install --only-binary :all: "pyinstaller>=6.11,<7" || die "PyInstaller would not install."
# Optional: PyMuPDF reads complex PDFs better for the content index. No wheel for
# this Python is not an error - the built-in PDF reader takes over.
# PyMuPDF 2 asks pip for onnxruntime and a layout add-on Mailex never uses, so
# it is installed on its own (--no-deps) after clearing what an earlier build
# left, and the layout models that ship inside the pymupdf folder (50 MB) are
# removed so --collect-all cannot sweep them up.
PDF_EXTRA=""
"$VPY" -m pip uninstall -y pymupdf pymupdf-layout pymupdf4llm onnxruntime networkx >/dev/null 2>&1 || true
if "$VPY" -m pip install --only-binary :all: --no-deps -r "$HERE/requirements-optional.txt" >/dev/null 2>&1 \
   && "$VPY" -c "import pymupdf" >/dev/null 2>&1; then
  "$VPY" -c "import importlib.util as u, os, shutil; s = u.find_spec('pymupdf'); s and shutil.rmtree(os.path.join(os.path.dirname(s.origin), 'layout'), ignore_errors=True)"
  echo "      PyMuPDF installed (better PDF text for the index)."
  PDF_EXTRA="--collect-all pymupdf --hidden-import fitz"
else
  echo "      PyMuPDF has no wheel for this Python - PDFs will use the built-in reader."
fi
# Anthropic's library, for the optional AI (off unless switched on in the app).
# Without it the app is unchanged except that the Claude option says it is missing.
AI_FLAGS=""
if "$VPY" -m pip install --only-binary :all: "anthropic>=2,<3" >/dev/null 2>&1; then
  AI_FLAGS="--collect-all anthropic"
else
  echo "      (anthropic did not install - the optional AI's Claude option will be off)"
fi

echo "[4/7] Checking the code before packaging..."
"$VPY" -c "import sys; sys.path.insert(0,'.'); import mailexlib.ui, mailexlib.export, mailexlib.pdfout, mailexlib.indexer; print('      imports ok')" \
  || die "The application does not import cleanly."

echo "[5/7] Packaging (this takes a minute or two)..."
rm -rf "$HERE/build" "$HERE/dist"
"$VPY" -m PyInstaller --noconfirm --clean --windowed \
  --name "Mailex" \
  --osx-bundle-identifier "uk.lowther.mailex" \
  --collect-all reportlab \
  --collect-all PIL \
  --collect-all tkinterdnd2 \
  --collect-submodules mailexlib \
  --hidden-import tkinter \
  --hidden-import tkinter.ttk \
  --hidden-import tkinter.filedialog \
  --hidden-import tkinter.messagebox \
  --hidden-import sqlite3 \
  --exclude-module pytest \
  $PDF_EXTRA \
  $AI_FLAGS \
  "$HERE/mailex_app.py" || die "PyInstaller failed - see the log above."
[ -d "$HERE/dist/Mailex.app" ] || die "dist/Mailex.app was not produced."

echo "[6/7] Clearing quarantine and signing locally..."
# Without these two an app built on Apple silicon is killed the moment it opens.
xattr -cr "$HERE/dist/Mailex.app" || true
codesign --force --deep --sign - "$HERE/dist/Mailex.app" || die "Ad-hoc signing failed."

echo "[7/7] Running the self-test on the built app..."
echo "      It builds three small PST files, reads them back and exports every"
echo "      format. About half a minute, and it will look idle while it works."
rm -f "$HERE/dist/mailex-selftest.txt"
"$HERE/dist/Mailex.app/Contents/MacOS/Mailex" selftest || true
sleep 2
if [ -f "$HERE/dist/mailex-selftest.txt" ]; then
  echo
  cat "$HERE/dist/mailex-selftest.txt"
  if grep -q "PROBLEMS FOUND" "$HERE/dist/mailex-selftest.txt"; then
    echo
    echo "==============================================="
    echo "  BUILT, BUT THE SELF-TEST REPORTED PROBLEMS."
    echo "  See app/dist/mailex-selftest.txt above."
    echo "==============================================="
    echo
    echo "Press return to close."
    read -r
    exit 2
  fi
else
  echo "      (no self-test report was written - check it by hand)"
fi

echo
echo "==============================================="
echo "  DONE.  app/dist/Mailex.app is ready."
echo "  Drag it to your Applications folder."
echo "==============================================="
echo
echo "Press return to close."
read -r
