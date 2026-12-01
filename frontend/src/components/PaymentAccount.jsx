import { useEffect, useState } from "react";
import { MessageCircle } from "lucide-react";
import { useAuth } from "../lib/AuthContext.jsx";
import { getPaymentPlan, createTelegramLink, unlinkTelegram } from "../lib/payments.js";
import { paymentDate } from "./PaymentLayout.jsx";
import "../styles/payments.css";

export default function PaymentAccount({ onNavigate }) {
  const auth = useAuth();
  const [plan, setPlan] = useState(null);
  const [error, setError] = useState("");
  const [version, setVersion] = useState(0);
  const [link, setLink] = useState(null);
  const [busy, setBusy] = useState(false);
  const [telegramMessage, setTelegramMessage] = useState("");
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
  const label = plan?.plan === "pro" ? "Pro" : plan?.plan === "basic" ? "Basic" : "No active plan";
  return <section className="payment-account" aria-label="Your SwiftChart plan">
    <div className="payment-account-heading"><span className="payment-eyebrow">YOUR ACCESS</span><strong>{plan ? label : "Loading plan…"}</strong></div>
    {error ? <div className="payment-notice" role="alert"><p>{error}</p><button className="payment-button" onClick={() => setVersion((value) => value + 1)}>Retry plan details</button></div> : null}
    {plan ? <dl className="payment-account-details"><div><dt>Status</dt><dd>{plan.status === "free" ? "Inactive" : plan.status}</dd></div><div><dt>Days left</dt><dd>{plan.days_left}</dd></div><div><dt>Expiry</dt><dd>{paymentDate(plan.expires_at)}</dd></div></dl> : null}
    {plan ? <div className="payment-account-actions"><button className="payment-button primary" onClick={() => onNavigate(`/app/upgrade?plan=${plan.plan === "pro" ? "pro_monthly" : "basic_monthly"}`)}>{plan.plan ? `Renew ${label}` : "Choose a plan"}</button>{plan.plan === "basic" ? <button className="payment-button" onClick={() => onNavigate("/app/upgrade?plan=pro_monthly")}>Upgrade to Pro</button> : null}</div> : null}
    <div className="payment-telegram-placeholder" aria-label="Telegram connection">
      <span className="payment-eyebrow">TELEGRAM</span>
      {plan?.telegram_linked ? <><strong><MessageCircle size={15} /> Telegram connected</strong><small>Signals follow your active plan. {plan.plan === "pro" ? "Agent Swift is included." : "Upgrade to Pro for Agent Swift."}</small><div className="payment-telegram-actions"><button type="button" className="payment-button" onClick={unlink} disabled={busy}>{busy ? "Updating…" : "Unlink Telegram"}</button><button type="button" className="payment-button" onClick={() => setVersion((value) => value + 1)} disabled={busy || !plan}>Refresh connection</button></div></> : <><button type="button" className="payment-button" onClick={connect} disabled={busy || !plan || plan.status !== "active"}><MessageCircle size={15} />{busy ? "Creating link…" : "Connect Telegram"}</button><small>{plan?.status === "active" ? "Connect your private chat to receive signals. Each link is valid for 15 minutes and can be used once." : "An active Basic or Pro plan is required to connect Telegram."}</small></>}
      {link && !plan?.telegram_linked ? <><a className="payment-link" href={link.url} target="_blank" rel="noreferrer">Open Telegram to finish linking</a><small>Link expires {paymentDate(link.expires_at)}.</small></> : null}
      {!plan?.telegram_linked ? <button type="button" className="payment-button" onClick={() => setVersion((value) => value + 1)} disabled={busy || !plan}>Refresh connection</button> : null}
      {telegramMessage ? <p className="payment-caption" role="status">{telegramMessage}</p> : null}
    </div>
  </section>;
}
