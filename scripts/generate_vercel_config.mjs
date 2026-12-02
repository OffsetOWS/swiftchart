// Run before an explicit staging/approved-production CLI deployment, never at build time.
import base from '../config/vercel-base.json' with {type:'json'};
import {withApi} from '../config/vercel-policy.mjs';
import {writeFileSync} from 'node:fs';
import {resolve} from 'node:path';
const output=resolve(process.argv[2]||'vercel.json');
const config=withApi(base,process.env.SWIFTCHART_BACKEND_ORIGIN || process.env.API_ORIGIN,true,process.env.API_TRANSPORT||'direct');
writeFileSync(output,JSON.stringify(config,null,2)+'\n');
console.log(`HTTPS API routing configuration written: ${output}`);
