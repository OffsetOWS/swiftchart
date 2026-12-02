export const PAYMENTS_ENABLED =
  String(import.meta.env.VITE_PAYMENTS_ENABLED || "").trim().toLowerCase() === "true";

// Launch is Basic only. Set VITE_PRO_PLAN_ENABLED=true (and PRO_PLAN_ENABLED on the API) to sell Pro.
export const PRO_PLAN_ENABLED =
  String(import.meta.env.VITE_PRO_PLAN_ENABLED || "").trim().toLowerCase() === "true";

export const PAYMENTS_COMING_SOON_MESSAGE = "SwiftChart Pro payments are coming soon.";
