import { Cpu } from "lucide-react";

interface WordmarkProps {
  compact?: boolean;
}

export function Wordmark({ compact = false }: WordmarkProps) {
  return (
    <div className="flex items-center gap-2.5">
      <div
        className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-cyan-200 bg-cyan-50 text-cyan-700"
        aria-hidden="true"
      >
        <Cpu className="h-5 w-5" />
      </div>
      {!compact && (
        <div className="min-w-0">
          <div className="flex items-center gap-1.5">
            <span className="truncate text-sm font-semibold tracking-tight text-slate-900">
              IQBAL AI
            </span>
            <span className="rounded bg-cyan-50 px-1.5 py-0.5 text-[10px] font-medium text-cyan-700 ring-1 ring-cyan-200/80">
              v0.1
            </span>
          </div>
          <p className="truncate text-xs text-slate-500">
            Personal Digital Twin
          </p>
        </div>
      )}
    </div>
  );
}
