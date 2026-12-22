#!/usr/bin/env bash
# Negative and positive cases for scripts/check-repo.sh and .gitignore, run on throwaway copies.
set -euo pipefail

here="$(cd "$(dirname "$0")/.." && pwd)"
check="$here/scripts/check-repo.sh"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
failures=0
ncase=0

make_copy() {  # sets $dir
  ncase=$((ncase + 1))
  dir="$tmp/$ncase"
  mkdir -p "$dir"
  (cd "$here" && git ls-files -z | xargs -0 cp --parents -t "$dir/")
  git -C "$dir" init -q
  git -C "$dir" config user.name test
  git -C "$dir" config user.email test@example.invalid
  git -C "$dir" add -A
}

report() {  # want got name
  if [ "$1" = "$2" ]; then echo "ok   $3"; else echo "BAD  $3 (wanted $1, got $2)"; failures=1; fi
}

expect() {  # want name
  local got=fail
  if bash "$check" "$dir" >/dev/null 2>&1; then got=pass; fi
  report "$1" "$got" "$2"
}

rejects_file() {  # path name
  make_copy
  mkdir -p "$dir/$(dirname "$1")"
  printf 'x\n' >"$dir/$1"
  git -C "$dir" add -f -- "$1"
  expect fail "$2"
}

make_copy
expect pass "clean copy passes"

make_copy
echo "name: __PROJECT__" >>"$dir/README.md"
git -C "$dir" add README.md
expect fail "unfilled placeholder is rejected"

make_copy
git -C "$dir" rm -qf LICENSE
expect fail "missing LICENSE is rejected"

make_copy
git -C "$dir" rm -qf content/LICENSE
expect fail "missing content/LICENSE is rejected"

rejects_file "demo.MP4" "tracked video is rejected"
rejects_file ".env" "tracked .env is rejected"
rejects_file "docs/.env" "tracked .env under docs/ is rejected"
rejects_file "cases/x/edit.csv" "tracked case material is rejected"

# Names git quotes unless it is asked for NUL-separated output: Chinese, quotes, line breaks.
rejects_file "cases/案名/逐字稿.txt" "case material with a Chinese name is rejected"
rejects_file "訪談原片.MOV" "video with a Chinese name is rejected"
rejects_file '訪談"一".mp4' "video with a quote in its name is rejected"
rejects_file $'a\nb.mp4' "video with a line break in its name is rejected"
rejects_file "設定/.env" ".env in a Chinese folder is rejected"

rejects_file "Cases/x/note.txt" "case folder in capitals is rejected"
rejects_file "docs/cases/x/note.txt" "nested case folder is rejected"
rejects_file "output/frame.txt" "rendered output is rejected"
rejects_file "錄音.m4a" "phone audio is rejected"
rejects_file "術前.HEIC" "photo is rejected"
rejects_file "粗剪_v01.srt" "subtitle file outside content/ is rejected"
rejects_file "粗剪_v01.cuts.json" "cut list is rejected"

make_copy
mkdir -p "$dir/content/x"
printf '1\n' >"$dir/content/x/字幕.srt"
git -C "$dir" add -A
expect pass "subtitle file under content/ passes"

make_copy
ln -s /tmp "$dir/連結"
git -C "$dir" add -A
expect fail "tracked symlink is rejected"

make_copy
head -c 5242881 /dev/zero >"$dir/素材.bin"
git -C "$dir" add -A
expect fail "file over 5 MB is rejected"

# A plain "git add -A" must not pick these up at all.
make_copy
mkdir -p "$dir/cases/案名" "$dir/output"
for f in "cases/案名/note.txt" "output/a.txt" "訪談.MOV" "訪談.Mp4" "x.cuts.json" "a.HEIC"; do printf 'x' >"$dir/$f"; done
git -C "$dir" add -A
got=pass
for f in "cases/案名/note.txt" "output/a.txt" "訪談.MOV" "訪談.Mp4" "x.cuts.json" "a.HEIC"; do
  if [ -n "$(git -C "$dir" ls-files -z -- "$f" | tr -d '\0')" ]; then got=fail; fi
done
report pass "$got" ".gitignore keeps case material and phone media out of git add -A"

make_copy
rm -rf "$dir/cases"
ln -s /tmp "$dir/cases"
git -C "$dir" add -A
got=pass
if [ -n "$(git -C "$dir" ls-files -- cases)" ]; then got=fail; fi
report pass "$got" ".gitignore ignores a link named cases"

# A file that one commit adds and the next deletes is still public once pushed.
make_copy
git -C "$dir" commit -qm base
base="$(git -C "$dir" rev-parse HEAD)"
range_result() { if (cd "$dir" && bash "$check" --range "$base..HEAD") >/dev/null 2>&1; then echo pass; else echo fail; fi; }
git -C "$dir" commit -q --allow-empty -m empty
report pass "$(range_result)" "range check passes on clean commits"
mkdir -p "$dir/cases/案名"
printf 'x\n' >"$dir/cases/案名/逐字稿.txt"
git -C "$dir" add -f "cases/案名/逐字稿.txt"
git -C "$dir" commit -qm leak
git -C "$dir" rm -q "cases/案名/逐字稿.txt"
git -C "$dir" commit -qm remove
expect pass "file check alone misses a file deleted later"
report fail "$(range_result)" "range check finds a file deleted later"
base="no-such-commit"
report fail "$(range_result)" "range check fails on an unknown base"

exit "$failures"
