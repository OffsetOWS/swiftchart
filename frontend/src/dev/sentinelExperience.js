// Isolated development-only preview for the complete Sentinel opportunity experience.
// Never imported into production builds (gated by import.meta.env.DEV in SentinelScreen).
import experienceFixture from "./sentinelExperienceFixture.json";

export const DEMO_LIFECYCLE_STATES = [
  { id: "developing", label: "Developing", short: "Awaiting retest" },
  { id: "ready", label: "Ready", short: "Executable LONG" },
  { id: "active", label: "Active", short: "Open · +1.1R" },
  { id: "take-profit", label: "Take-Profit", short: "TP2 hit · +2.9R" },
  { id: "stop-loss", label: "Stop-Loss", short: "Stopped · −1.0R" },
];

const VALID_STATES = new Set(DEMO_LIFECYCLE_STATES.map((item) => item.id));

export function normalizeDemoState(value) {
  const normalized = String(value || "").trim().toLowerCase();
  return VALID_STATES.has(normalized) ? normalized : "ready";
}

export function createExperiencePreview(requestedState = "ready") {
  const state = normalizeDemoState(requestedState);
  const featured = JSON.parse(JSON.stringify(experienceFixture.jup_variants[state]));
  const secondary = JSON.parse(JSON.stringify(experienceFixture.secondary_assets));

  // Build simulated Trade History ledger across all 5 states (strictly isolated DEMO data).
  const allLifecycleTrades = DEMO_LIFECYCLE_STATES.map(({ id, label }) => {
    const variant = experienceFixture.jup_variants[id];
    const paper = JSON.parse(JSON.stringify(variant.demo_lifecycle.paper_trade));
    return {
      state: id,
      stateLabel: label,
      headline: variant.demo_lifecycle.headline,
      paperTrade: paper,
      historyRecord: JSON.parse(JSON.stringify(variant.demo_lifecycle.history_record)),
    };
  });

  return {
    schema: experienceFixture.schema,
    demo: true,
    isolated: true,
    state,
    featured_mint: featured.mint,
    assets: [featured, ...secondary],
    all_lifecycle_trades: allLifecycleTrades,
    refreshing: false,
    error: null,
    updated_at: featured.updated_at,
  };
}
