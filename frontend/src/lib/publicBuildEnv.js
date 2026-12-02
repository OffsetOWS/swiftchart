import { isIP } from "node:net";
import { apiOrigin } from '../../../config/vercel-policy.mjs';

export function validatePublicBuildEnv(env) {
  const production = env.VERCEL_ENV === "production";
  const backend = apiOrigin(env.SWIFTCHART_BACKEND_ORIGIN || env.API_ORIGIN, production);
  if (env.SWIFTCHART_BACKEND_ORIGIN && env.API_ORIGIN && apiOrigin(env.API_ORIGIN) !== backend) {
    throw new Error('API_ORIGIN and SWIFTCHART_BACKEND_ORIGIN must agree.');
  }
  const url = env.VITE_SUPABASE_URL || "";
  const key = env.VITE_SUPABASE_ANON_KEY || "";
  if (env.VERCEL_ENV === "production" && (!url || !key)) {
    throw new Error("Production public authentication configuration is missing.");
  }
  for (const value of [url, env.VITE_PUBLIC_SITE_URL, env.VITE_API_BASE].filter(Boolean)) {
    const parsed = new URL(value);
    if (!['http:', 'https:'].includes(parsed.protocol) || parsed.username || parsed.password || parsed.search || parsed.hash || isIP(parsed.hostname.replace(/^\[|\]$/g, ""))) {
      throw new Error("Public build URLs must not contain credentials, query data or IP addresses.");
    }
  }
  if (production) {
    if ((env.API_TRANSPORT || 'direct') !== 'direct' || apiOrigin(env.VITE_API_BASE, true) !== backend) {
      throw new Error('Production requires VITE_API_BASE matching the direct HTTPS backend origin.');
    }
    if (env.VITE_DEV_AUTH_BYPASS === 'true') throw new Error('Production authentication bypass is forbidden.');
    if (String(env.VITE_PRO_PLAN_ENABLED || '').trim().toLowerCase() === 'true') throw new Error('Pro is excluded from this Basic-only launch.');
  }
  if (key && !key.startsWith("sb_publishable_")) {
    let claims;
    try {
      const parts = key.split(".");
      if (parts.length !== 3) throw new Error();
      claims = JSON.parse(Buffer.from(parts[1], "base64url").toString("utf8"));
    } catch {
      throw new Error("The frontend key must be a publishable or legacy anon key.");
    }
    if (claims.role !== "anon") throw new Error("An elevated key cannot be included in frontend assets.");
  }
  return { authenticationConfigured: Boolean(url && key), api: env.VITE_API_BASE ? 'direct' : 'same-origin' };
}
