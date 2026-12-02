// Keep authentication on the trusted app deployment that initiated it.
export function resolveAuthOrigin(currentOrigin, publicOrigin) {
  const current = new URL(currentOrigin);
  const canonical = new URL(publicOrigin).origin;
  const local = ["localhost", "127.0.0.1", "[::1]"].includes(current.hostname);
  const preview = current.protocol === "https:"
    && /^swiftchart-[a-z0-9-]+-offsetows-projects\.vercel\.app$/.test(current.hostname);
  return (local || preview || current.origin === canonical) && !current.username && !current.password
    ? current.origin
    : canonical;
}

export function safeReturnTo(value, fallback = "/app/home") {
  if (typeof value !== "string" || !value.startsWith("/") || value.startsWith("//")
    || value.includes("\\") || /[\u0000-\u001f\u007f]/.test(value)) return fallback;
  const url = new URL(value, "https://return-path.invalid");
  return url.origin === "https://return-path.invalid" ? `${url.pathname}${url.search}${url.hash}` : fallback;
}

export function buildAuthRedirectUrl(origin, returnTo, path = "/auth") {
  const url = new URL(path, origin);
  url.searchParams.set("returnTo", safeReturnTo(returnTo));
  return url.toString();
}
