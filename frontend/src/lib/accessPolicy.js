export function activePlan(plan, now = Date.now()) {
  return ['basic', 'pro'].includes(plan?.plan) && plan?.status === 'active'
    && Number.isFinite(Date.parse(plan.expires_at)) && Date.parse(plan.expires_at) > now;
}

export function requiresPaidScreen(path) {
  if (path === '/app/account' || path === '/app/upgrade' || path === '/admin/payments') return false;
  return path === '/app' || path === '/preview' || path === '/mobile-demo' || path.startsWith('/app/');
}
