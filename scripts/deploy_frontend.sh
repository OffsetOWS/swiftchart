#!/usr/bin/env bash
set -euo pipefail

REPOSITORY_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
EXPECTED_VERCEL_PROJECT_ID="prj_ISXZ98mUW2ymsbiBvIKfLIWNDeog"

cd "$REPOSITORY_ROOT"

if [ -n "$(git status --porcelain)" ]; then
  echo "Refusing frontend deployment: the Git working tree is not clean." >&2
  exit 1
fi

RELEASE_SHA="$(git rev-parse HEAD)"
BRANCH_NAME="$(git branch --show-current)"
if [ "$BRANCH_NAME" != "main" ] && [ "$BRANCH_NAME" != "launch/paid-plans" ] && [[ "$BRANCH_NAME" != codex/paid-* ]]; then
  echo "Refusing frontend deployment from unexpected branch: $BRANCH_NAME" >&2
  exit 1
fi

# No Vercel action before explicit approval of this exact release and fresh soak.
if [ "${APPROVED_RELEASE_SHA:-}" != "$RELEASE_SHA" ] || [ -z "${RELEASE_SOAK_REPORT:-}" ]; then
  echo "Explicit approval of RELEASE_SHA and RELEASE_SOAK_REPORT are required." >&2
  exit 1
fi
python3 - "$RELEASE_SOAK_REPORT" "$RELEASE_SHA" <<'PY'
import json, sys
from pathlib import Path
from scripts.crypto_soak_gate import source_identity, validate
sha, fingerprint = source_identity(Path.cwd())
if sha != sys.argv[2]:
    raise ValueError('Release changed before deployment')
validate(json.loads(Path(sys.argv[1]).read_text()), sha, fingerprint)
PY

npx vercel link --yes --scope offsetows-projects --project swiftchart
LINKED_PROJECT_ID="$(node -e 'console.log(require("./.vercel/project.json").projectId)')"
if [ "$LINKED_PROJECT_ID" != "$EXPECTED_VERCEL_PROJECT_ID" ]; then
  echo "Refusing frontend deployment: Vercel is linked to $LINKED_PROJECT_ID." >&2
  exit 1
fi

cd frontend
npm test
VERCEL_ENV=production SWIFTCHART_RELEASE_SHA="$RELEASE_SHA" npm run build
cd "$REPOSITORY_ROOT"

DEPLOYMENT_JSON="$(npx vercel --prod --yes --json --scope offsetows-projects \
  --build-env "SWIFTCHART_RELEASE_SHA=$RELEASE_SHA")"
echo "$DEPLOYMENT_JSON"
DEPLOYMENT_URL="$(node -e '
  const result = JSON.parse(process.argv[1]);
  if (result.status !== "ok" || result.deployment?.readyState !== "READY" || !result.deployment?.url) {
    throw new Error("Vercel did not return a ready production deployment URL.");
  }
  console.log(result.deployment.url);
' "$DEPLOYMENT_JSON")"

# The custom domain is a deployment alias, so move it explicitly after the
# canonical project production alias has advanced.
npx vercel alias set \
  "$DEPLOYMENT_URL" \
  swiftchart.xyz \
  --scope offsetows-projects

PUBLIC_RELEASE="$(curl -fsS "https://swiftchart.xyz/release.json?release=$RELEASE_SHA")"
EXPECTED_RELEASE="{\"release\":\"$RELEASE_SHA\"}"
if [ "$PUBLIC_RELEASE" != "$EXPECTED_RELEASE" ]; then
  echo "Frontend deployment verification failed: expected $EXPECTED_RELEASE, received $PUBLIC_RELEASE." >&2
  exit 1
fi

echo "Frontend release deployed from $RELEASE_SHA"
