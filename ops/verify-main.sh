#!/bin/sh
# Run only for a reviewed local commit. Never execute an arbitrary remote tip.
set -eu
cd "$(dirname "$0")/.."
export GIT_TERMINAL_PROMPT=0
remote=https://github.com/hexera-org/hexera-cad-gen.git
expected=$(git rev-parse --verify HEAD)
test -z "$(git status --porcelain)" || { echo 'Dirty checkout' >&2; exit 1; }
check_remote() {
    refs=$(git ls-remote "$remote" HEAD refs/heads/main)
    for ref in HEAD refs/heads/main; do
        actual=$(printf '%s\n' "$refs" | awk -v ref="$ref" '$2 == ref {print $1}')
        test "$actual" = "$expected" || { echo "Mismatch: $ref $actual vs $expected" >&2; exit 1; }
    done
}
check_remote
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
git clone --quiet --depth 1 --single-branch --branch main "$remote" "$work/repo"
(
    cd "$work/repo"
    test "$(git rev-parse HEAD)" = "$expected"
    test -x ./data-gen && test -x ./ops/ci.sh && test -f ./data_gen/__init__.py || exit 1
    ./ops/ci.sh
    ./data-gen cad-session --help >/dev/null
    ./data-gen cad-benchmark freeze --help >/dev/null
    ./data-gen cad-benchmark run --help >/dev/null
    test -z "$(git status --porcelain)"
)
check_remote
echo "Verified clean clone and CI: $expected"