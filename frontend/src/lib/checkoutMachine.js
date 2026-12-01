export const PENDING_RETRY_MS = 10_000;
export const MONTHLY_PLANS = ["basic_monthly", "pro_monthly"];

export function formatUsdc6(value) {
  const match = String(value ?? "").match(/^(\d+)(?:\.(\d{1,6}))?$/);
  if (!match) throw new Error("The quote amount is invalid. Request a new quote.");
  return `${BigInt(match[1])}.${(match[2] || "").padEnd(6, "0")}`;
}

export function quoteRemaining(quote, now = Date.now()) {
  return Math.max(0, Math.ceil((Date.parse(quote?.expires_at) - now) / 1000)) || 0;
}

export function canPayQuote(quote, now = Date.now()) {
  return quote?.status === "open" && quoteRemaining(quote, now) > 0;
}

function checkedQuote(quote, plan) {
  if (!quote?.id || quote.plan !== plan || !/^0x[0-9a-f]{40}$/i.test(quote.wallet_address || "")
    || quote.network !== "Base" || quote.token !== "USDC" || !Number.isFinite(Date.parse(quote.expires_at))) {
    throw new Error("The payment quote is incomplete. Request a new quote before paying.");
  }
  const amount = formatUsdc6(quote.quoted_amount);
  const micros = BigInt(amount.replace(".", ""));
  const base = plan === "pro_monthly" ? 19_990_000n : 9_990_000n;
  if (micros <= base || micros >= base + 10_000n) throw new Error("The payment quote amount is invalid.");
  return { ...quote, quoted_amount: amount };
}

export function createCheckoutMachine({ createIntent, submitPayment, getPlan, initialPlan = null,
  storage, storageKey = "swiftchart.checkout", clock = { now: Date.now, setTimeout, clearTimeout } }) {
  const listeners = new Set();
  let generation = 0;
  let alive = true;
  let retryTimer = null;
  let busy = false;
  let state = { phase: "select", selectedPlan: MONTHLY_PLANS.includes(initialPlan) ? initialPlan : "basic_monthly",
    quote: null, txHash: "", result: null, access: null, error: "", retryAt: null, now: clock.now() };

  try {
    const saved = JSON.parse(storage?.getItem(storageKey) || "null");
    if (saved?.quote && MONTHLY_PLANS.includes(saved.selectedPlan)) {
      const quote = checkedQuote(saved.quote, saved.selectedPlan);
      const submitted = /^0x[0-9a-f]{64}$/.test(saved.txHash || "");
      if (submitted || !initialPlan || initialPlan === saved.selectedPlan) {
        state = { ...state, selectedPlan: saved.selectedPlan, quote, txHash: submitted ? saved.txHash : "",
          phase: submitted ? "pending" : quote.status === "cancelled" ? "cancelled" : canPayQuote(quote, clock.now()) ? "quote" : "expired" };
      }
    }
  } catch { /* Invalid local state is discarded; the backend remains authoritative. */ }

  function stopRetry() {
    if (retryTimer !== null) clock.clearTimeout(retryTimer);
    retryTimer = null;
  }
  function update(patch) {
    if (!alive) return;
    state = { ...state, ...patch, now: clock.now() };
    try {
      if (state.quote && !["active", "recorded", "verified", "needs_review", "rejected"].includes(state.phase)) {
        storage?.setItem(storageKey, JSON.stringify({ selectedPlan: state.selectedPlan, quote: state.quote, txHash: state.txHash }));
      } else storage?.removeItem(storageKey);
    } catch {
      state = { ...state, persistenceWarning: "Keep your transaction hash: this browser could not save your checkout." };
    }
    listeners.forEach((listener) => listener());
  }
  function schedule(task, delay = PENDING_RETRY_MS) {
    stopRetry();
    update({ retryAt: clock.now() + delay });
    retryTimer = clock.setTimeout(() => { retryTimer = null; return task(); }, delay);
  }
  async function syncPlan(version) {
    try {
      const access = await getPlan();
      if (!alive || version !== generation) return;
      const active = access.status === "active" && Date.parse(access.expires_at) > clock.now();
      update({ phase: active ? "active" : "verified", access, error: "", retryAt: null });
    } catch (error) {
      if (!alive || version !== generation) return;
      update({ phase: "syncing", error: error.message || "Payment verified. Plan details are temporarily unavailable." });
      schedule(() => syncPlan(version));
    }
  }
  async function submit(hash = state.txHash) {
    if (busy || !state.quote) return;
    const txHash = String(hash || "").trim().toLowerCase();
    if (!/^0x[0-9a-f]{64}$/.test(txHash)) {
      update({ error: "Enter a valid Base transaction hash (0x followed by 64 hex characters)." });
      return;
    }
    busy = true;
    stopRetry();
    const version = generation;
    update({ phase: "verifying", txHash, error: "", retryAt: null });
    try {
      const result = await submitPayment({ txHash, plan: state.selectedPlan });
      if (!alive || version !== generation) return;
      update({ result });
      if (result.status === "pending") {
        update({ phase: "pending", error: "" });
        schedule(() => submit(txHash));
      } else if (result.status === "verified") {
        if (!result.id) update({ phase: "recorded", error: "This transaction was recorded for another payment beneficiary. Contact support if you need help." });
        else {
          update({ phase: "syncing" });
          await syncPlan(version);
        }
      } else if (["needs_review", "rejected"].includes(result.status)) {
        update({ phase: result.status, error: result.rejection_reason || "Support will check this payment.", retryAt: null });
      } else throw new Error("The server returned an unknown payment status. Retry the same hash.");
    } catch (error) {
      if (!alive || version !== generation) return;
      if ([401, 403, 422].includes(error.status)) update({ phase: "submission_error", error: error.message, retryAt: null });
      else {
        update({ phase: "pending", error: error.message || "Could not check the transaction. We will retry this hash." });
        const retrySeconds = Number(error.retryAfter);
        schedule(() => submit(txHash), Number.isFinite(retrySeconds) ? Math.max(PENDING_RETRY_MS, Math.min(3600, retrySeconds) * 1000) : PENDING_RETRY_MS);
      }
    } finally { if (version === generation) busy = false; }
  }
  return {
    getSnapshot: () => state,
    subscribe: (listener) => { listeners.add(listener); return () => listeners.delete(listener); },
    start() { alive = true; if (["pending", "verifying", "syncing"].includes(state.phase)) schedule(() => submit()); },
    dispose() { alive = false; generation += 1; busy = false; stopRetry(); },
    tick() {
      const phase = ["quote", "expired", "cancelled"].includes(state.phase)
        ? state.quote?.status === "cancelled" ? "cancelled" : canPayQuote(state.quote, clock.now()) ? "quote" : "expired" : state.phase;
      update({ phase });
    },
    selectPlan(plan) {
      if (!MONTHLY_PLANS.includes(plan) || busy || state.quote || state.phase === "quoting") return;
      update({ selectedPlan: plan, phase: "select", error: "" });
    },
    async quote(plan = state.selectedPlan) {
      if (!MONTHLY_PLANS.includes(plan) || busy || ["quoting", "pending", "verifying", "syncing"].includes(state.phase)) return;
      generation += 1;
      const version = generation;
      stopRetry();
      update({ phase: "quoting", selectedPlan: plan, quote: null, txHash: "", error: "", result: null, access: null, retryAt: null });
      try {
        const quote = checkedQuote(await createIntent(plan), plan);
        if (!alive || version !== generation) return;
        update({ quote, phase: quote.status === "cancelled" ? "cancelled" : canPayQuote(quote, clock.now()) ? "quote" : "expired" });
      } catch (error) {
        if (!alive || version !== generation) return;
        update({ phase: error.status === 409 && /you.re on pro/i.test(error.message) ? "pro_conflict" : "quote_error", error: error.message || "Could not reserve a quote. Try again." });
      }
    },
    submit,
  };
}

export function reviewCandidates(payment) {
  return [...new Set([...(payment.claimants || []).map((claim) => claim.user_id),
    ...(payment.closest_intents || []).map((intent) => intent.owner)].filter(Boolean))];
}

export function validateReview(payment, { status, beneficiary = "", reviewNote = "", rejectionReason = "" }) {
  if (status === "approved") {
    if (!beneficiary || !reviewCandidates(payment).includes(beneficiary)) return "Choose a beneficiary from the claimants or nearby intent owners.";
    if (!reviewNote.trim()) return "Add a review note explaining your approval.";
  } else if (status === "rejected") {
    if (!rejectionReason.trim()) return "Add a reason for rejecting this payment.";
  } else return "Choose approve or reject.";
  if (reviewNote.length > 2000 || rejectionReason.length > 2000) return "Keep review notes and reasons under 2,000 characters.";
  return "";
}


export function paymentUri(quote) {
  if (!/^0x[0-9a-f]{40}$/i.test(quote?.wallet_address || "")) throw new Error("Invalid receiving wallet.");
  const micros = BigInt(formatUsdc6(quote.quoted_amount).replace(".", ""));
  return `ethereum:0x833589fcd6edb6e08f4c7c32d4f71b54bda02913@8453/transfer?address=${quote.wallet_address}&uint256=${micros}`;
}

export function supportUrl(value) {
  const url = String(value || "").trim();
  return /^(https:\/\/|mailto:)/i.test(url) ? url : "";
}

export function reviewIdentity(payment, userId) {
  const claim = payment.claimants?.find((item) => item.user_id === userId);
  const intent = payment.closest_intents?.find((item) => item.owner === userId);
  return [claim?.username || intent?.owner_username, claim?.email || intent?.owner_email].filter(Boolean).join(" · ") || "Profile unavailable";
}
