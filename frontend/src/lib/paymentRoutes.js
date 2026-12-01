export function paymentRoute(path, enabled) {
  const commerce = /^\/(?:admin\/payments?|payments?|pricing|billing|subscribe)(?:\/|$)/i.test(path)
    || /^\/app\/(?:upgrade|payments?|pricing|billing|subscribe)(?:\/|$)/i.test(path);
  const checkout = Boolean(enabled && path === "/app/upgrade");
  const paused = Boolean(!enabled && path === "/app/upgrade");
  const admin = Boolean(enabled && path === "/admin/payments");
  return { checkout, admin, paused, enabled: checkout || admin || paused, blocked: commerce && !checkout && !admin && !paused };
}
