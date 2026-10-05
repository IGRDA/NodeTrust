#!/usr/bin/env bash
# Ask the generator whether checked-in types still match contracts/schema, and reject
# any drift it finds. This is deliberately NOT a worktree-cleanliness check: `--check`
# below compares freshly-rendered bytes against what's literally on disk
# (nodetrust_contracts_codegen.generate._check_outputs reads output_path.read_bytes(),
# never git), so it reports real generator/schema drift whether or not the branch has
# unrelated uncommitted changes sitting in the generated directory. An earlier version
# of this script also required a clean `git status` on the generated directory before
# ever asking the generator anything — that made it permanently red on any branch with
# legitimate in-progress edits to generated files, which is exactly the "boiled frog"
# failure mode: a fitness test that no longer distinguishes "something eroded" from
# "someone is mid-edit," so it stops being a signal anyone trusts.
set -euo pipefail

script_directory=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
default_repository=$(cd -- "$script_directory/.." && pwd)
repository=${1:-$default_repository}
generated_directory="packages/contracts-codegen/generated"

generator="$repository/packages/contracts-codegen/src/nodetrust_contracts_codegen/generate.py"
if [[ ! -f "$generator" ]]; then
  echo "generated_drift: canonical type generator is missing: $generator" >&2
  exit 1
fi

if ! command -v uv >/dev/null 2>&1; then
  echo "generated_drift: pinned uv runner is required" >&2
  exit 1
fi

# A content hash, not `git status`, decides whether `--check` mutated anything: git
# status at one point in time cannot tell "already dirty before we ran" apart from
# "became dirty because of us", and this script must work correctly on an
# already-dirty worktree (see header comment).
_hash_generated() {
  find "$repository/$generated_directory" -type f -print0 \
    | sort -z \
    | xargs -0 shasum -a 256 \
    | shasum -a 256 \
    | cut -d' ' -f1
}

before_hash=$(_hash_generated)

generator_status=0
(
  cd -- "$repository"
  uv run --frozen --package nodetrust-contracts-codegen python "$generator" --check
) || generator_status=$?

after_hash=$(_hash_generated)
if [[ "$before_hash" != "$after_hash" ]]; then
  echo "generated_drift: check mode mutated generated artifacts" >&2
  exit 1
fi

if ((generator_status != 0)); then
  exit "$generator_status"
fi

echo "generated_drift passed"
