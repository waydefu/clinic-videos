#!/usr/bin/env bash
# Negative and positive cases for scripts/check-repo.sh, run on throwaway copies.
set -euo pipefail

here="$(cd "$(dirname "$0")/.." && pwd)"
check="$here/scripts/check-repo.sh"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
failures=0

make_copy() {
  local dir="$tmp/$1"
  mkdir -p "$dir"
  (cd "$here" && git ls-files -z | xargs -0 -I{} cp --parents {} "$dir/")
  git -C "$dir" init -q
  git -C "$dir" add -A
}

expect() {
  local want="$1" name="$2" dir="$3"
  if bash "$check" "$dir" >/dev/null 2>&1; then got=pass; else got=fail; fi
  if [ "$got" = "$want" ]; then echo "ok   $name"; else echo "BAD  $name (wanted $want, got $got)"; failures=1; fi
}

make_copy clean
expect pass "clean copy passes" "$tmp/clean"

make_copy placeholder
echo "name: __PROJECT__" >>"$tmp/placeholder/README.md"
git -C "$tmp/placeholder" add README.md
expect fail "unfilled placeholder is rejected" "$tmp/placeholder"

make_copy media
printf 'x' >"$tmp/media/demo.MP4"
git -C "$tmp/media" add demo.MP4
expect fail "tracked video is rejected" "$tmp/media"

make_copy envfile
printf 'KEY=x\n' >"$tmp/envfile/.env"
git -C "$tmp/envfile" add -f .env
expect fail "tracked .env is rejected" "$tmp/envfile"

make_copy missing
git -C "$tmp/missing" rm -qf LICENSE
expect fail "missing LICENSE is rejected" "$tmp/missing"

make_copy casefile
mkdir -p "$tmp/casefile/cases/x"
printf 'source,in,out\n' >"$tmp/casefile/cases/x/edit.csv"
git -C "$tmp/casefile" add -f cases/x/edit.csv
expect fail "tracked case material is rejected" "$tmp/casefile"

make_copy missingcontent
git -C "$tmp/missingcontent" rm -qf content/LICENSE
expect fail "missing content/LICENSE is rejected" "$tmp/missingcontent"

exit "$failures"
