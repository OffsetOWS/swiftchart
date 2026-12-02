# Production HTTPS API worksheet

The current approved hostname is `api.swiftchart.xyz`. This file replaces the old
server-specific worksheet; no previous VPS IP should be reused without checking
it against the intended Contabo server.

- DNS provider: Namecheap. Add **A**, host **api**, value **the verified Contabo
  public IPv4**, TTL **300 seconds** (or Automatic if Namecheap does not offer 300).
- Frontend calls `https://api.swiftchart.xyz` directly; Vercel does not proxy API traffic.
- `FRONTEND_ORIGINS=https://swiftchart.xyz`
- `APP_BASE_URL=https://swiftchart.xyz`
- Exclude `swiftchart.vercel.app`, preview URLs, wildcards and `www` unless the
  owner separately confirms that `www` serves the app itself.

The SSH alias currently has a previously used address. Confirm the server
identity/public IP before saving DNS. The address is deliberately not committed.
See [the Basic release runbook](basic-launch-readiness.md) for exact nginx,
Certbot renewal, loopback binding, firewall, CORS, Vercel and rollback commands.
DNS, server changes and deployment each require owner approval first.
