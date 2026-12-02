import { UserRound, X } from "lucide-react";
import swiftChartLogo from "../assets/swiftchart-s-mark.png";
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
          <img src={swiftChartLogo} alt="" /><span>SWIFTCHART{!planPicker ? <><span className="payment-brand-divider">/</span>{admin ? "ADMIN" : "ACCESS"}</> : null}</span>
        </a>
        <a href="/app/account" onClick={(event) => { if (onNavigate) { event.preventDefault(); onNavigate("/app/account"); } }} className={planPicker ? "payment-picker-close" : "payment-link"} aria-label={planPicker ? "Back to account" : undefined}>{planPicker ? <X size={20} /> : <><UserRound size={15} /> Account</>}</a>
      </header>
      {children}
      {!planPicker ? <footer className="payment-footer"><span>SWIFTCHART · BASE / USDC</span><span>30-day access. No automatic renewals.</span></footer> : null}
    </div>
  </main>;
}
