import base from './config/vercel-base.json' with {type: 'json'};
import {withApi} from './config/vercel-policy.mjs';

// Direct HTTPS is the paid launch topology: Vercel is not an API proxy hop.
// Git integrations may inspect this with no build environment. The production
// build separately requires the HTTPS origin and authentication configuration.
const origin = process.env.SWIFTCHART_BACKEND_ORIGIN || process.env.API_ORIGIN;
export const config = withApi(base, origin, false, process.env.API_TRANSPORT || 'direct');
