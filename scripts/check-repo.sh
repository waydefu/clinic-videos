#!/usr/bin/env bash
# Repository hygiene gate: required files, no unfilled template placeholders,
# no rendered media or oversized files in git, no env files.
# Usage: scripts/check-repo.sh [repo-root]   (exit 0 = pass, 1 = fail)
set -euo pipefail

root="${1:-$(git rev-parse --show-toplevel)}"
cd "$root"
fail=0
err() { echo "FAIL: $*" >&2; fail=1; }

for f in README.md LICENSE content/LICENSE AGENTS.md SECURITY.md CONTRIBUTING.md docs/INDEX.md; do
  [ -f "$f" ] || err "missing required file $f"
done

files=$(git ls-files)

# Unfilled template placeholders such as __PROJECT__ (this script and its test define the pattern).
while IFS= read -r f; do
  case "$f" in scripts/check-repo.sh|tests/check-repo.test.sh) continue ;; esac
  [ -f "$f" ] || continue
  if grep -nE '__[A-Z][A-Z_]*__' "$f" >/dev/null 2>&1; then
    err "unfilled placeholder in $f: $(grep -nE '__[A-Z][A-Z_]*__' "$f" | head -1)"
  fi
done <<<"$files"

# Rendered media, real case material and secrets stay out of git.
while IFS= read -r f; do
  [ -n "$f" ] || continue
  case "$f" in cases/*) err "case material tracked: $f (cases/ is private, git ignores it)" ;; esac
  case "${f,,}" in
    *.mp4|*.mov|*.mkv|*.webm|*.avi|*.wav|*.mp3|*.m4a|*.aac|*.flac)
      err "media file tracked: $f (rendered output belongs in output/, which git ignores)" ;;
    .env|*/.env|.env.*|*/.env.*)
      case "$f" in *.env.example|*/.env.example|.env.example) ;; *) err "env file tracked: $f" ;; esac ;;
  esac
  if [ -f "$f" ] && [ "$(wc -c <"$f")" -gt 5242880 ]; then
    err "file over 5 MB tracked: $f"
  fi
done <<<"$files"

if [ "$fail" -eq 0 ]; then echo "check-repo: PASS"; fi
exit "$fail"
