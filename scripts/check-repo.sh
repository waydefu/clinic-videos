#!/usr/bin/env bash
# Repository hygiene gate: required files, no unfilled template placeholders, and no private case material,
# media, secrets, links, oversized files or unexpected kinds of file in git.
# Usage: scripts/check-repo.sh [repo-root]          check what is staged (after a commit: what is committed)
#        scripts/check-repo.sh --range BASE..HEAD   check every file that any commit in the range adds or changes
# Exit 0 = pass, 1 = fail.
#
# File names are read NUL-separated. Without -z, git prints a Chinese name as "cases/\346\241\210/..." in
# double quotes, which matches no pattern below, so the private files would pass.
# Contents are read from git, not from the disk: what is staged can differ from the working copy.
set -euo pipefail

range=""
if [ "${1:-}" = "--range" ]; then
  range="${2:?--range needs BASE..HEAD}"
  case "$range" in ..*) echo "FAIL: --range has no BASE: $range" >&2; exit 1 ;; esac
  root="$(git rev-parse --show-toplevel)"
else
  root="${1:-$(git rev-parse --show-toplevel)}"
fi
cd "$root"
fail=0
err() { echo "FAIL: $*" >&2; fail=1; }

# What this repository is made of. Anything else is refused, because no list of private file names is ever complete
# (訪談.mov.crdownload, 素材.zip, edit.xlsx, "cases (1)/..."). A new kind of file is added here on purpose.
pages='(license|\.gitignore|(.+/)?\.env\.example|(readme|agents|claude|contributing|security|changelog)\.md)'
code='(\.githooks/[a-z-]+|(\.github|governance|scripts|tests|tools)/[a-z0-9_./-]+\.(md|py|sh|ya?ml|json))'
public='(docs|content)/(.+/)?(license|[^/]+\.(md|json|csv|srt|vtt|ass|jpe?g|png|webp|gif))'

# These files, no others. film-meeting.js is deleted; its name stays because --range also looks at the commit that added it.
forms='(templates/(brand|timeline\.v01)\.json|\.claude/skills/(clinic|study)-film/skill\.md|\.claude/workflows/(study-films|film-review|film-meeting)\.js)'

known_kind() {  # lower-case path
  local LC_ALL=C  # byte by byte: under a Big5 locale a Chinese name is no valid text and matches nothing
  [[ "$1" =~ ^($pages|$code|$public|$forms)$ ]]
}

check_name() {
  local low="${1,,}" shown
  shown="$(printf '%q' "$1")"
  # Names that must never enter git, wherever they are and however they are capitalised.
  case "/$low/" in
    */cases/*|*/cases[!a-z/]*/?*) err "case material tracked: $shown (cases/ is private, git ignores it)"; return ;;
    */output/*|*/renders/*) err "rendered output tracked: $shown"; return ;;
  esac
  case "$low" in
    *.env.example) ;;
    .env*|*/.env*|*.env) err "env file tracked: $shown"; return ;;
    *.mp4|*.m4v|*.mov|*.mkv|*.webm|*.avi|*.3gp|*.3g2|*.mts|*.m2ts|*.mpg|*.mpeg|*.wmv|*.mxf|\
    *.wav|*.mp3|*.m4a|*.aac|*.flac|*.ogg|*.oga|*.opus|*.amr|*.caf|*.aif|*.aiff|*.wma)
      err "media file tracked: $shown (rendered output belongs in output/, which git ignores)"; return ;;
    *.cuts.json) err "cut list tracked: $shown (it belongs next to the film in cases/)"; return ;;
    docs/*|content/*) ;;  # synthetic pictures, published subtitles: put there on purpose, reviewed in the PR
    *.jpg|*.jpeg|*.png|*.heic|*.heif|*.webp|*.gif|*.tif|*.tiff|*.bmp|*.dng)
      err "picture tracked outside docs/ and content/: $shown (photos and stills of patients belong in cases/)"
      return ;;
    *.srt|*.srt.bak*|*.vtt|*.ass|*.csv)
      err "subtitle or edit list tracked outside docs/ and content/: $shown (it holds what a patient said)"
      return ;;
  esac
  known_kind "$low" ||
    err "unexpected kind of file: $shown (private files belong in cases/; a new kind is allowed in scripts/check-repo.sh)"
}

check_entry() {  # mode blob path
  local shown
  shown="$(printf '%q' "$3")"
  check_name "$3"
  case "$1" in
    120000) err "symlink tracked: $shown (it can point at private files)" ;;
    160000) err "submodule tracked: $shown" ;;
    *) if [ "$(git cat-file -s "$2")" -gt 5242880 ]; then err "file over 5 MB tracked: $shown"; fi ;;
  esac
}

if [ -n "$range" ]; then
  commits="$(git rev-list --count "$range")"  # process substitution hides a failing git: a bad range stops here
  while IFS= read -r -d '' entry; do
    case "$entry" in :*) ;; *) err "cannot read this line of git log: $(printf '%q' "$entry")"; continue ;; esac
    IFS= read -r -d '' path
    read -r _ mode _ blob _ <<<"$entry"
    check_entry "$mode" "$blob" "$path"
  done < <(git log --no-show-signature -z -m --no-renames --diff-filter=AMT --raw --no-abbrev --format= "$range")
  if [ "$fail" -eq 0 ]; then echo "check-repo: PASS ($commits commits in $range)"; fi
  exit "$fail"
fi

git ls-files >/dev/null  # same reason: stop here if this is not a git repository
for f in README.md LICENSE content/LICENSE AGENTS.md SECURITY.md CONTRIBUTING.md docs/INDEX.md; do
  git cat-file -e ":./$f" 2>/dev/null || err "missing required file $f"
done

while IFS= read -r -d '' entry; do
  path="${entry#*$'\t'}"
  read -r mode blob _ <<<"${entry%%$'\t'*}"
  check_entry "$mode" "$blob" "$path"
  [ "$mode" = 100644 ] || [ "$mode" = 100755 ] || continue
  # Unfilled template placeholders such as __PROJECT__ (this script and its test define the pattern).
  case "$path" in
    scripts/check-repo.sh|tests/check-repo.test.sh) ;;
    *) if m="$(grep -nEI -m1 '__[A-Z][A-Z_]*__' < <(git cat-file blob "$blob") 2>/dev/null)"; then
         err "unfilled placeholder in $(printf '%q' "$path"): $m"
       fi ;;
  esac
done < <(git ls-files -s -z)

if [ "$fail" -eq 0 ]; then echo "check-repo: PASS"; fi
exit "$fail"
