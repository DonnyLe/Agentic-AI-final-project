import { Notice } from "@/components/Notice.tsx";

/** An error notice with room around it. */
export function ErrorBanner({
  message,
  className = "p-6",
}: {
  message: string;
  className?: string;
}) {
  return (
    <div className={className}>
      <Notice tone="error">{message}</Notice>
    </div>
  );
}
