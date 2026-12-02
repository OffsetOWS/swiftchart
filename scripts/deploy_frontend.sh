#!/usr/bin/env bash
set -euo pipefail

REPOSITORY_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
EXPECTED_VERCEL_PROJECT_ID="prj_ISXZ98mUW2ymsbiBvIKfLIWNDeog"
FRONTEND_BASE="c510294c3e5abe35c3c4cfa9ca77720ba1371693"
TARGET="${1:-preview}"
cd "$REPOSITORY_ROOT"
case "$TARGET" in preview|production) ;; *) echo 'Use preview or production.' >&2; exit 1;; esac
if [ -n "$(git status --porcelain)" ]; then
  echo 'Refusing frontend deployment: the Git working tree is not clean.' >&2; exit 1
fi
RELEASE_SHA="$(git rev-parse HEAD)"
BRANCH_NAME="$(git branch --show-current)"
if [ "$BRANCH_NAME" != 'release/redesign' ] && [ "$BRANCH_NAME" != 'main' ]; then
  echo "Refusing frontend deployment from unexpected branch: $BRANCH_NAME" >&2; exit 1
fi
# Owner's narrow frontend-only approval is recorded in docs/frontend-redesign-release.md.
# Backend/payment releases retain the mandatory soak; this helper cannot ship them.
while IFS= read -r path; do
  case "$path" in frontend/*|scripts/deploy_frontend.sh|docs/frontend-redesign-release.md) ;;
    *) echo "Refusing the frontend-only exception: changed non-frontend path $path" >&2; exit 1;;
  esac
done < <(git diff --name-only "$FRONTEND_BASE" HEAD)
if [ "$TARGET" = production ]; then
  if [ "${APPROVED_FRONTEND_PRODUCTION_SHA:-}" != "$RELEASE_SHA" ] || [ -z "${2:-}" ]; then
    echo 'Production requires the owner’s ship-it approval for this SHA and the reviewed preview URL.' >&2; exit 1
  fi
fi

umask 077
PRIVATE_DEPLOY_DIR="$(mktemp -d)"
trap 'rm -rf "$PRIVATE_DEPLOY_DIR"' EXIT
npx vercel api "/v9/projects/$EXPECTED_VERCEL_PROJECT_ID" --scope offsetows-projects --raw > "$PRIVATE_DEPLOY_DIR/project.json"
node --input-type=module - "$PRIVATE_DEPLOY_DIR/project.json" "$EXPECTED_VERCEL_PROJECT_ID" <<'JS'
import {readFileSync} from 'node:fs';
const p=JSON.parse(readFileSync(process.argv[2]));
if(p.id!==process.argv[3] || !['all_except_custom_domains','all','preview'].includes(p.ssoProtection?.deploymentType)) throw new Error('Expected project with Vercel preview protection required.');
JS
export VITE_PAYMENTS_ENABLED=false VITE_FOREX_ENABLED=false VITE_DEV_AUTH_BYPASS=false VITE_API_BASE=''
if [ "$TARGET" = preview ]; then
  : "${SWIFTCHART_BACKEND_ORIGIN:?Load the unchanged live API origin from private configuration.}"
  : "${VITE_SUPABASE_URL:?Load the existing public Auth URL.}"
  : "${VITE_SUPABASE_ANON_KEY:?Load the existing public anon/publishable key.}"
  cd frontend
  npm test
  SWIFTCHART_RELEASE_SHA="$RELEASE_SHA" npm run build
  cd "$REPOSITORY_ROOT"
  npx vercel deploy --environment preview --yes --json --scope offsetows-projects \
    --project "$EXPECTED_VERCEL_PROJECT_ID" \
    --meta "releaseSha=$RELEASE_SHA" \
    --build-env "SWIFTCHART_RELEASE_SHA=$RELEASE_SHA" \
    --build-env "SWIFTCHART_BACKEND_ORIGIN=$SWIFTCHART_BACKEND_ORIGIN" \
    --build-env 'VITE_API_BASE=' --build-env 'VITE_PAYMENTS_ENABLED=false' \
    --build-env 'VITE_FOREX_ENABLED=false' --build-env 'VITE_DEV_AUTH_BYPASS=false' \
    --build-env "VITE_SUPABASE_URL=$VITE_SUPABASE_URL" \
    --build-env "VITE_SUPABASE_ANON_KEY=$VITE_SUPABASE_ANON_KEY" > "$PRIVATE_DEPLOY_DIR/deployment.json"
  node --input-type=module - "$PRIVATE_DEPLOY_DIR/deployment.json" <<'JS'
import {readFileSync} from 'node:fs';
const result=JSON.parse(readFileSync(process.argv[2]));
if(result.status!=='ok' || result.deployment?.readyState!=='READY' || !result.deployment?.url) throw new Error('Vercel did not return a ready preview.');
const value=result.deployment.url;
const url=new URL(value.startsWith('https://')?value:`https://${value}`);
if(url.protocol!=='https:' || !url.hostname.endsWith('.vercel.app')) throw new Error('Expected an HTTPS Vercel preview URL.');
console.log(JSON.stringify({environment:'preview',url:url.origin,id:result.deployment.id}));
JS
  exit 0
fi

# Promote the exact protected artifact reviewed on the owner's phone, without rebuilding.
DEPLOYMENT_URL="$2"
DEPLOYMENT_HOST="$(node --input-type=module -e '
  const url=new URL(process.argv[1]);
  if(url.protocol!=="https:" || !url.hostname.endsWith(".vercel.app") || url.username || url.password || url.search || url.hash || url.pathname!=="/") throw new Error("Expected a protected Vercel preview URL.");
  console.log(url.hostname);
' "$DEPLOYMENT_URL")"
npx vercel api "/v13/deployments/$DEPLOYMENT_HOST" --raw --scope offsetows-projects > "$PRIVATE_DEPLOY_DIR/reviewed.json"
node --input-type=module - "$PRIVATE_DEPLOY_DIR/reviewed.json" "$EXPECTED_VERCEL_PROJECT_ID" "$RELEASE_SHA" <<'JS'
import {readFileSync} from 'node:fs';
const d=JSON.parse(readFileSync(process.argv[2]));
if(d.projectId!==process.argv[3] || d.meta?.releaseSha!==process.argv[4] || d.readyState!=='READY') throw new Error('Reviewed preview does not match the approved project/SHA.');
JS
npx vercel promote "$DEPLOYMENT_URL" --yes --scope offsetows-projects
npx vercel alias set "$DEPLOYMENT_URL" swiftchart.xyz --scope offsetows-projects
PUBLIC_RELEASE="$(curl -fsS "https://swiftchart.xyz/release.json?release=$RELEASE_SHA")"
EXPECTED_RELEASE="{\"release\":\"$RELEASE_SHA\"}"
if [ "$PUBLIC_RELEASE" != "$EXPECTED_RELEASE" ]; then
  echo 'Frontend production release verification failed.' >&2; exit 1
fi
echo "Frontend release $RELEASE_SHA is live at https://swiftchart.xyz"
