import { type FormEvent, useState } from "react";

import { saveToken } from "@/api/client.ts";
import { Logo } from "@/components/Logo.tsx";

/** Shown when the server has KANGAROO_ACCESS_TOKEN set and we don't have it yet. */
export function TokenGate() {
  const [token, setToken] = useState("");

  const submit = (event: FormEvent) => {
    event.preventDefault();
    saveToken(token.trim());
    window.location.reload();
  };

  return (
    <div className="grid min-h-screen place-items-center bg-cream px-4">
      <form
        onSubmit={submit}
        className="w-full max-w-sm rounded-xl border border-line bg-white p-6 shadow-card"
      >
        <Logo />
        <p className="mt-5 text-sm text-ink-2">This deployment needs an access token.</p>
        <input
          type="password"
          value={token}
          onChange={(event) => setToken(event.target.value)}
          placeholder="Access token"
          className="mt-3 w-full rounded-lg border border-line bg-cream/50 px-3 py-2 text-sm outline-none focus:border-ink-3"
        />
        <button
          type="submit"
          disabled={!token.trim()}
          className="mt-3 w-full rounded-lg bg-ink py-2 text-sm font-medium text-cream hover:bg-ink-2 disabled:opacity-40"
        >
          Continue
        </button>
      </form>
    </div>
  );
}
