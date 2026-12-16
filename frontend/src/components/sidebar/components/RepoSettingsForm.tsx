import { type FormEvent, useEffect, useState } from "react";

import { ApiError, api } from "@/api/client.ts";
import type { RepoSettings } from "@/api/types.ts";
import { INPUT } from "@/components/classes.ts";

/**
 * The GitHub repository the fixer agent opens draft PRs against, shared by everyone. It must
 * be one Kangaroo's GitHub App is installed on; the input suggests those.
 */
export function RepoSettingsForm() {
  const [saved, setSaved] = useState<RepoSettings | null>(null);
  const [choices, setChoices] = useState<string[]>([]);
  const [repo, setRepo] = useState("");
  const [branch, setBranch] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const show = (settings: RepoSettings) => {
    setSaved(settings);
    setRepo(settings.repo ?? "");
    setBranch(settings.base_branch ?? "");
  };

  useEffect(() => {
    api.settings.repo().then(show, (reason: Error) => setError(reason.message));
    // Only suggestions: a failure here leaves the field free text.
    api.settings.repoChoices().then(setChoices, () => setChoices([]));
  }, []);

  const run = async (action: () => Promise<RepoSettings>) => {
    setBusy(true);
    setError("");

    try {
      show(await action());
    } catch (reason) {
      setError(reason instanceof ApiError ? reason.message : "Couldn't save the repository.");
    } finally {
      setBusy(false);
    }
  };

  const save = (event: FormEvent) => {
    event.preventDefault();
    void run(() => api.settings.saveRepo(repo.trim(), branch.trim()));
  };

  const changed =
    repo.trim() !== (saved?.repo ?? "") || branch.trim() !== (saved?.base_branch ?? "");

  return (
    <form onSubmit={save} className="space-y-2">
      <label className="block text-xs text-ink-3" htmlFor="repo-name">
        Repository for ticket fixes
      </label>
      <input
        id="repo-name"
        value={repo}
        onChange={(event) => setRepo(event.target.value)}
        placeholder="owner/name or GitHub URL"
        list="repo-choices"
        className={`${INPUT} w-full font-mono text-xs`}
      />
      <datalist id="repo-choices">
        {choices.map((choice) => (
          <option key={choice} value={choice} />
        ))}
      </datalist>
      <input
        aria-label="Base branch"
        value={branch}
        onChange={(event) => setBranch(event.target.value)}
        placeholder="branch (default: repo's default)"
        className={`${INPUT} w-full font-mono text-xs`}
      />
      <p className="text-[11px] leading-snug text-ink-3">
        {saved?.repo
          ? `Clear tickets get a draft PR on ${saved.repo} (${saved.base_branch}), for everyone.`
          : "Not set: the agent won't work on tickets. This is shared by everyone."}
      </p>
      {saved?.install_url && (
        <a
          href={saved.install_url}
          target="_blank"
          rel="noreferrer"
          className="block text-[11px] font-medium text-forest underline underline-offset-2"
        >
          Install Kangaroo on another repository
        </a>
      )}
      {saved && saved.missing.length > 0 && (
        <p className="text-[11px] leading-snug text-hold">
          The server also needs {saved.missing.join(" and ")} before the agent can run.
        </p>
      )}
      {error && <p className="text-[11px] leading-snug text-bad">{error}</p>}
      <div className="flex gap-2">
        <button
          type="submit"
          disabled={busy || !repo.trim() || !changed}
          className="flex-1 rounded-lg bg-ink py-1.5 text-xs font-medium text-cream hover:bg-ink-2 disabled:opacity-40"
        >
          {busy ? "Checking…" : "Save repository"}
        </button>
        {saved?.repo && (
          <button
            type="button"
            disabled={busy}
            onClick={() => void run(api.settings.clearRepo)}
            className="rounded-lg border border-line px-2.5 py-1.5 text-xs text-ink-2 hover:bg-cream-2 disabled:opacity-40"
          >
            Clear
          </button>
        )}
      </div>
    </form>
  );
}
