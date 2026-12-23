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
  git -C "$dir" config commit.gpgsign false
  git -C "$dir" config core.hooksPath /dev/null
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

rejects_file templates/client.json "a filled-in copy of a template is rejected"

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
rejects_file "粗剪_v01.srt.bak" "saved copy of a subtitle file is rejected"

# Names no list would hold: only kinds of file this repository is made of are let in.
for f in "錄音.3gpp" "素材.zip" "edit.xlsx" "訪談.MOV.part" "訪談.mov.crdownload" "逐字稿.txt" "docs/逐字稿.txt" \
         "cases (1)/案名/brief.md" "cases_bak/案名/brief.md" "案名/brief.md" "brief.md" "tests/逐字稿.json" "tools/案名/note.md" "prod.env" ".env~" "tools/cookies"; do
  rejects_file "$f" "unexpected file $f is rejected"
done
make_copy
mkdir -p "$dir/docs/images" "$dir/content/篇名"
printf 'x' | tee "$dir/docs/images/流程.png" "$dir/content/篇名/分鏡.md" "$dir/.env.example" "$dir/tools/new.py" >/dev/null
git -C "$dir" add -A -f
expect pass "ordinary new files pass"

make_copy
mkdir -p "$dir/content/x"
printf '1\n' >"$dir/content/x/字幕.srt"
git -C "$dir" add -A
expect pass "subtitle file under content/ passes"

make_copy
ln -s /tmp "$dir/docs/連結.md"
git -C "$dir" add -A
rm "$dir/docs/連結.md"  # what is staged counts, not what is on the disk
expect fail "tracked symlink is rejected"

make_copy
head -c 5242881 /dev/zero >"$dir/docs/大圖.png"
git -C "$dir" add -A
rm "$dir/docs/大圖.png"
expect fail "file over 5 MB is rejected"

make_copy
git -C "$dir" config core.hooksPath .githooks
mkdir -p "$dir/cases/案名"
printf 'x\n' >"$dir/cases/案名/逐字稿.txt"
git -C "$dir" add -f "cases/案名/逐字稿.txt"
if git -C "$dir" commit -qm leak >/dev/null 2>&1; then got=pass; else got=fail; fi
report fail "$got" "the pre-commit hook stops case material"

# The same hooks folder also guards the push: a commit made before the hooks were on, then a clean-up commit.
make_copy
git -C "$dir" commit -qm base
git init -q --bare "$dir.git"
git -C "$dir" push -q "$dir.git" HEAD:main
git -C "$dir" remote add origin "$dir.git"
git -C "$dir" fetch -q origin
git -C "$dir" config core.hooksPath .githooks
push_result() { if git -C "$dir" push -q origin HEAD:topic >/dev/null 2>&1; then echo pass; else echo fail; fi; }
printf 'x\n' >>"$dir/docs/INDEX.md"
git -C "$dir" commit -qam change
report pass "$(push_result)" "the pre-push hook lets clean commits through"
mkdir -p "$dir/cases"
printf 'x\n' >"$dir/cases/逐字稿.txt"
git -C "$dir" add -f cases
git -C "$dir" commit -qnm leak
git -C "$dir" rm -rq cases
git -C "$dir" commit -qm remove
report fail "$(push_result)" "the pre-push hook stops a file deleted later"

# The local origin/main may still hold a commit that was wiped from the public repository.
git -C "$dir" fetch -q . HEAD
git -C "$dir" update-ref refs/remotes/origin/main HEAD
report fail "$(push_result)" "the pre-push hook does not trust an old origin/main"
git -C "$dir" tag tree "HEAD~1^{tree}"
if git -C "$dir" push -q origin tree >/dev/null 2>&1; then got=pass; else got=fail; fi
report fail "$got" "the pre-push hook stops a tag on a folder instead of a commit"
git -C "$dir" commit -qnm "take 0 of it" --allow-empty
if git -C "$dir" push -q origin ":/take 0 of it:refs/heads/z" >/dev/null 2>&1; then got=pass; else got=fail; fi
report fail "$got" "the pre-push hook reads a source with spaces in it"
if git -C "$dir" push -q origin "HEAD:refs/heads/new" >/dev/null 2>&1; then got=pass; else got=fail; fi
report fail "$got" "the pre-push hook checks a new branch"
git -C "$dir" reset -q --hard HEAD~3
if git -C "$dir" push -q origin "HEAD@{0}:refs/heads/new" >/dev/null 2>&1; then got=pass; else got=fail; fi
report pass "$got" "the pre-push hook lets a clean new branch through"
if git -C "$dir" push -q origin :new >/dev/null 2>&1; then got=pass; else got=fail; fi
report pass "$got" "the pre-push hook lets a remote branch be deleted"

# A plain "git add -A" must not pick these up at all.
make_copy
mkdir -p "$dir/cases/案名" "$dir/output"
for f in "cases/案名/note.txt" "output/a.txt" "訪談.MOV" "訪談.Mp4" "x.cuts.json" "a.HEIC" \
         "v1.srt.bak2" "cases (1)/a.txt"; do mkdir -p "$dir/$(dirname "$f")"; printf 'x' >"$dir/$f"; done
git -C "$dir" add -A
got=pass
for f in "cases/案名/note.txt" "output/a.txt" "訪談.MOV" "訪談.Mp4" "x.cuts.json" "a.HEIC" \
         "v1.srt.bak2" "cases (1)/a.txt"; do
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
# With log.showSignature, git log prints lines of gpg before the first file of a signed commit.
cat >"$tmp/gpg" <<'FAKE'
#!/bin/sh
case " $* " in
  *--verify*) echo "gpg: Good signature" >&2; echo "[GNUPG:] GOODSIG 1 test" ;;
  *) cat >/dev/null; echo "[GNUPG:] SIG_CREATED D" >&2; printf -- '-----BEGIN PGP SIGNATURE-----\n\nx\n-----END PGP SIGNATURE-----\n' ;;
esac
FAKE
chmod +x "$tmp/gpg"
git -C "$dir" config gpg.format openpgp
git -C "$dir" config gpg.program "$tmp/gpg"
git -C "$dir" config log.showSignature true
base="$(git -C "$dir" rev-parse HEAD)"
git -C "$dir" commit -qS --allow-empty -m signed
report pass "$(range_result)" "range check passes on clean signed commits"
printf 'x\n' >"$dir/a.mov"
git -C "$dir" add -f a.mov
git -C "$dir" commit -qS -m leak
if git -C "$dir" log --format= -1 | grep -q "Good signature"; then got=pass; else got=fail; fi
report pass "$got" "(the test commit shows a signature)"
report fail "$(range_result)" "range check finds the first file of a signed commit"
git -C "$dir" rm -q a.mov
git -C "$dir" commit -qm "remove a.mov"
base="$(git -C "$dir" rev-parse HEAD)"
head -c 5242881 /dev/zero >"$dir/docs/大圖.png"
git -C "$dir" add -A
git -C "$dir" commit -qm big
git -C "$dir" rm -q "docs/大圖.png"
git -C "$dir" commit -qm "remove big"
report fail "$(range_result)" "range check finds a big file deleted later"
base=""
report fail "$(range_result)" "range check without a base fails"
base="no-such-commit"
report fail "$(range_result)" "range check fails on an unknown base"

exit "$failures"
