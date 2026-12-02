import {
  listMyPaymentsApi,
  listPendingPaymentsApi,
  paymentAdminAccessApi,
  reviewPaymentApi,
  submitPaymentApi,
  createPaymentIntentApi,
  getMyPlanApi,
  createTelegramLinkApi,
  unlinkTelegramApi,
} from "./api.js";
import { PAYMENTS_COMING_SOON_MESSAGE, PAYMENTS_ENABLED, PRO_PLAN_ENABLED } from "./featureFlags.js";

const BASE_PAYMENT = Object.freeze({
  network: "Base",
  token: "USDC",
});

export const PAYMENT_PLANS = Object.freeze({
  basic_monthly: Object.freeze({
    ...BASE_PAYMENT,
    amount: 9.99,
    plan: "basic_monthly",
    label: "Basic",
    price: "$9.99 USDC",
    features: ["Telegram signals", "Take-profit alerts", "Web app access"],
  }),
  pro_monthly: Object.freeze({
    ...BASE_PAYMENT,
    amount: 19.99,
    plan: "pro_monthly",
    label: "Pro",
    price: "$19.99 USDC",
    features: ["Everything in Basic", "Agent Swift", "New features as they arrive"],
  }),
});

// Plans offered on the checkout page. Pro stays hidden until it launches.
export const VISIBLE_PAYMENT_PLANS = Object.freeze(
  Object.fromEntries(Object.entries(PAYMENT_PLANS).filter(([key]) => PRO_PLAN_ENABLED || key !== "pro_monthly")),
);

function requireAccessToken(accessToken) {
  if (!accessToken) throw new Error("Sign in to continue.");
}

function normalizeSubmission(row) {
  return {
    ...row,
    tx_hash: row.transaction_hash || row.tx_hash,
    amount: Number(row.expected_amount ?? row.amount),
    plan_requested: row.plan || row.plan_requested,
    created_at: row.submitted_at || row.created_at,
  };
}

export async function submitPayment({
  txHash,
  plan = "basic_monthly",
  accessToken,
  senderWallet = null,
}) {
  if (!PAYMENTS_ENABLED) throw new Error(PAYMENTS_COMING_SOON_MESSAGE);
  requireAccessToken(accessToken);
  const payment = PAYMENT_PLANS[plan];
  if (!payment) throw new Error("Unsupported payment plan.");
  const normalizedHash = String(txHash || "").trim().toLowerCase();
  if (!normalizedHash) throw new Error("Transaction hash is required.");
  if (!/^0x[0-9a-f]{64}$/.test(normalizedHash)) {
    throw new Error("Enter a valid Base transaction hash.");
  }

  const data = await submitPaymentApi({
    plan: payment.plan,
    transaction_hash: normalizedHash,
    sender_wallet: senderWallet,
  }, accessToken);
  return normalizeSubmission(data);
}

export async function reservePaymentIntent(plan, accessToken) {
  if (!PAYMENTS_ENABLED) throw new Error(PAYMENTS_COMING_SOON_MESSAGE);
  requireAccessToken(accessToken);
  if (!PAYMENT_PLANS[plan]) throw new Error("Unsupported payment plan.");
  return createPaymentIntentApi(plan, accessToken);
}

export async function getPaymentPlan(accessToken) {
  if (!PAYMENTS_ENABLED) return null;
  requireAccessToken(accessToken);
  return getMyPlanApi(accessToken);
}

export async function listMyPaymentSubmissions(accessToken) {
  if (!PAYMENTS_ENABLED) return [];
  requireAccessToken(accessToken);
  const data = await listMyPaymentsApi(accessToken);
  return (data || []).map(normalizeSubmission);
}

export async function isPaymentAdmin(accessToken) {
  if (!PAYMENTS_ENABLED) return false;
  requireAccessToken(accessToken);
  const data = await paymentAdminAccessApi(accessToken);
  return Boolean(data?.is_admin);
}

export async function listPendingPayments(accessToken) {
  if (!PAYMENTS_ENABLED) return [];
  requireAccessToken(accessToken);
  const data = await listPendingPaymentsApi(accessToken);
  return (data || []).map(normalizeSubmission);
}

export async function reviewPaymentSubmission(
  submissionId,
  status,
  accessToken,
  { rejectionReason = null, reviewNote = null, beneficiary = null } = {},
) {
  if (!PAYMENTS_ENABLED) throw new Error(PAYMENTS_COMING_SOON_MESSAGE);
  requireAccessToken(accessToken);
  const data = await reviewPaymentApi(submissionId, {
    status,
    rejection_reason: rejectionReason,
    review_note: reviewNote,
    beneficiary,
  }, accessToken);
  return normalizeSubmission(data);
}


export async function createTelegramLink(accessToken) {
  if (!PAYMENTS_ENABLED) throw new Error(PAYMENTS_COMING_SOON_MESSAGE);
  requireAccessToken(accessToken);
  return createTelegramLinkApi(accessToken);
}

export async function unlinkTelegram(accessToken) {
  if (!PAYMENTS_ENABLED) throw new Error(PAYMENTS_COMING_SOON_MESSAGE);
  requireAccessToken(accessToken);
  return unlinkTelegramApi(accessToken);
}
