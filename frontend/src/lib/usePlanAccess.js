import { useCallback, useEffect, useState } from 'react';
import { getMyPlanApi } from './api.js';
import { activePlan } from './accessPolicy.js';

export default function usePlanAccess(auth) {
  const token = auth.session?.access_token;
  const [result, setResult] = useState({ token: null, plan: null, error: '', loading: true });
  const [version, setVersion] = useState(0);
  const [now, setNow] = useState(Date.now());
  const refresh = useCallback(() => setVersion(value => value + 1), []);
  useEffect(() => {
    let live = true;
    if (!token) { setResult({ token: null, plan: null, error: '', loading: false }); return; }
    setResult(current => current.token === token && current.plan
      ? { ...current, error: '', loading: false } : { token, plan: null, error: '', loading: true });
    getMyPlanApi(token).then(plan => {
      if (live) { setNow(Date.now()); setResult({ token, plan, error: '', loading: false }); }
    }).catch(error => {
      if (live) setResult({ token, plan: null, error: error.message || 'Access could not be checked.', loading: false });
    });
    return () => { live = false; };
  }, [token, version]);
  useEffect(() => {
    const focus = () => { setNow(Date.now()); refresh(); };
    window.addEventListener('focus', focus);
    window.addEventListener('swiftchart:access-changed', refresh);
    const timer = window.setInterval(refresh, 60_000);
    return () => { window.removeEventListener('focus', focus); window.removeEventListener('swiftchart:access-changed', refresh); window.clearInterval(timer); };
  }, [refresh]);
  useEffect(() => {
    if (!result.plan?.expires_at) return;
    const remaining = Date.parse(result.plan.expires_at) - Date.now();
    const timer = window.setTimeout(() => setNow(Date.now()), Math.max(0, Math.min(remaining, 2_147_483_647)));
    return () => window.clearTimeout(timer);
  }, [result.plan]);
  return { ...result, loading: Boolean(token && (result.token !== token || result.loading)),
    active: result.token === token && activePlan(result.plan, now), refresh };
}
