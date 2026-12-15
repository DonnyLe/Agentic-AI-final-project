import { useEffect, useState } from "react";

const FRAMES = ["⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"];

export function Spinner({ className = "" }: { className?: string }) {
  const [frame, setFrame] = useState(0);

  useEffect(() => {
    const timer = window.setInterval(() => setFrame((f) => (f + 1) % FRAMES.length), 80);

    return () => window.clearInterval(timer);
  }, []);

  return (
    <span aria-hidden="true" className={`font-mono ${className}`}>
      {FRAMES[frame]}
    </span>
  );
}
