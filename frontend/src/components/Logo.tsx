import { DitherField } from "@/components/DitherField.tsx";

export function Logo() {
  return (
    <div className="flex items-center gap-2.5">
      <div className="relative size-7 overflow-hidden rounded-lg bg-forest">
        <DitherField intensity={0.9} cell={2} className="absolute inset-0 size-full text-mint" />
      </div>
      <span className="text-[17px] font-semibold tracking-tight">Kangaroo</span>
    </div>
  );
}
