# Sourced by the scripts here: finds Ghidra's headless launcher.
# Set GHIDRA_HOME to your Ghidra folder (the one containing ghidraRun).
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PROJECTS="${GHIDRA_PROJECTS:-$REPO/work/ghidra}"
export GHIDRA_HEADLESS_MAXMEM="${GHIDRA_HEADLESS_MAXMEM:-8G}"
if [ -n "${GHIDRA_HOME:-}" ] && [ -x "$GHIDRA_HOME/support/analyzeHeadless" ]; then
  HEADLESS="$GHIDRA_HOME/support/analyzeHeadless"
elif command -v analyzeHeadless >/dev/null; then
  HEADLESS="$(command -v analyzeHeadless)"
else
  echo "Ghidra not found. Set GHIDRA_HOME to your Ghidra folder (the one containing ghidraRun)." >&2
  exit 1
fi

# Ghidra refuses a project or script path with an element that starts with "." (such as a checkout inside a hidden folder).
# dotfree PATH DIR NAME prints PATH unchanged, or makes DIR/NAME a symlink to it and prints that (the caller removes DIR).
dotfree() {
  case "/$1/" in
    */.[!./]*|*/..?*) ln -s "$1" "$2/$3"; echo "$2/$3" ;;
    *) echo "$1" ;;
  esac
}
