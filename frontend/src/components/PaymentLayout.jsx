import { ArrowLeft, UserRound } from "lucide-react";
import "../styles/payments.css";

export function paymentDate(value) {
  if (!value || !Number.isFinite(Date.parse(value))) return "—";
  return new Date(value).toLocaleString(undefined, { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
}

export default function PaymentLayout({ children, onNavigate, admin = false, planPicker = false }) {
  return <main className={`payment-ui${admin ? " payment-admin" : ""}${planPicker ? " payment-plan-selection" : ""}`}>
    <div className="payment-shell">
      <header className="payment-header">
        <a href="/app/home" onClick={(event) => { if (onNavigate) { event.preventDefault(); onNavigate("/app/home"); } }} className="payment-brand">
          <span className="payment-wordmark">swiftchart</span>{!planPicker ? <span className="payment-brand-context">{admin ? "admin" : "access"}</span> : null}
        </a>
        <a href="/app/account" onClick={(event) => { if (onNavigate) { event.preventDefault(); onNavigate("/app/account"); } }} className="payment-link" aria-label="Back to account">{planPicker ? <><ArrowLeft size={15} aria-hidden="true" /> Account</> : <><UserRound size={15} aria-hidden="true" /> Account</>}</a>
      </header>
      {children}
      {!planPicker ? <footer className="payment-footer"><span>USDC on Base</span><span>30-day access. Nothing renews on its own.</span></footer> : null}
    </div>
  </main>;
}
