import {readFileSync} from 'node:fs';
import {withApi} from './config/vercel-policy.mjs';
// Static vercel.json cannot interpolate environment variables. Production
// refuses to build without an explicit HTTPS API domain. No raw-IP fallback.
const base = JSON.parse(readFileSync(new URL('./config/vercel-base.json',import.meta.url),'utf8'));
export const config = withApi(base, process.env.API_ORIGIN, process.env.VERCEL_ENV === 'production');
