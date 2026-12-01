import { useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { Check, CircleCheck, Clock3, Copy, ExternalLink, LoaderCircle, ShieldCheck } from "lucide-react";
import { QRCodeSVG } from "qrcode.react";
import { useAuth } from "../lib/AuthContext.jsx";
import { getPaymentPlan, PAYMENT_PLANS, reservePaymentIntent, submitPayment } from "../lib/payments.js";
import { canPayQuote, createCheckoutMachine, quoteRemaining, paymentUri, supportUrl } from "../lib/checkoutMachine.js";
import PaymentLayout, { paymentDate } from "../components/PaymentLayout.jsx";

function CopyValue({ value, label, disabled = false, onCheck }) {
  const [feedback, setFeedback] = useState("");
  useEffect(() => {
    if (feedback !== "Copied") return undefined;
    const timer = window.setTimeout(() => setFeedback(""), 1800);
    return () => window.clearTimeout(timer);
  }, [feedback]);
  return <div className="payment-copy-control">
    <button className="payment-button payment-button-small" type="button" disabled={disabled} aria-label={`Copy ${label}`} onClick={async () => {
      if (onCheck && !onCheck()) return;
      try { await navigator.clipboard.writeText(value); setFeedback("Copied"); }
      catch { setFeedback("Copy failed. Select and copy the value."); }
    }}><Copy size={15} /> {feedback === "Copied" ? "Copied" : "Copy"}</button>
    <span className={feedback === "Copied" ? "sr-only" : "payment-copy-feedback"} role="status">{feedback}</span>
  </div>;
}

function PlanPicker({ state, machine }) {
  return <>
    <div className="payment-heading payment-picker-heading"><h1>Choose your plan</h1><p>Pay once. Get 30 days of SwiftChart.</p></div>
    <div className="payment-plans" role="group" aria-label="SwiftChart plans">
      {Object.values(PAYMENT_PLANS).map((plan) => {
        const pro = plan.plan === "pro_monthly";
        const reserving = state.phase === "quoting" && state.selectedPlan === plan.plan;
        return <section className={`payment-plan${pro ? " payment-plan-pro" : ""}`} key={plan.plan} aria-labelledby={`title-${plan.plan}`}>
          <h2 id={`title-${plan.plan}`}>{plan.label}</h2>
          <p className="payment-plan-description">{pro ? "Basic, with access to future features." : "Your everyday signal workspace."}</p>
          <div className="payment-plan-price"><span className="payment-price-currency">$</span><strong>{plan.amount.toFixed(2)}</strong><span className="payment-price-unit">USDC<span> / 30 days</span></span></div>
          <button className={`payment-button payment-plan-action${pro ? " primary" : ""}`} type="button" disabled={state.phase === "quoting"} onClick={() => machine.quote(plan.plan)}>
            {reserving ? <><LoaderCircle size={16} className="payment-spinner" /> Preparing…</> : pro && state.phase === "pro_conflict" ? "Renew Pro" : `Get ${plan.label}`}
          </button>
          <ul>{plan.features.map((feature) => <li key={feature}>{feature === "Agent Swift" ? <Clock3 size={16} aria-hidden="true" /> : <Check size={16} aria-hidden="true" />}<span>{feature === "Agent Swift" ? <>Agent Swift<small>Not available at launch</small></> : feature}</span></li>)}</ul>
        </section>;
      })}
    </div>
    {state.error ? <div className="payment-notice" role="alert"><strong>{state.phase === "pro_conflict" ? "Your Pro access is active." : "Quote unavailable"}</strong><p>{state.error}</p></div> : null}
    <p className="payment-picker-note">USDC on Base. No automatic renewals.</p>
    <details className="payment-picker-details"><summary>How payment works</summary><p>Choose a plan to get an exact USDC quote, valid for 30 minutes. The next step shows the wallet address and instructions. You control when to renew.</p></details>
  </>;
}

function SendRules({ compact = false }) {
  return <aside className={compact ? "payment-mobile-rules" : "payment-side-panel"}>
    <span className="payment-eyebrow">BEFORE YOU SEND</span><h2>Every digit matters.</h2>
    <ul className="payment-rules">
      <li><strong>USDC on Base only.</strong><span>Use native USDC, on the Base network.</span></li>
      <li><strong>Send the EXACT amount shown.</strong><span>Copy all six decimal places. Do not round up or down.</span></li>
      <li><strong>Use a self-custody wallet.</strong><span>MetaMask, Coinbase Wallet, or Trust. Exchange withdrawals often change the amount.</span></li>
      <li><strong>Pay only while the quote is valid.</strong><span>Do not pay after it expires or is cancelled.</span></li>
    </ul>
  </aside>;
}

function ReceiptHelp({ phase }) {
  const waiting = ["verifying", "pending", "syncing"].includes(phase);
  return <aside className="payment-side-panel payment-receipt-help"><span className="payment-eyebrow">AFTER PAYMENT</span><h2>Keep your receipt.</h2><ul className="payment-rules">
    <li><strong>{waiting ? "Do not send another payment." : "Keep your transaction hash."}</strong><span>{waiting ? "Pending checks retry automatically. This page will update when verification finishes." : "Your Base transaction is the receipt. Keep the hash if you contact support."}</span></li>
    <li><strong>Manage access in Account.</strong><span>Your current plan, expiry, and renewal options are shown there.</span></li>
  </ul></aside>;
}

const headings = {
  verifying: ["Verifying your payment", "Checking the Base receipt, transfer amount, and quote window."],
  pending: ["Waiting for confirmations", "Your transaction is being checked automatically. Do not send another payment."],
  syncing: ["Payment verified", "Retrieving your current plan and expiry. Do not pay again."],
  active: ["Your access is active.", "Your payment is verified. Your SwiftChart plan is ready."],
  verified: ["Payment already verified", "This transaction is recorded. Your current plan is shown below."],
  needs_review: ["Payment needs review", "Support will check this payment. Keep your transaction hash."],
  rejected: ["Payment rejected", "The payment was not approved. Read the reason below before taking another step."],
  recorded: ["Transaction recorded", "This hash is recorded for another payment beneficiary. Your access has not been changed by this checkout."],
  submission_error: ["Verification paused", "Keep your transaction hash. Restore your session, then retry verification. Do not send another payment."],
};

const SUPPORT_URL = supportUrl(import.meta.env.VITE_SUPPORT_URL);

function PaymentStatus({ state, onNavigate, onRetry }) {
  const [title, description] = headings[state.phase];
  const waiting = ["verifying", "pending", "syncing"].includes(state.phase);
  const retrySeconds = state.retryAt ? Math.max(0, Math.ceil((state.retryAt - state.now) / 1000)) : null;
  return <section className="payment-status-panel">
    <div className="payment-status-symbol">{waiting ? <LoaderCircle size={30} className="payment-spinner" /> : state.phase === "active" ? <CircleCheck size={30} /> : <ShieldCheck size={30} />}</div>
    <div role="status" aria-live="polite"><span className="payment-eyebrow">{state.phase === "active" ? "ACCESS ACTIVE" : "TRANSACTION STATUS"}</span><h1>{title}</h1><p>{description}</p></div>
    <p className="payment-caption payment-receipt-plan">{PAYMENT_PLANS[state.selectedPlan].label} · {state.quote.quoted_amount} USDC · 30 days</p>
    {state.error ? <div className="payment-notice"><p>{state.error}</p></div> : null}
    {retrySeconds !== null && waiting ? <p className="payment-retry" aria-live="off"><Clock3 size={14} /> Checking again in {retrySeconds}s</p> : null}
    {state.access ? <dl className="payment-access-summary"><div><dt>Current plan</dt><dd>{state.access.plan === "pro" ? "Pro" : state.access.plan === "basic" ? "Basic" : "No active plan"}</dd></div><div><dt>Status</dt><dd>{state.access.status}</dd></div><div><dt>{state.phase === "active" ? "Active until" : "Expiry"}</dt><dd>{paymentDate(state.access.expires_at)}</dd></div></dl> : null}
    <div className="payment-hash-receipt"><span className="payment-eyebrow">TRANSACTION HASH</span><a href={`https://basescan.org/tx/${state.txHash}`} target="_blank" rel="noreferrer">{state.txHash}<ExternalLink size={14} /></a></div>
    {!waiting ? <div className="payment-status-actions">{state.phase === "submission_error" ? <button className="payment-button primary" onClick={onRetry}>Retry verification</button> : null}<button className={`payment-button${state.phase === "submission_error" ? "" : " primary"}`} onClick={() => onNavigate("/app/account")}>Back to account</button>{SUPPORT_URL && ["needs_review", "rejected", "recorded"].includes(state.phase) ? <a className="payment-button" href={SUPPORT_URL} target="_blank" rel="noreferrer">Contact support</a> : null}</div> : null}
  </section>;
}

export default function PaymentCheckout({ onNavigate }) {
  const auth = useAuth();
  const authRef = useRef(auth);
  authRef.current = auth;
  const machine = useMemo(() => {
    let storage;
    try { storage = window.sessionStorage; } catch { /* Browser storage may be disabled. */ }
    return createCheckoutMachine({
      createIntent: (plan) => reservePaymentIntent(plan, authRef.current.session?.access_token),
      submitPayment: (data) => submitPayment({ ...data, accessToken: authRef.current.session?.access_token }),
      getPlan: () => getPaymentPlan(authRef.current.session?.access_token),
      initialPlan: new URLSearchParams(window.location.search).get("plan"),
      storage, storageKey: `swiftchart.checkout.${auth.user?.id}`,
    });
  }, [auth.user?.id]);
  const state = useSyncExternalStore(machine.subscribe, machine.getSnapshot);
  const [hash, setHash] = useState(state.txHash);
  useEffect(() => {
    machine.start();
    const tick = () => machine.tick();
    const timer = window.setInterval(tick, 1000);
    window.addEventListener("focus", tick);
    document.addEventListener("visibilitychange", tick);
    return () => { window.clearInterval(timer); window.removeEventListener("focus", tick); document.removeEventListener("visibilitychange", tick); machine.dispose(); };
  }, [machine]);
  useEffect(() => { setHash(state.txHash); }, [state.quote?.id]);
  const quote = state.quote;
  const canPay = canPayQuote(quote, state.now);
  const remaining = quoteRemaining(quote, state.now);
  const countdown = `${String(Math.floor(remaining / 60)).padStart(2, "0")}:${String(remaining % 60).padStart(2, "0")}`;
  const started = Boolean(headings[state.phase]);
  const step = state.phase === "active" ? 2 : quote ? 1 : 0;
  return <PaymentLayout onNavigate={onNavigate} planPicker={!quote}>
    {quote ? <ol className="payment-progress" aria-label="Checkout progress">{["Plan", "Payment", "Access"].map((label, index) => <li key={label} aria-current={step === index ? "step" : undefined} className={index <= step ? "current" : ""}>{label}</li>)}</ol> : null}
    {!quote ? <div className="payment-picker"><PlanPicker state={state} machine={machine} /></div> : <div className="payment-checkout-grid">
      <div className="payment-checkout-main">
        {started ? <PaymentStatus state={state} onNavigate={onNavigate} onRetry={() => machine.submit()} /> : <>
          <div className="payment-heading"><span className="payment-eyebrow">{PAYMENT_PLANS[state.selectedPlan].label.toUpperCase()} · 30 DAYS</span><h1>{canPay ? "Send the exact amount." : "This quote is no longer payable."}</h1><p>{canPay ? "Your extra decimals identify this payment. Copy every digit." : "Do not send funds to this quote. Get a new one if you have not paid."}</p></div>
          {quote.upgrade_message ? <div className="payment-notice payment-upgrade-note"><strong>Before you upgrade</strong><p>{quote.upgrade_message}</p></div> : null}
          <SendRules compact />
          <section className={`payment-invoice${canPay ? "" : " unavailable"}`} aria-label="Payment quote">
            <div className="payment-invoice-top"><span className="payment-eyebrow">EXACT AMOUNT</span><span className="payment-countdown"><Clock3 size={14} /> <time dateTime={quote.expires_at} aria-label="Quote time remaining">{canPay ? countdown : state.phase === "cancelled" ? "CANCELLED" : "EXPIRED"}</time></span></div>
            <div className="payment-amount-row"><div><strong className="payment-exact-amount">{quote.quoted_amount}</strong><span className="payment-token"> USDC</span></div><CopyValue value={quote.quoted_amount} label="exact amount" disabled={!canPay} onCheck={() => { machine.tick(); return canPayQuote(quote); }} /></div>
            <dl className="payment-network"><div><dt>Network</dt><dd>Base</dd></div><div><dt>Token</dt><dd>USDC</dd></div></dl>
            {canPay ? <div className="payment-wallet-row"><div className="payment-wallet"><span className="payment-eyebrow">RECEIVING WALLET</span><code>{quote.wallet_address}</code><CopyValue value={quote.wallet_address} label="wallet address" onCheck={() => { machine.tick(); return canPayQuote(quote); }} /><a className="payment-button payment-wallet-open" href={paymentUri(quote)} onClick={(event) => { machine.tick(); if (!canPayQuote(quote)) event.preventDefault(); }}>Open in wallet</a></div><div className="payment-qr"><QRCodeSVG value={paymentUri(quote)} size={150} bgColor="#ffffff" fgColor="#080808" marginSize={2} title="Payment wallet QR code" /><small>Set Base / USDC / exact amount.<br />Or copy the address and amount.</small></div></div> : <div className="payment-expired-actions"><button className="payment-button primary" onClick={() => machine.quote()}>Get a new quote</button><p>Only request a new quote if you have not already paid.</p></div>}
          </section>
          <form className="payment-hash-form" onSubmit={(event) => { event.preventDefault(); machine.submit(hash); }}>
            <label htmlFor="payment-hash">{canPay ? "Already sent it? Verify your transaction." : "Paid before expiry? Verify your transaction."}</label>
            {!canPay ? <p>A payment mined while this quote was valid can still be verified.</p> : null}
            <input id="payment-hash" value={hash} onChange={(event) => setHash(event.target.value)} placeholder="0x… transaction hash" spellCheck={false} autoCapitalize="none" autoComplete="off" aria-describedby="payment-hash-help" />
            <small id="payment-hash-help">Paste the Base transaction hash from your wallet.</small>
            {state.error ? <p className="payment-form-error" role="alert">{state.error}</p> : null}
            <button className="payment-button primary" type="submit" disabled={!hash.trim()}>Verify payment</button>
          </form>
        </>}
        {state.persistenceWarning ? <p className="payment-form-error" role="alert">{state.persistenceWarning}</p> : null}
      </div>
      {started ? <ReceiptHelp phase={state.phase} /> : <SendRules />}
    </div>}
  </PaymentLayout>;
}
