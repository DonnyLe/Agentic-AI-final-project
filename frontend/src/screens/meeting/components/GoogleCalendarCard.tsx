import { useEffect, useState } from "react";

import { ApiError, api } from "@/api/client.ts";
import { useApi } from "@/api/hooks.ts";
import { Notice } from "@/components/Notice.tsx";
import { BUTTON } from "@/screens/meeting/buttons.ts";

/** Google's redirect back lands on /?google=...#/meeting; read it once, then tidy the URL. */
function takeOutcome(): { ok: boolean; text: string } | null {
  const query = new URLSearchParams(window.location.search);
  const outcome = query.get("google");

  if (!outcome) {
    return null;
  }

  window.history.replaceState(null, "", `${window.location.pathname}${window.location.hash}`);

  return outcome === "connected"
    ? { ok: true, text: `Google Calendar connected as ${query.get("email") ?? "the host"}.` }
    : { ok: false, text: query.get("message") ?? "Google sign-in didn't finish." };
}

/** The host's Google Calendar: holds approved in live meetings are created there. */
export function GoogleCalendarCard() {
  const status = useApi("google:status", api.google.status);
  const [outcome] = useState(takeOutcome);
  const [error, setError] = useState("");
  const { reload } = status;

  useEffect(() => {
    if (outcome?.ok) {
      reload();
    }
  }, [outcome, reload]);

  if (!status.data) {
    return null;
  }

  const { enabled, configured, missing, connected, email } = status.data;

  const disconnect = async () => {
    setError("");

    try {
      await api.google.disconnect();
      reload();
    } catch (reason) {
      setError(reason instanceof ApiError ? reason.message : "Couldn't disconnect.");
    }
  };

  return (
    <div className="space-y-2 rounded-xl border border-line bg-white px-4 py-3">
      <div className="flex items-center gap-3">
        <div className="min-w-0 flex-1">
          <p className="text-sm font-medium">Google Calendar</p>
          <p className="text-[13px] text-ink-3">
            {!enabled
              ? "Off: holds stay inside Kangaroo. Set KANGAROO_CALENDAR=google in app/.env to use a real calendar."
              : connected
                ? `Holds go on ${email}'s calendar; attendees are checked for busy times.`
                : configured
                  ? "Connect the host's calendar so approved holds become real tentative events."
                  : `Almost there: set ${missing.join(", ")} in app/.env, then restart the backend.`}
          </p>
        </div>
        {!enabled ? null : connected ? (
          <button
            type="button"
            onClick={() => void disconnect()}
            className={`${BUTTON} border-line bg-white text-ink-2 hover:border-ink-3`}
          >
            Disconnect
          </button>
        ) : configured ? (
          <a
            href={api.google.connectUrl()}
            className={`${BUTTON} border-ink bg-ink text-cream hover:bg-ink-2`}
          >
            Connect
          </a>
        ) : null}
      </div>
      {outcome && <Notice tone={outcome.ok ? "info" : "error"}>{outcome.text}</Notice>}
      {error && <Notice tone="error">{error}</Notice>}
    </div>
  );
}
