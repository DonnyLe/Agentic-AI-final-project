import { type RefObject, useRef } from "react";

/** A ref that always holds this render's `value`, for callbacks that outlive the render. */
export function useLatest<T>(value: T): RefObject<T> {
  const ref = useRef(value);
  ref.current = value;

  return ref;
}
