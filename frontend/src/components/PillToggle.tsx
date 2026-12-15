/** A row of pill buttons; the one matching `value` is filled. */
export function PillToggle<T extends string | boolean>({
  options,
  value,
  onChange,
  label = String,
}: {
  options: readonly T[];
  value: T;
  onChange: (option: T) => void;
  label?: (option: T) => string;
}) {
  return (
    <>
      {options.map((option) => (
        <button
          key={String(option)}
          type="button"
          onClick={() => onChange(option)}
          className={`rounded-full border px-3 py-1 text-xs ${
            option === value
              ? "border-ink bg-ink text-cream"
              : "border-line bg-white text-ink-2 hover:border-ink-3"
          }`}
        >
          {label(option)}
        </button>
      ))}
    </>
  );
}
