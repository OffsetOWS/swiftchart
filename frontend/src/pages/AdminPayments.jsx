import { useEffect, useRef, useState } from "react";
import { ExternalLink, RefreshCw, ShieldCheck } from "lucide-react";
import { grantComplimentaryApi } from "../lib/api.js";
import { useAuth } from "../lib/AuthContext.jsx";
import { isPaymentAdmin, listPendingPayments, PAYMENT_PLANS, reviewPaymentSubmission } from "../lib/payments.js";
import { formatUsdc6, reviewIdentity, reviewCandidates, validateReview } from "../lib/checkoutMachine.js";
import PaymentLayout, { paymentDate } from "../components/PaymentLayout.jsx";

function amount(value) { try { return `${formatUsdc6(value)} USDC`; } catch { return "Not available"; } }

function PaymentReview({ row, busy, onReview }) {
  const [beneficiary, setBeneficiary] = useState("");
  const [reviewNote, setReviewNote] = useState("");
  const [rejectionReason, setRejectionReason] = useState("");
  const [error, setError] = useState("");
  const candidates = reviewCandidates(row);
  async function review(status) {
    const failure = validateReview(row, { status, beneficiary, reviewNote, rejectionReason });
    if (failure) { setError(failure); return; }
    setError("");
    await onReview(row.id, status, { beneficiary: beneficiary || null, reviewNote: reviewNote.trim(), rejectionReason: rejectionReason.trim() });
  }
  return <article className="payment-review-card">
    <header className="payment-review-header"><div><span className="payment-eyebrow">{row.status.replaceAll("_", " ").toUpperCase()}</span><h2>{PAYMENT_PLANS[row.plan_requested]?.label || "Payment"} payment</h2><span className="payment-caption">Submitted {paymentDate(row.created_at)}</span></div><strong>{amount(row.received_amount)}</strong></header>
    <a className="payment-review-hash" href={`https://basescan.org/tx/${row.tx_hash}`} target="_blank" rel="noreferrer">{row.tx_hash}<ExternalLink size={14} /></a>
    {row.rejection_reason ? <div className="payment-notice"><p>{row.rejection_reason}</p></div> : null}
    <dl className="payment-review-metadata"><div><dt>Sender wallet</dt><dd><code>{row.sender_wallet || "Not available"}</code></dd></div><div><dt>Received amount</dt><dd>{amount(row.received_amount)}</dd></div><div><dt>Block time</dt><dd>{paymentDate(row.block_timestamp)}</dd></div></dl>
    <div className="payment-review-evidence">
      <section><h3>Claimants</h3>{row.claimants?.length ? <ul className="payment-claimants">{row.claimants.map((claim) => <li key={claim.user_id}><span>{reviewIdentity(row, claim.user_id)}</span><code>{claim.user_id}</code><time>{paymentDate(claim.claimed_at)}</time></li>)}</ul> : <p>No recorded claimants.</p>}</section>
      <section><h3>Closest intents</h3><p className="payment-caption">Windows within ±1 hour of block time. Proximity is not proof of ownership.</p>{row.closest_intents?.length ? <ul className="payment-nearby-intents">{row.closest_intents.map((intent) => <li key={intent.id || `${intent.owner}-${intent.quoted_amount}`}><div><strong>{PAYMENT_PLANS[intent.plan]?.label || intent.plan} · {amount(intent.quoted_amount)}</strong><span>{intent.status}</span></div><span>{reviewIdentity(row, intent.owner)}</span><code>Owner: {intent.owner}</code><small>{paymentDate(intent.created_at)} — {paymentDate(intent.expires_at)}</small></li>)}</ul> : <p>No nearby intents with available on-chain evidence.</p>}</section>
    </div>
    <form className="payment-review-form" onSubmit={(event) => { event.preventDefault(); review("approved"); }}>
      <h3>Review decision</h3><p>Choose the beneficiary explicitly. The first claimant is not automatically the payer.</p>
      <label htmlFor={`beneficiary-${row.id}`}>Beneficiary for approval</label>
      <select id={`beneficiary-${row.id}`} aria-required="true" value={beneficiary} onChange={(event) => { setBeneficiary(event.target.value); setError(""); }} disabled={busy || !candidates.length}>
        <option value="">Select who gets access</option>{candidates.map((candidate) => <option value={candidate} key={candidate}>{reviewIdentity(row, candidate)} · {candidate}{row.claimants?.some((claim) => claim.user_id === candidate) ? " · claimant" : " · intent owner"}</option>)}
      </select>
      {!candidates.length ? <small>Ask the payer to submit their hash, then refresh this queue.</small> : null}
      {beneficiary ? <code className="payment-selected-beneficiary">Credit: {beneficiary}</code> : null}
      <label htmlFor={`note-${row.id}`}>Review note <span>Required to approve</span></label><textarea id={`note-${row.id}`} maxLength={2000} rows={3} value={reviewNote} onChange={(event) => { setReviewNote(event.target.value); setError(""); }} disabled={busy} placeholder="Explain how you confirmed this beneficiary and payment." />
      <label htmlFor={`reason-${row.id}`}>Rejection reason <span>Required to reject</span></label><textarea id={`reason-${row.id}`} maxLength={2000} rows={2} value={rejectionReason} onChange={(event) => { setRejectionReason(event.target.value); setError(""); }} disabled={busy} placeholder="Explain why this payment cannot be approved." />
      {error ? <p role="alert" className="payment-form-error">{error}</p> : null}
      <div className="payment-review-actions"><button type="button" className="payment-button" onClick={() => review("rejected")} disabled={busy}>Reject payment</button><button className="payment-button primary" type="submit" disabled={busy || !beneficiary || !reviewNote.trim() || !candidates.includes(beneficiary)}>{busy ? "Saving decision…" : "Approve payment"}</button></div>
    </form>
  </article>;
}

function ComplimentaryAccess({ auth }) {
  const [beneficiary, setBeneficiary] = useState("");
  const [plan, setPlan] = useState("pro");
  const [days, setDays] = useState(30);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  async function grant(event) {
    event.preventDefault(); if (busy || !note.trim() || !beneficiary) return;
    setBusy(true); setMessage("");
    try {
      const result = await grantComplimentaryApi({user_id: beneficiary, plan, days: Number(days), note: note.trim()}, auth.session?.access_token);
      setMessage(`Access granted until ${paymentDate(result.expires_at)}. Audit record ${result.id}.`);
      setNote("");
    } catch (error) { setMessage(error.message || "Access was not granted."); }
    finally { setBusy(false); }
  }
  return <section className="payment-review-card"><h2>Grant complimentary access</h2><p>Every grant records your identity, its term and the required review note.</p>
    <form className="payment-review-form" onSubmit={grant}>
      <label htmlFor="comp-user">Beneficiary user ID</label><input id="comp-user" required value={beneficiary} onChange={event => setBeneficiary(event.target.value)} placeholder="Supabase user UUID" />
      <button className="payment-button" type="button" onClick={() => setBeneficiary(auth.user.id)}>Use my account</button>
      <label htmlFor="comp-plan">Complimentary plan</label><select id="comp-plan" value={plan} onChange={event => setPlan(event.target.value)}><option value="basic">Basic</option><option value="pro">Pro</option></select>
      <label htmlFor="comp-days">Days of access</label><input id="comp-days" required type="number" min="1" max="365" value={days} onChange={event => setDays(event.target.value)} />
      <label htmlFor="comp-note">Grant review note</label><textarea id="comp-note" required maxLength={2000} value={note} onChange={event => setNote(event.target.value)} />
      <button type="submit" className="payment-button primary" disabled={busy || !beneficiary || !note.trim() || Number(days)<1 || Number(days)>365}>{busy ? "Granting…" : "Grant complimentary access"}</button>
      {message ? <p role="status">{message}</p> : null}
    </form></section>;
}

export default function AdminPayments({ onNavigate }) {
  const auth = useAuth();
  const [allowed, setAllowed] = useState(null);
  const [submissions, setSubmissions] = useState([]);
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const version = useRef(0);
  async function loadPayments() {
    const requestVersion = ++version.current;
    setLoading(true); setError("");
    try {
      const token = auth.session?.access_token;
      const admin = await isPaymentAdmin(token);
      if (version.current !== requestVersion) return;
      setAllowed(admin);
      if (!admin) { setSubmissions([]); return; }
      const rows = await listPendingPayments(token);
      if (version.current === requestVersion) setSubmissions(rows);
    } catch (failure) { if (version.current === requestVersion) setError(failure.message || "Could not load payment submissions."); }
    finally { if (version.current === requestVersion) setLoading(false); }
  }
  useEffect(() => {
    if (!auth.loading && auth.isAuthenticated) loadPayments();
    else if (!auth.loading) { setAllowed(false); setLoading(false); }
    return () => { version.current += 1; };
  }, [auth.loading, auth.isAuthenticated, auth.session?.access_token]);
  async function review(id, status, values) {
    setBusyId(id); setError(""); setMessage("");
    try {
      const result = await reviewPaymentSubmission(id, status, auth.session?.access_token, values);
      if (result.status === "needs_review") {
        setMessage(result.rejection_reason || "This payment still needs review. No plan was changed.");
        setSubmissions((rows) => rows.map((row) => row.id === id ? { ...row, ...result } : row));
      } else {
        setSubmissions((rows) => rows.filter((row) => row.id !== id));
        setMessage(result.status === "verified" ? "Payment approved for the selected beneficiary." : "Payment rejected. The reason has been saved.");
      }
    } catch (failure) { setError(failure.message || "Could not save this review. Refresh before retrying."); }
    finally { setBusyId(""); }
  }
  return <PaymentLayout onNavigate={onNavigate} admin>
    <div className="payment-admin-heading"><div className="payment-heading"><span className="payment-eyebrow">PAYMENT OPERATIONS</span><h1>Review queue.</h1><p>Confirm the evidence. Choose who receives access.</p></div><button className="payment-button" onClick={loadPayments} disabled={loading || Boolean(busyId)}><RefreshCw size={15} /> Refresh</button></div>
    {allowed === true ? <ComplimentaryAccess auth={auth} /> : null}
    <p className="payment-caption">All times are shown in your local timezone.</p>
    {error ? <div className="payment-notice" role="alert"><p>{error}</p></div> : null}
    {message ? <div className="payment-notice" role="status"><p>{message}</p></div> : null}
    {auth.loading || loading ? <p className="payment-empty" role="status">Loading payment reviews…</p> : allowed === false ? <section className="payment-empty"><ShieldCheck size={28} /><h2>Admin access required</h2><p>This account is not authorized to review payments.</p></section> : !submissions.length && !error ? <section className="payment-empty"><ShieldCheck size={28} /><h2>No pending submissions.</h2><p>Payments that need review will appear here.</p></section> : <div className="payment-review-list">{submissions.map((row) => <PaymentReview key={row.id} row={row} busy={Boolean(busyId)} onReview={review} />)}</div>}
  </PaymentLayout>;
}
