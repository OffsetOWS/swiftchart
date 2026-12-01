import base from './config/vercel-base.json' with {type:'json'};
import {withApi} from './config/vercel-policy.mjs';
// Static vercel.json cannot interpolate environment variables. Production
// refuses to build without an explicit HTTPS API domain. No raw-IP fallback.
export const config = withApi(base, process.env.API_ORIGIN, process.env.VERCEL_ENV === 'production');
