import { useEffect, useState } from "react";
import { MessageCircle } from "lucide-react";
import { useAuth } from "../lib/AuthContext.jsx";
import { getPaymentPlan } from "../lib/payments.js";
import { paymentDate } from "./PaymentLayout.jsx";
import "../styles/payments.css";

export default function PaymentAccount({ onNavigate }) {
  const auth = useAuth();
  const [plan, setPlan] = useState(null);
  const [error, setError] = useState("");
  const [version, setVersion] = useState(0);
  useEffect(() => {
    let live = true;
    async function load() {
      try { const result = await getPaymentPlan(auth.session?.access_token); if (live) { setPlan(result); setError(""); } }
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
    <div className="payment-telegram-placeholder"><button type="button" className="payment-button" disabled aria-describedby="telegram-link-later"><MessageCircle size={15} />{plan?.telegram_linked ? "Telegram connected" : "Connect Telegram"}</button><small id="telegram-link-later">{plan?.telegram_linked ? "Your existing Telegram link is saved." : "Telegram linking will be available in the next update."}</small></div>
  </section>;
}
