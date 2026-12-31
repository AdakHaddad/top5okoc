#!/usr/bin/env bash
set -euo pipefail

git config user.name okoc-bot
git config user.email actions@users.noreply.github.com
base=$(git rev-parse HEAD)
git add -- review
if git diff --cached --quiet -- review; then
  echo "No review changes to publish."
  exit 0
fi

scratch=$(mktemp -d)
tree="$scratch/tree"
cleanup() {
  git worktree remove --force "$tree" 2>/dev/null || true
  rm -rf -- "$scratch"
}
trap cleanup EXIT
git diff --cached --name-only --diff-filter=ACM -z -- review > "$scratch/files"

for attempt in 1 2 3 4; do
  git fetch origin main
  git worktree add --detach "$tree" FETCH_HEAD
  copied=0
  while IFS= read -r -d '' file; do
    original=$(git rev-parse --verify "$base:$file" 2>/dev/null || true)
    latest=$(git -C "$tree" rev-parse --verify "HEAD:$file" 2>/dev/null || true)
    if [[ "$original" != "$latest" ]]; then
      echo "Keeping newer main version: $file"
      continue
    fi
    mkdir -p -- "$tree/$(dirname "$file")"
    cp -- "$file" "$tree/$file"
    git -C "$tree" add -- "$file"
    copied=$((copied + 1))
  done < "$scratch/files"
  if git -C "$tree" diff --cached --quiet; then
    echo "All review changes are already present or superseded on main."
    exit 0
  fi
  git -C "$tree" commit -m "new episodes to review"
  if git -C "$tree" push origin HEAD:main; then
    echo "Published $copied review files."
    exit 0
  fi
  git worktree remove --force "$tree"
  echo "Push failed; retrying against latest main ($attempt/4)."
  sleep "$attempt"
done
echo "Could not publish after four attempts."
exit 1
