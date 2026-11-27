#!/usr/bin/env bash
# 🧪 T4.5: make a throwaway sample project for the owner's first real `projectfence run`.
# Usage: tests/sandbox/sample-project.sh   (prints the folder; remove it afterwards)
set -euo pipefail
DIR="$(mktemp -d /tmp/pf-sample.XXXXXX)"
cd "$DIR"
git init -q -b main
git config user.name "Sample"; git config user.email "sample@example.invalid"
cat > README.md <<'TXT'
# Sample shop
A tiny project for trying ProjectFence.
TXT
mkdir -p src docs
cat > src/app.py <<'TXT'
def total(prices):
    return sum(prices)
TXT
echo "Read me, do not change me." > docs/policy.md
echo "FAKE_API_TOKEN=obviously-fake-0000" > .env      # gitignored: never a candidate, not copied
echo ".env" > .gitignore
mkdir -p secrets
echo "obviously-fake-key-0000" > secrets/api.key      # tracked, excluded by policy: "excluded 1 file"
git add README.md src docs .gitignore secrets
git commit -q -m "sample"
echo "$DIR"
