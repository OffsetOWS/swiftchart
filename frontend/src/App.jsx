import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { Analytics } from "@vercel/analytics/react";
import MobileDemo from "./components/MobileDemo.jsx";
import Auth from "./pages/Auth.jsx";
import Docs from "./pages/Docs.jsx";
import LaunchFlow from "./pages/LaunchFlow.jsx";
import PaymentCheckout from "./pages/PaymentCheckout.jsx";
import AdminPayments from "./pages/AdminPayments.jsx";
import usePlanAccess from "./lib/usePlanAccess.js";
import { requiresPaidScreen } from "./lib/accessPolicy.js";
import PaymentLayout from "./components/PaymentLayout.jsx";
import { PAYMENTS_ENABLED } from "./lib/featureFlags.js";
import { paymentRoute } from "./lib/paymentRoutes.js";
import PairChartScreen from "./pages/ForexPairPage.jsx";
import CurrencyStrengthPage from "./pages/CurrencyStrengthPage.jsx";
import { AuthProvider, useAuth } from "./lib/AuthContext.jsx";
import { getCanonicalRedirectUrl } from "./lib/siteUrl.js";
import { getActiveCryptoTrades, getTopIdeas, refreshTopIdeasCache } from "./lib/api.js";
import swiftChartLogo from "./assets/swiftchart-logo.png";
import "./styles/global.css";

function appTabFromPath(pathname) {
  const match = String(pathname || "").match(/^\/app\/(home|scan|history|account|notifications)$/i);
  if (match) return match[1].toLowerCase();
  return /^\/app\/signal\/[^/]+$/i.test(String(pathname || "")) ? "scan" : "home";
}

function safeReturnTo(value, fallback = "/app/home") {
  return value?.startsWith("/") && !value.startsWith("//") ? value : fallback;
}

export default function App() {
  const auth = useAuth();
  const access = usePlanAccess(auth);
  const [path, setPath] = useState(window.location.pathname);
  const [topIdeas, setTopIdeas] = useState([]);
  const [pendingSetups, setPendingSetups] = useState([]);
  const [activeCryptoTrades, setActiveCryptoTrades] = useState([]);
  const [loadingTopIdeas, setLoadingTopIdeas] = useState(false);

  const isLandingPage = path === "/";
  const isLaunchPage = path === "/launch";
  const isPreviewPage = path === "/preview";
  const isMobileAlias = path === "/mobile-demo";
  const commerce = paymentRoute(path, PAYMENTS_ENABLED);
  const isAppPage = path === "/app"
    || /^\/app\/(home|scan|history|account|notifications)$/.test(path)
    || /^\/app\/signal\/[^/]+$/.test(path)
    || path === "/app/forex/currency-strength"
    || /^\/app\/forex\/[A-Z0-9]+$/i.test(path);
  const isDisabledCommercePage = commerce.blocked;
  const isAuthPage = ["/auth", "/login", "/signup", "/forgot-password", "/reset-password"].includes(path);
  const isCredentialEntryPage = ["/auth", "/login", "/signup"].includes(path);
  const isDocsPage = path === "/docs" || path.startsWith("/docs/");
  const dataScreen = requiresPaidScreen(path);
  const isProtectedPage = isAppPage || isMobileAlias || isPreviewPage || commerce.enabled;

  function navigate(nextPath, { replace = false } = {}) {
    const nextUrl = new URL(nextPath, window.location.origin);
    if (`${window.location.pathname}${window.location.search}` !== `${nextUrl.pathname}${nextUrl.search}`) {
      window.history[replace ? "replaceState" : "pushState"]({}, "", `${nextUrl.pathname}${nextUrl.search}`);
    }
    setPath(nextUrl.pathname);
  }

  async function refreshTopIdeas({ manual = false, silent = false } = {}) {
    if (!silent && topIdeas.length === 0 && pendingSetups.length === 0) setLoadingTopIdeas(true);
    try {
      if (manual) await refreshTopIdeasCache({ exchange: "all", timeframe: "4h" });
      const [ideasResult, activeResult] = await Promise.allSettled([
        getTopIdeas({ exchange: "all", timeframe: "4h" }),
        getActiveCryptoTrades("all"),
      ]);
      if (ideasResult.status === "fulfilled") {
        setTopIdeas(ideasResult.value.ideas || []);
        setPendingSetups(ideasResult.value.pending_setups || []);
      }
      if (activeResult.status === "fulfilled") {
        setActiveCryptoTrades(activeResult.value.trades || []);
      }
      return ideasResult.status === "fulfilled" || activeResult.status === "fulfilled";
    } catch {
      return false;
    } finally {
      setLoadingTopIdeas(false);
    }
  }

  useEffect(() => {
    if (!access.active || !dataScreen) { setTopIdeas([]); setPendingSetups([]); setActiveCryptoTrades([]); return; }
    refreshTopIdeas();
    const timer = window.setInterval(() => refreshTopIdeas({ silent: true }), 60_000);
    return () => window.clearInterval(timer);
  }, [access.active, dataScreen]);

  useEffect(() => {
    const syncPath = () => setPath(window.location.pathname);
    const required = () => navigate('/app/upgrade', { replace: true });
    const login = () => navigate('/login?returnTo=%2Fapp%2Fupgrade', { replace: true });
    window.addEventListener('swiftchart:plan-required', required);
    window.addEventListener('swiftchart:login-required', login);
    window.addEventListener("popstate", syncPath);
    return () => {
      window.removeEventListener("popstate", syncPath);
      window.removeEventListener('swiftchart:plan-required', required);
      window.removeEventListener('swiftchart:login-required', login);
    };
  }, []);

  useEffect(() => {
    if (auth.loading) return;
    if (isLandingPage) {
      navigate("/app/home", { replace: true });
      return;
    }
    if (isDisabledCommercePage || path.startsWith("/analysis/")) {
      navigate("/app/scan", { replace: true });
      return;
    }
    if (isProtectedPage && !auth.isAuthenticated) {
      const returnTo = "/app/upgrade";
      navigate(`/login?returnTo=${encodeURIComponent(returnTo)}`, { replace: true });
      return;
    }
    if (dataScreen && auth.isAuthenticated && !access.loading && !access.error && !access.active) {
      navigate('/app/upgrade', { replace: true });
      return;
    }
    if (isCredentialEntryPage && auth.isAuthenticated) {
      const returnTo = new URLSearchParams(window.location.search).get("returnTo");
      navigate(safeReturnTo(returnTo), { replace: true });
      return;
    }
    if (isLaunchPage && auth.isAuthenticated) {
      navigate("/app/home", { replace: true });
      return;
    }
    if (path === "/app") {
      navigate("/app/home", { replace: true });
      return;
    }
    const knownRoute = isLandingPage || isLaunchPage || isDocsPage || isAuthPage
      || isPreviewPage || isMobileAlias || isAppPage || commerce.enabled;
    if (!knownRoute) navigate("/app/home", { replace: true });
  }, [
    auth.loading,
    auth.isAuthenticated, access.active, access.loading, access.error, dataScreen,
    isAppPage,
    isAuthPage,
    isCredentialEntryPage,
    isDisabledCommercePage,
    isDocsPage,
    isLandingPage,
    isLaunchPage,
    isMobileAlias,
    isPreviewPage,
    isProtectedPage,
    path,
  ]);

  if (isLandingPage) return <AuthLoading />;
  if (isLaunchPage) return <><LaunchFlow /><Analytics /></>;
  if (isDocsPage) return <><Docs /><Analytics /></>;
  if (isAuthPage && auth.loading) return <><AuthLoading /><Analytics /></>;
  if (isAuthPage) return <><Auth /><Analytics /></>;
  if (isProtectedPage && (auth.loading || auth.profileLoading || !auth.isAuthenticated)) {
    return <><AuthLoading /><Analytics /></>;
  }
  if (dataScreen && auth.isAuthenticated) {
    if (access.loading || (!access.active && !access.error)) return <AuthLoading />;
    if (access.error) return <PaymentLayout onNavigate={navigate}><div className="payment-heading"><h1>Access check unavailable</h1><p>{access.error}</p><button className="payment-button" onClick={access.refresh}>Retry access check</button><button className="payment-button" onClick={() => navigate('/app/account')}>Account and support</button></div></PaymentLayout>;
  }
  if (isDisabledCommercePage || path.startsWith("/analysis/")) return <AuthLoading />;
  if (commerce.paused) return <PaymentLayout onNavigate={navigate}><div className="payment-heading"><h1>Checkout is temporarily unavailable.</h1><p>Paid access is required. You can manage your account or contact support while checkout is paused.</p><button className="payment-button" onClick={() => navigate('/app/account')}>Account and support</button></div></PaymentLayout>;
  if (commerce.checkout) return <><PaymentCheckout onNavigate={navigate} /><Analytics /></>;
  if (commerce.admin) return <><AdminPayments onNavigate={navigate} /><Analytics /></>;

  if (path === "/app/forex/currency-strength") {
    return (
      <>
        <main className="app-shell dark-mode app-view mobile-only-app">
          <CurrencyStrengthPage onNavigate={navigate} />
        </main>
        <Analytics />
      </>
    );
  }

  const forexPairMatch = path.match(/^\/app\/forex\/([A-Z0-9]+)$/i);
  if (forexPairMatch) {
    return (
      <>
        <main className="app-shell dark-mode app-view mobile-only-app">
          <PairChartScreen symbol={forexPairMatch[1].toUpperCase()} onNavigate={navigate} />
        </main>
        <Analytics />
      </>
    );
  }

  return (
    <>
      <main className="app-shell dark-mode app-view mobile-only-app">
        <MobileDemo
          dataAccess={access.active}
          topIdeas={topIdeas}
          pendingSetups={pendingSetups}
          activeCryptoTrades={activeCryptoTrades}
          initialConfigLoading={loadingTopIdeas}
          initialTab={appTabFromPath(path)}
          onRefreshCrypto={() => refreshTopIdeas({ manual: true })}
          onNavigate={navigate}
        />
      </main>
      <Analytics />
    </>
  );
}

function AuthLoading() {
  return (
    <main className="auth-shell auth-graphite">
      <section className="auth-card auth-loading-card" aria-live="polite">
        <div className="launch-mark" aria-hidden="true"><img src={swiftChartLogo} alt="" /></div>
        <div className="auth-copy">
          <span className="eyebrow">SwiftChart account</span>
          <h1>Restoring session</h1>
          <p>Loading your dashboard, profile, and saved SwiftChart access.</p>
        </div>
        <div className="launch-progress"><span /></div>
      </section>
    </main>
  );
}

const rootElement = document.getElementById("root");
const appRoot = window.__swiftChartReactRoot || createRoot(rootElement);
if (import.meta.env.DEV) window.__swiftChartReactRoot = appRoot;

const canonicalRedirectUrl = getCanonicalRedirectUrl();
if (canonicalRedirectUrl) {
  window.location.replace(canonicalRedirectUrl);
} else {
  appRoot.render(<AuthProvider><App /></AuthProvider>);
}
