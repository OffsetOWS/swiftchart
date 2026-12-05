import assert from "node:assert/strict";
import test from "node:test";
import { PROFILE_FIELDS, readProfileRow } from "./profileSchema.js";

function provider(responses) {
  const queries = [];
  return { queries, from(table) {
    assert.equal(table, "profiles");
    return { select(fields) { return { eq(key, value) {
      assert.equal(key, "id"); assert.equal(value, "owner-id"); queries.push(fields);
      return { maybeSingle: async () => responses.shift() };
    } }; } };
  } };
}

test("modern profile schema retains actual subscription dates and status", async () => {
  const data = { id: "owner-id", subscription_status: "active", subscription_expires_at: "2027-01-01" };
  const client = provider([{ data, error: null }]);
  const result = await readProfileRow(client, "owner-id");
  assert.deepEqual(result.data, data);
  assert.deepEqual(client.queries, [PROFILE_FIELDS]);
});

test("legacy production schema preserves paid status without inventing expiry", async () => {
  const data = { id: "owner-id", subscription_status: "premium" };
  const client = provider([
    { data: null, error: { code: "42703", message: "column profiles.subscription_started_at does not exist" } },
    { data, error: null },
  ]);
  const result = await readProfileRow(client, "owner-id");
  assert.deepEqual(result.data, data);
  assert.equal(client.queries.length, 2);
  assert.doesNotMatch(result.fields, /subscription_(started|expires)_at/);
  assert.equal(result.data.subscription_expires_at, undefined);
});

test("missing optional fields in the schema cache permit one legacy retry", async () => {
  const client = provider([
    { error: { code: "PGRST204", message: "Could not find subscription_expires_at in schema cache" } },
    { data: null, error: null },
  ]);
  const result = await readProfileRow(client, "owner-id");
  assert.equal(result.data, null);
  assert.equal(client.queries.length, 2);
});

test("permission, network and unrelated schema errors remain failures", async () => {
  for (const error of [
    { code: "42501", message: "permission denied" },
    { code: "42703", message: "column profiles.username does not exist" },
    { code: "503", message: "provider unavailable" },
  ]) {
    const client = provider([{ data: null, error }]);
    const result = await readProfileRow(client, "owner-id");
    assert.deepEqual(result.error, error);
    assert.equal(client.queries.length, 1);
  }
});
