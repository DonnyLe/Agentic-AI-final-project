import { type FormEvent, useEffect, useRef, useState } from "react";

import { INPUT } from "@/components/classes.ts";
import { RepoSettingsForm } from "@/components/sidebar/components/RepoSettingsForm.tsx";
import {
  AVATAR_COLORS,
  readSessionColor,
  readSessionName,
  saveSessionColor,
  signIn,
  signOut,
} from "@/lib/session.ts";

function initials(name: string): string {
  const parts = name.trim().split(/\s+/);
  const letters = parts.length > 1 ? [parts[0], parts.at(-1)] : [parts[0]];

  return (
    letters
      .map((part) => [...(part ?? "")][0] ?? "")
      .join("")
      .toUpperCase() || "?"
  );
}

/** Who is using the app. A mock session: the name lives in this browser's storage. */
export function SessionButton() {
  const current = readSessionName();
  const [open, setOpen] = useState(false);
  const [name, setName] = useState(current);
  const [color, setColor] = useState(readSessionColor);
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) {
      return;
    }

    const close = (event: MouseEvent | KeyboardEvent) => {
      const outside =
        event instanceof MouseEvent &&
        event.target instanceof Node &&
        !box.current?.contains(event.target);

      if (outside || (event instanceof KeyboardEvent && event.key === "Escape")) {
        setOpen(false);
      }
    };

    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", close);

    return () => {
      document.removeEventListener("mousedown", close);
      document.removeEventListener("keydown", close);
    };
  }, [open]);

  const save = (event: FormEvent) => {
    event.preventDefault();

    if (name.trim() && name.trim() !== current) {
      signIn(name);
    } else {
      setOpen(false);
    }
  };

  return (
    <div ref={box} className="relative">
      {open && (
        <div className="absolute bottom-full left-0 right-0 mb-2 space-y-3 rounded-xl border border-line bg-white p-3 shadow-card">
          <form onSubmit={save} className="space-y-2">
            <label className="block text-xs text-ink-3" htmlFor="session-name">
              Your name
            </label>
            <input
              id="session-name"
              autoFocus
              value={name}
              onChange={(event) => setName(event.target.value)}
              placeholder="e.g. Dana Reyes"
              className={`${INPUT} w-full`}
            />
            <p className="text-[11px] leading-snug text-ink-3">
              Saved in this browser only. Your reviews and past decisions are kept under this name.
            </p>
            <div className="flex gap-2">
              <button
                type="submit"
                disabled={!name.trim()}
                className="flex-1 rounded-lg bg-ink py-1.5 text-xs font-medium text-cream hover:bg-ink-2 disabled:opacity-40"
              >
                {current ? "Switch" : "Sign in"}
              </button>
              {current && (
                <button
                  type="button"
                  onClick={signOut}
                  className="rounded-lg border border-line px-2.5 py-1.5 text-xs text-ink-2 hover:bg-cream-2"
                >
                  Sign out
                </button>
              )}
            </div>
          </form>
          {current && (
            <div className="space-y-2 border-t border-line pt-3">
              <span className="block text-xs text-ink-3">Avatar color</span>
              <div className="flex gap-1.5">
                {AVATAR_COLORS.map((option) => (
                  <button
                    key={option.value}
                    type="button"
                    title={option.name}
                    aria-label={option.name}
                    aria-pressed={color === option.value}
                    onClick={() => {
                      setColor(option.value);
                      saveSessionColor(option.value);
                    }}
                    style={{ backgroundColor: option.value }}
                    className={`size-6 rounded-full ${
                      color === option.value ? "ring-2 ring-ink ring-offset-2" : ""
                    }`}
                  />
                ))}
              </div>
            </div>
          )}
          <div className="border-t border-line pt-3">
            <RepoSettingsForm />
          </div>
        </div>
      )}
      <button
        type="button"
        onClick={() => {
          setName(current);
          setOpen(!open);
        }}
        aria-expanded={open}
        className="flex w-full items-center gap-2.5 rounded-lg px-2 py-1.5 text-left hover:bg-cream-2"
      >
        <span
          className={`grid size-7 shrink-0 place-items-center rounded-full text-[11px] font-medium ${
            current ? "bg-forest text-cream" : "border border-dashed border-ink-3 text-ink-3"
          }`}
        >
          {current ? initials(current) : "+"}
        </span>
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm">{current || "Set your name"}</span>
          <span className="block text-[11px] text-ink-3">
            {current ? "Signed in · switch" : "Not signed in"}
          </span>
        </span>
      </button>
    </div>
  );
}
