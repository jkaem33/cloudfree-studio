#!/usr/bin/env bash
# Stops the release unless the tag on GitHub still names the checked commit and this commit is on main.
# Usage: check_tag.sh TAG COMMIT   (in a checkout with the remote "origin" and the full history)
set -euo pipefail
tag="$1"
checked="$(git rev-parse --verify "$2^{commit}")"

git fetch --quiet --no-tags --force origin "refs/tags/$tag:refs/checked/tag" "refs/heads/main:refs/checked/main"
now="$(git rev-parse --verify "refs/checked/tag^{commit}")"
if [ "$now" != "$checked" ]; then
  echo "::error::$tag names $now now, but $checked was checked and built"
  exit 1
fi
if ! git merge-base --is-ancestor "$checked" refs/checked/main; then
  echo "::error::$checked is not on main"
  exit 1
fi
echo "$tag is $checked and on main"
