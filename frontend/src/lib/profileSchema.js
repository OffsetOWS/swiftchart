const BASE_FIELDS = [
  "id", "email", "username", "avatar_url", "signup_date", "last_login", "subscription_status",
];
export const PROFILE_FIELDS = [...BASE_FIELDS, "subscription_started_at", "subscription_expires_at"].join(",");
const LEGACY_FIELDS = BASE_FIELDS.join(",");

function missingOptionalColumn(error) {
  return ["42703", "PGRST204"].includes(error?.code)
    && /subscription_(?:started|expires)_at/.test(String(error?.message || ""));
}

export async function readProfileRow(client, userId) {
  let fields = PROFILE_FIELDS;
  const read = () => client.from("profiles").select(fields).eq("id", userId).maybeSingle();
  let result = await read();
  if (missingOptionalColumn(result.error)) {
    fields = LEGACY_FIELDS;
    result = await read();
  }
  return { ...result, fields };
}
