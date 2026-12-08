import { useEffect, useState } from "react";
import { useAuthStore } from "../store/useAuthStore";

const idleLimit = 30 * 60_000;
const warningTime = 2 * 60_000;
const renewalLead = 60_000;
const activityEvents = ["pointerdown", "keydown", "input", "wheel"] as const;

function expiresAt(token: string) {
  const payload = token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/");
  return Number(JSON.parse(atob(payload)).exp) * 1000;
}

export function useIdleSession() {
  const [warning, setWarning] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    const initialToken = useAuthStore.getState().token;
    if (!initialToken) return;
    let idleDeadline = Math.min(
      Date.now() + idleLimit,
      expiresAt(initialToken),
    );
    let retryAt = 0;
    let renewing = false;
    let renewalFailed = false;
    let timer: number;

    function check() {
      window.clearTimeout(timer);
      const { token, logout, renew } = useAuthStore.getState();
      if (!token || controller.signal.aborted) return;
      const now = Date.now();
      const accessDeadline = expiresAt(token);
      const deadline = Math.min(idleDeadline, accessDeadline);
      if (now >= deadline) {
        logout();
        return;
      }
      const canRenew = idleDeadline > accessDeadline;
      const warningAt =
        (canRenew && !renewalFailed ? idleDeadline : deadline) - warningTime;
      setWarning(now >= warningAt);
      const renewAt = Math.max(accessDeadline - renewalLead, retryAt);
      if (canRenew && !renewing && now >= renewAt) {
        renewing = true;
        void renew(token, controller.signal)
          .then(() => {
            renewalFailed = false;
            retryAt = 0;
          })
          .catch(() => {
            renewalFailed = true;
            retryAt = Date.now() + 10_000;
          })
          .finally(() => {
            renewing = false;
            check();
          });
      }
      timer = window.setTimeout(
        check,
        Math.min(
          deadline,
          warningAt > now ? warningAt : deadline,
          canRenew && !renewing ? renewAt : deadline,
        ) - now,
      );
    }

    function activity(event: Event) {
      if (!event.isTrusted) return;
      const token = useAuthStore.getState().token;
      if (token && Date.now() < Math.min(idleDeadline, expiresAt(token)))
        idleDeadline = Date.now() + idleLimit;
      check();
    }

    for (const event of activityEvents)
      window.addEventListener(event, activity, {
        capture: true,
        passive: true,
      });
    document.addEventListener("visibilitychange", check);
    check();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
      for (const event of activityEvents)
        window.removeEventListener(event, activity, true);
      document.removeEventListener("visibilitychange", check);
    };
  }, []);
  return warning;
}
