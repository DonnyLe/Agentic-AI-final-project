import { createContext } from "react";

export interface Meeting {
  id: string;
  live: boolean;
  /** Live with no case: it starts from an empty ticket board. */
  blank: boolean;
}

export interface MeetingRoom {
  meetingId: string;
  /** Everyone at the laptop: who a spoken prompt may be put to. */
  people: string[];
  /** The run Kangaroo is asking about out loud on its own, if any. */
  autoTarget: string | null;
  /** The auto-asked call ended, or couldn't start. */
  autoDone: () => void;
  /** Who last held their name button during the current approval call, if anyone. */
  answerer: () => string | null;
  /** Told when an approver is on a spoken call, so the meeting mic can pause meanwhile. */
  setInCall: (active: boolean) => void;
}

export const RoomContext = createContext<MeetingRoom>({
  meetingId: "",
  people: [],
  autoTarget: null,
  autoDone: () => undefined,
  answerer: () => null,
  setInCall: () => undefined,
});
