import { CheckCircle2, Clock } from "lucide-react";
import { Link } from "react-router-dom";
import type { NavItemConfig } from "../data/navigation";
import { Badge } from "../components/ui/Badge";
import { Button } from "../components/ui/Button";
import { Card } from "../components/ui/Card";

interface PlaceholderPageProps {
  item: NavItemConfig;
}

export function PlaceholderPage({ item }: PlaceholderPageProps) {
  const Icon = item.icon;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <div className="flex h-11 w-11 items-center justify-center rounded-xl border border-cyan-200 bg-cyan-50 text-cyan-700">
            <Icon className="h-5 w-5" aria-hidden="true" />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <h1 className="text-2xl font-semibold tracking-tight text-slate-900">
                {item.label}
              </h1>
              <Badge variant="neutral">{item.milestone}</Badge>
            </div>
            <p className="mt-0.5 text-sm text-slate-600">{item.summary}</p>
          </div>
        </div>
      </div>

      <Card className="p-6">
        <div className="flex items-start gap-3">
          <Clock
            className="mt-0.5 h-5 w-5 shrink-0 text-cyan-600"
            aria-hidden="true"
          />
          <div className="space-y-4">
            <div>
              <h2 className="text-base font-semibold text-slate-900">
                Planned Module — Not Yet Active
              </h2>
              <p className="mt-1 text-sm text-slate-600">
                This section is a structural placeholder for{" "}
                <span className="font-medium text-slate-800">
                  {item.milestone}
                </span>
                . Backend endpoints and persistence for {item.label} have not
                been implemented yet.
              </p>
            </div>

            {item.plannedCapabilities && item.plannedCapabilities.length > 0 && (
              <div className="space-y-2">
                <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                  Planned Capabilities
                </h3>
                <ul className="space-y-2">
                  {item.plannedCapabilities.map((capability) => (
                    <li
                      key={capability}
                      className="flex items-start gap-2 text-sm text-slate-700"
                    >
                      <CheckCircle2
                        className="mt-0.5 h-4 w-4 shrink-0 text-cyan-600"
                        aria-hidden="true"
                      />
                      <span>{capability}</span>
                    </li>
                  ))}
                </ul>
              </div>
            )}

            <div className="pt-2">
              <Link to="/">
                <Button type="button" variant="secondary">
                  Return to Overview
                </Button>
              </Link>
            </div>
          </div>
        </div>
      </Card>
    </div>
  );
}
