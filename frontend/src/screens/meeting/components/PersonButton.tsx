import type { Participant } from "@/api/types.ts";
import { BUTTON } from "@/screens/meeting/buttons.ts";
import { describe, roleTag } from "@/screens/meeting/people.ts";

interface PersonButtonProps {
  person: Participant;
  /** Its number key, from 1. */
  number: number;
  holding: boolean;
  /** During an approval call holding answers the call instead of talking. */
  answering: boolean;
  disabled: boolean;
  removable: boolean;
  onHold: () => void;
  onLetGo: () => void;
  onRemove: () => void;
}

/** One person's push-to-talk button, with a remove button on hover. */
export function PersonButton({
  person,
  number,
  holding,
  answering,
  disabled,
  removable,
  onHold,
  onLetGo,
  onRemove,
}: PersonButtonProps) {
  return (
    <span className="group relative" title={describe(person)}>
      <button
        type="button"
        disabled={disabled}
        onPointerDown={(event) => {
          event.currentTarget.setPointerCapture(event.pointerId);
          onHold();
        }}
        onPointerUp={onLetGo}
        onPointerCancel={onLetGo}
        className={`${BUTTON} ${
          holding
            ? "border-bad bg-bad text-white"
            : "border-line bg-white text-ink hover:border-ink-3"
        }`}
      >
        <span className={`mr-1.5 text-[11px] ${holding ? "text-white/70" : "text-ink-3"}`}>
          {number}
        </span>
        {holding ? `${person.name} · ${answering ? "answering" : "talking"}` : person.name}
        <span className={`ml-1.5 text-[11px] ${holding ? "text-white/70" : "text-ink-3"}`}>
          {roleTag(person)}
        </span>
      </button>
      {removable && (
        <button
          type="button"
          aria-label={`Remove ${person.name}`}
          onClick={onRemove}
          className="absolute -top-1.5 -right-1.5 hidden size-4 rounded-full bg-ink-3 text-[10px] leading-4 text-white group-hover:block"
        >
          ×
        </button>
      )}
    </span>
  );
}
