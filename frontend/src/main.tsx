import { isTauri } from "@tauri-apps/api/core";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import "./styles.css";

createRoot(document.getElementById("root")!).render(<StrictMode><App/></StrictMode>);

const sentryDsn = import.meta.env.VITE_SENTRY_DSN?.trim();
if (sentryDsn) {
  void import("@sentry/browser").then(({ init }) => init({
    dsn: sentryDsn, tracesSampleRate: 0,
    integrations: defaults => defaults.filter(integration =>
      !["BrowserSession", "BrowserApiErrors", "Breadcrumbs", "HttpContext"].includes(integration.name)),
    beforeSend(event) {
      delete event.request;
      delete event.user;
      delete event.breadcrumbs;
      delete event.extra;
      delete event.message;
      event.exception?.values?.forEach(value => { delete value.value; });
      return event;
    },
  })).catch(() => {});
}

if (import.meta.env.PROD && !isTauri() && window.isSecureContext && "serviceWorker" in navigator &&
    /^https?:$/.test(location.protocol)) {
  window.addEventListener("load", () => void navigator.serviceWorker.register("/sw.js").catch(() => {}));
}
