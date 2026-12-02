import assert from "node:assert/strict";
import test from "node:test";
import { resolveAuthOrigin, safeReturnTo, buildAuthRedirectUrl } from "./authRedirects.js";

const production = "https://swiftchart.xyz";
const preview = "https://swiftchart-review123-offsetows-projects.vercel.app";

test("authentication stays on the initiating trusted preview or local app", () => {
  for (const origin of [preview, "https://swiftchart-git-release-redesign-offsetows-projects.vercel.app", "http://127.0.0.1:5282", "http://localhost:5173", production]) {
    assert.equal(resolveAuthOrigin(origin, production), origin);
  }
});

test("unknown origins cannot become authentication destinations", () => {
  for (const origin of ["https://untrusted.vercel.app", "https://swiftchart-review123-another-team.vercel.app", "https://swiftchart-review123-offsetows-projects.vercel.app.example.org", "http://swiftchart-review123-offsetows-projects.vercel.app", "https://someone@swiftchart-review123-offsetows-projects.vercel.app"]) {
    assert.equal(resolveAuthOrigin(origin, production), production);
  }
});

test("OAuth and recovery callbacks preserve the app path on the preview", () => {
  const path = "/app/history?market=crypto";
  for (const route of ["/auth", "/reset-password"]) {
    const url = new URL(buildAuthRedirectUrl(preview, path, route));
    assert.equal(url.origin, preview);
    assert.equal(url.pathname, route);
    assert.equal(url.searchParams.get("returnTo"), path);
  }
});

test("return paths reject external, backslash and control-character redirects", () => {
  for (const path of [null, "https://other.example", "//other.example", "/\\other.example", "/\n/other.example", "javascript:alert(1)"]) assert.equal(safeReturnTo(path), "/app/home");
  assert.equal(safeReturnTo("/app/account?view=settings#theme"), "/app/account?view=settings#theme");
  assert.equal(new URL(buildAuthRedirectUrl(preview, "//other.example")).searchParams.get("returnTo"), "/app/home");
});
