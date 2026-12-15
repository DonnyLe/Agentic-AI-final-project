import { useState } from "react";

import { type Participant, type Role, ROLES } from "@/api/types.ts";
import { INPUT } from "@/components/classes.ts";
import { BUTTON } from "@/screens/meeting/buttons.ts";
import { isRole } from "@/screens/meeting/people.ts";

interface AddPersonFormProps {
  people: Participant[];
  onPeople: (people: Participant[]) => void;
}

/** Add someone at the laptop by name, role and what they own. */
export function AddPersonForm({ people, onPeople }: AddPersonFormProps) {
  const [adding, setAdding] = useState("");
  const [role, setRole] = useState<Role>("engineer");
  const [owns, setOwns] = useState("");

  const add = () => {
    const name = adding.trim().replaceAll("|", " ");

    if (name && !people.some((person) => person.name === name)) {
      onPeople([...people, { name, role, owns: owns.trim().replaceAll("|", " ") }]);
    }

    setAdding("");
    setOwns("");
  };

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        add();
      }}
      className="flex gap-1"
    >
      <input
        value={adding}
        onChange={(event) => setAdding(event.target.value)}
        placeholder="Add a person"
        className={`${INPUT} w-32`}
      />
      <select
        value={role}
        onChange={(event) => {
          const next = event.target.value;

          if (isRole(next)) {
            setRole(next);
          }
        }}
        className={INPUT}
      >
        {ROLES.map((option) => (
          <option key={option} value={option}>
            {option}
          </option>
        ))}
      </select>
      <input
        value={owns}
        onChange={(event) => setOwns(event.target.value)}
        placeholder="Owns (optional)"
        className={`${INPUT} w-32`}
      />
      <button
        type="submit"
        disabled={!adding.trim()}
        className={`${BUTTON} border-line bg-white text-ink-2 hover:border-ink-3`}
      >
        Add
      </button>
    </form>
  );
}
