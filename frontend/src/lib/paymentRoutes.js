export function paymentRoute(path, enabled) {
  const commerce = /^\/(?:admin\/payments?|payments?|pricing|billing|subscribe)(?:\/|$)/i.test(path)
    || /^\/app\/(?:upgrade|payments?|pricing|billing|subscribe)(?:\/|$)/i.test(path);
  const checkout = Boolean(enabled && path === "/app/upgrade");
  const admin = Boolean(enabled && path === "/admin/payments");
  return { checkout, admin, enabled: checkout || admin, blocked: commerce && !checkout && !admin };
}
