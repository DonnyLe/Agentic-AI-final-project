/** The model and policy version the app is running with. */
export function SetupInfo({ model, policyVersion }: { model: string; policyVersion: string }) {
  return (
    <div className="space-y-1 px-2 text-xs text-ink-3">
      <p className="flex justify-between gap-2">
        <span>Model</span>
        <span className="truncate font-mono text-ink-2" title={model}>
          {model}
        </span>
      </p>
      <p className="flex justify-between">
        <span>Policy</span>
        <span className="font-mono text-ink-2">{policyVersion}</span>
      </p>
    </div>
  );
}
