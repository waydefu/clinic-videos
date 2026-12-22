#!/usr/bin/env bash
# Repository hygiene gate: required files, no unfilled template placeholders, and no private case material,
# media, secrets, links or oversized files in git.
# Usage: scripts/check-repo.sh [repo-root]          check every tracked (or staged) file
#        scripts/check-repo.sh --range BASE..HEAD   check the name of every file any commit in the range adds
# Exit 0 = pass, 1 = fail.
#
# File names are read NUL-separated. Without -z, git prints a Chinese name as "cases/\346\241\210/..." in
# double quotes, which matches no pattern below, so the private files would pass.
set -euo pipefail

range=""
if [ "${1:-}" = "--range" ]; then
  range="${2:?--range needs BASE..HEAD}"
  root="$(git rev-parse --show-toplevel)"
else
  root="${1:-$(git rev-parse --show-toplevel)}"
fi
cd "$root"
fail=0
err() { echo "FAIL: $*" >&2; fail=1; }

# Names that must never enter git, wherever they are and however they are capitalised.
check_name() {
  local low="${1,,}" shown
  shown="$(printf '%q' "$1")"
  case "/$low/" in
    */cases/*) err "case material tracked: $shown (cases/ is private, git ignores it)"; return ;;
    */output/*|*/renders/*) err "rendered output tracked: $shown"; return ;;
  esac
  case "$low" in
    *.env.example) ;;
    .env|*/.env|.env.*|*/.env.*) err "env file tracked: $shown"; return ;;
  esac
  case "$low" in
    *.mp4|*.m4v|*.mov|*.mkv|*.webm|*.avi|*.3gp|*.3g2|*.mts|*.m2ts|*.mpg|*.mpeg|*.wmv|*.mxf|\
    *.wav|*.mp3|*.m4a|*.aac|*.flac|*.ogg|*.oga|*.opus|*.amr|*.caf|*.aif|*.aiff|*.wma)
      err "media file tracked: $shown (rendered output belongs in output/, which git ignores)" ;;
    docs/*|content/*) ;;  # synthetic pictures, published subtitles: put there on purpose, reviewed in the PR
    *.jpg|*.jpeg|*.png|*.heic|*.heif|*.webp|*.gif|*.tif|*.tiff|*.bmp|*.dng)
      err "picture tracked outside docs/ and content/: $shown (photos and stills of patients belong in cases/)" ;;
    *.srt|*.vtt|*.ass|*.csv|*.cuts.json)
      err "subtitle or edit list tracked outside docs/ and content/: $shown (it holds what a patient said)" ;;
  esac
}

if [ -n "$range" ]; then
  git rev-list --quiet "$range"  # process substitution hides a failing git, so fail here on a bad range
  while IFS= read -r -d '' f; do
    [ -z "$f" ] || check_name "$f"
  done < <(git log -z -m --no-renames --diff-filter=AM --name-only --format= "$range")
  if [ "$fail" -eq 0 ]; then echo "check-repo: PASS (every commit in $range)"; fi
  exit "$fail"
fi

for f in README.md LICENSE content/LICENSE AGENTS.md SECURITY.md CONTRIBUTING.md docs/INDEX.md; do
  [ -f "$f" ] || err "missing required file $f"
done

git ls-files >/dev/null  # same reason: stop here if this is not a git repository
while IFS= read -r -d '' f; do
  check_name "$f"
  shown="$(printf '%q' "$f")"
  if [ -L "$f" ]; then err "symlink tracked: $shown (it can point at private files)"; continue; fi
  [ -f "$f" ] || continue
  # Unfilled template placeholders such as __PROJECT__ (this script and its test define the pattern).
  case "$f" in
    scripts/check-repo.sh|tests/check-repo.test.sh) ;;
    *) if m="$(grep -nEI -m1 '__[A-Z][A-Z_]*__' -- "$f" 2>/dev/null)"; then err "unfilled placeholder in $shown: $m"; fi ;;
  esac
  if [ "$(wc -c <"$f")" -gt 5242880 ]; then err "file over 5 MB tracked: $shown"; fi
done < <(git ls-files -z)

if [ "$fail" -eq 0 ]; then echo "check-repo: PASS"; fi
exit "$fail"
