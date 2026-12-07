import type { ConnectivityState } from "../../types/api";
import { Badge, type BadgeVariant } from "./Badge";

const STATE_CONFIG: Record<
  ConnectivityState,
  { label: string; variant: BadgeVariant; dotClass: string }
> = {
  loading: {
    label: "Checking",
    variant: "neutral",
    dotClass: "bg-slate-400",
  },
  connected: {
    label: "Connected",
    variant: "success",
    dotClass: "bg-emerald-500",
  },
  degraded: {
    label: "Degraded",
    variant: "warning",
    dotClass: "bg-amber-500",
  },
  offline: {
    label: "Offline",
    variant: "error",
    dotClass: "bg-rose-500",
  },
};

interface StatusIndicatorProps {
  label: string;
  state: ConnectivityState;
}

export function StatusIndicator({ label, state }: StatusIndicatorProps) {
  const cfg = STATE_CONFIG[state];
  return (
    <Badge variant={cfg.variant}>
      <span
        className={`h-1.5 w-1.5 rounded-full ${cfg.dotClass}`}
        aria-hidden="true"
      />
      <span>
        {label}: {cfg.label}
      </span>
    </Badge>
  );
}
