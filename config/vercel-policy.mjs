import {isIP} from 'node:net';
export function apiOrigin(value, required = false) {
  if (!value) { if (required) throw new Error('API_ORIGIN is required for production'); return ''; }
  const url = new URL(value);
  if (url.protocol !== 'https:' || isIP(url.hostname.replace(/^\[|\]$/g,'')) || url.username || url.password || url.pathname !== '/' || url.search || url.hash) {
    throw new Error('API_ORIGIN must be an HTTPS domain origin without credentials, path, query or fragment');
  }
  return url.origin;
}
export function withApi(base, value, production = false, transport = 'rewrite') {
  if (!['rewrite','direct'].includes(transport)) throw new Error('API_TRANSPORT must be rewrite or direct');
  const origin = apiOrigin(value, production);
  return {...base, rewrites:[...(origin && transport === 'rewrite' ? [{source:'/api/(.*)',destination:origin+'/api/$1'},{source:'/health',destination:origin+'/health'}] : []),{source:'/(.*)',destination:'/index.html'}]};
}
