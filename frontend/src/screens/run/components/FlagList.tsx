import { FLAG_TEXT } from "@/screens/run/trace.ts";

export function FlagList({ flags }: { flags: string[] }) {
  if (flags.length === 0) {
    return null;
  }

  return (
    <div className="mt-4 space-y-1">
      {flags.map((flag) => (
        <p key={flag} className="rounded-md bg-hold-bg px-2 py-1 text-xs text-hold">
          {FLAG_TEXT.get(flag) ?? flag}
        </p>
      ))}
    </div>
  );
}
