import { useEffect, useId, useState } from "react";
import { ChevronDown, MessageCircle } from "lucide-react";
import { useAuth } from "../lib/AuthContext.jsx";
import { getPaymentPlan, createTelegramLink, unlinkTelegram } from "../lib/payments.js";
import { paymentDate } from "./PaymentLayout.jsx";
import { activePlan } from "../lib/accessPolicy.js";
import { PRO_PLAN_ENABLED } from "../lib/featureFlags.js";
import "../styles/payments.css";

export default function PaymentAccount({ onNavigate }) {
  const auth = useAuth();
  const [plan, setPlan] = useState(null);
  const [error, setError] = useState("");
  const [version, setVersion] = useState(0);
  const [link, setLink] = useState(null);
  const [busy, setBusy] = useState(false);
  const [telegramMessage, setTelegramMessage] = useState("");
  const [planOpen, setPlanOpen] = useState(false);
  const [telegramOpen, setTelegramOpen] = useState(false);
  const planDetailsId = useId();
  const telegramDetailsId = useId();
  async function connect() {
    // Open during the click so mobile browsers do not block the new tab.
    const popup = window.open("about:blank", "_blank");
    if (popup) popup.opener = null;
    setBusy(true); setTelegramMessage("");
    try {
      const result = await createTelegramLink(auth.session?.access_token);
      if (!/^https:\/\/t\.me\/[A-Za-z0-9_]+\?start=link_[0-9a-f]{32}$/.test(result.url)) throw new Error("The Telegram link is invalid. Try again.");
      setLink(result);
      if (popup) popup.location.href = result.url;
      setTelegramMessage("Finish linking in Telegram, then refresh the connection here.");
    } catch (failure) {
      if (popup) popup.close();
      setTelegramMessage(failure.message || "Could not connect Telegram.");
    } finally { setBusy(false); }
  }
  async function unlink() {
    setBusy(true); setTelegramMessage("");
    try {
      await unlinkTelegram(auth.session?.access_token);
      setLink(null); setTelegramMessage("Telegram unlinked. Signals are paused for that chat.");
      setVersion((value) => value + 1);
    } catch (failure) { setTelegramMessage(failure.message || "Could not unlink Telegram."); }
    finally { setBusy(false); }
  }
  useEffect(() => {
    let live = true;
    async function load() {
      try { const result = await getPaymentPlan(auth.session?.access_token); if (live) { setPlan(result); setError(""); if (result.telegram_linked) { setLink(null); setTelegramMessage(""); } } }
      catch (failure) { if (live) setError(failure.message || "Could not load your plan."); }
    }
    load();
    const timer = window.setInterval(load, 60_000);
    return () => { live = false; window.clearInterval(timer); };
  }, [auth.session?.access_token, version]);
  useEffect(() => {
    const remaining = Date.parse(plan?.expires_at) - Date.now();
    if (!Number.isFinite(remaining) || remaining <= 0) return undefined;
    const timer = window.setTimeout(() => setVersion((value) => value + 1), Math.min(remaining, 2_147_483_647));
    return () => window.clearTimeout(timer);
  }, [plan?.expires_at, version]);
  const label = plan?.plan === "pro" ? "Pro" : plan?.plan === "basic" ? "Basic" : "No active plan";
  const active = activePlan(plan);
  const status = plan?.status === "active" && !active ? "expired" : plan?.status;
  return <section className="payment-account" aria-label="Your SwiftChart plan">
    <div className="payment-account-summary">
      <div><strong>{plan ? plan.plan ? `${label} plan` : label : "Loading plan…"}</strong>{plan?.plan && !active ? <span className="payment-account-status">{status === "expired" ? "Expired" : "Inactive"}</span> : null}</div>
      {plan?.plan ? <button type="button" className="payment-account-manage" aria-label="Manage plan" aria-expanded={planOpen} aria-controls={planOpen ? planDetailsId : undefined} onClick={() => setPlanOpen((value) => !value)}>Manage<ChevronDown size={15} aria-hidden="true" /></button> : plan ? <button type="button" className="payment-button primary" onClick={() => onNavigate("/app/upgrade")}>View plans</button> : null}
    </div>
    {error ? <div className="payment-notice" role="alert"><p>{error}</p><button className="payment-button" onClick={() => setVersion((value) => value + 1)}>Retry plan details</button></div> : null}
    {plan?.plan && planOpen ? <div id={planDetailsId} className="payment-account-expanded" role="region" aria-label="Plan details">
      <dl className="payment-account-details"><div><dt>Status</dt><dd>{status === "free" ? "Inactive" : status}</dd></div><div><dt>Days left</dt><dd>{plan.days_left}</dd></div><div><dt>Expiry</dt><dd>{paymentDate(plan.expires_at)}</dd></div></dl>
      <div className="payment-account-actions"><button className="payment-button primary" onClick={() => onNavigate(`/app/upgrade?plan=${plan.plan === "pro" ? "pro_monthly" : "basic_monthly"}`)}>Renew {label}</button>{plan.plan === "basic" && PRO_PLAN_ENABLED ? <button className="payment-button" onClick={() => onNavigate("/app/upgrade?plan=pro_monthly")}>Upgrade to Pro</button> : null}</div>
    </div> : null}
    {plan?.plan ? <div className="payment-account-telegram" aria-label="Telegram connection">
      <div className="payment-account-summary"><div className="payment-account-connection"><MessageCircle size={18} aria-hidden="true" /><div><strong>Telegram</strong><span>{plan.telegram_linked ? "Connected" : "Not connected"}</span></div></div><button type="button" className="payment-account-manage" aria-label="Manage Telegram" aria-expanded={telegramOpen} aria-controls={telegramOpen ? telegramDetailsId : undefined} onClick={() => setTelegramOpen((value) => !value)}>Manage<ChevronDown size={15} aria-hidden="true" /></button></div>
      {telegramOpen ? <div id={telegramDetailsId} className="payment-account-expanded" role="region" aria-label="Telegram settings">
        {!active && !plan.telegram_linked ? <p className="payment-caption">Renew your plan to connect Telegram.</p> : null}
        <div className="payment-telegram-actions">{plan.telegram_linked ? <button type="button" className="payment-button" onClick={unlink} disabled={busy}>{busy ? "Updating…" : "Unlink Telegram"}</button> : <button type="button" className="payment-button" onClick={connect} disabled={busy || !active}>{busy ? "Creating link…" : "Connect Telegram"}</button>}<button type="button" className="payment-button" onClick={() => setVersion((value) => value + 1)} disabled={busy}>Refresh connection</button></div>
        {link && !plan.telegram_linked ? <div className="payment-telegram-link"><a className="payment-link" href={link.url} target="_blank" rel="noreferrer">Open Telegram to finish linking</a><small>Link expires {paymentDate(link.expires_at)}.</small></div> : null}
        {telegramMessage ? <p className="payment-caption" role="status">{telegramMessage}</p> : null}
      </div> : null}
    </div> : null}
  </section>;
}
