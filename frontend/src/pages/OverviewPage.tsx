import {
  Activity,
  ArrowRight,
  BookOpen,
  Bot,
  Brain,
  Database,
  MessageSquare,
  Server,
} from "lucide-react";
import { Link } from "react-router-dom";
import type { SystemHealthSnapshot } from "../types/api";
import { Badge } from "../components/ui/Badge";
import { Button } from "../components/ui/Button";
import { Card } from "../components/ui/Card";
import { StatusIndicator } from "../components/ui/StatusIndicator";

interface OverviewPageProps {
  health: SystemHealthSnapshot;
  isRefreshing: boolean;
  onRefreshHealth: () => void;
}

const PREVIEW_METRICS = [
  {
    label: "Knowledge",
    value: "—",
    note: "Document ingestion & RAG arrive in Phase 2",
    icon: BookOpen,
  },
  {
    label: "Memories",
    value: "—",
    note: "Hybrid long-term memory arrives in Phase 3",
    icon: Brain,
  },
  {
    label: "Conversations",
    value: "—",
    note: "Persistent AI Chat arrives in Milestone 1.5",
    icon: MessageSquare,
  },
  {
    label: "Active Agents",
    value: "—",
    note: "HITL read/draft agents arrive in Phase 5",
    icon: Bot,
  },
] as const;

const DEMO_ACTIVITY = [
  {
    id: "demo-1",
    title: "System Foundation Initialized",
    detail: "FastAPI modular monolith and MongoDB AsyncMongoClient ready.",
    tag: "Demo Preview",
  },
  {
    id: "demo-2",
    title: "Epistemic Honesty Policy Active",
    detail: "Three-tier verification rules documented for Phase 2+ RAG & Memory.",
    tag: "Demo Preview",
  },
  {
    id: "demo-3",
    title: "Authentication & RBAC Pending",
    detail: "Firebase Auth Emulator & server-side roles scheduled for Milestone 1.4.",
    tag: "Demo Preview",
  },
] as const;

export function OverviewPage({
  health,
  isRefreshing,
  onRefreshHealth,
}: OverviewPageProps) {
  return (
    <div className="space-y-6">
      {/* Welcome Hero */}
      <Card className="p-6 sm:p-8">
        <div className="flex flex-col gap-5 sm:flex-row sm:items-center sm:justify-between">
          <div className="max-w-2xl space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant="cyan">Personal Digital Twin</Badge>
              <Badge variant="neutral">Milestone 1.3</Badge>
            </div>
            <h1 className="text-2xl font-semibold tracking-tight text-slate-900 sm:text-3xl">
              Welcome to IQBAL AI
            </h1>
            <p className="text-sm leading-relaxed text-slate-600 sm:text-base">
              A personal AI operating system designed to represent its owner
              with verified knowledge, structured long-term memory, explicit
              epistemic honesty, and strict server-side access controls.
            </p>
          </div>
          <div className="shrink-0">
            <Link to="/chat">
              <Button type="button" variant="primary" className="w-full sm:w-auto">
                <MessageSquare className="h-4 w-4" aria-hidden="true" />
                <span>Open AI Chat</span>
                <ArrowRight className="h-4 w-4" aria-hidden="true" />
              </Button>
            </Link>
          </div>
        </div>
      </Card>

      {/* Live System Connectivity */}
      <section aria-labelledby="connectivity-heading" className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2
            id="connectivity-heading"
            className="text-sm font-semibold uppercase tracking-wider text-slate-500"
          >
            Live System Connectivity
          </h2>
          {health.lastCheckedAt && (
            <span className="text-xs text-slate-500">
              Last checked: {health.lastCheckedAt}
            </span>
          )}
        </div>

        <div className="grid gap-4 md:grid-cols-2">
          <Card className="p-5">
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-center gap-3">
                <div className="flex h-10 w-10 items-center justify-center rounded-lg border border-slate-200 bg-slate-50 text-cyan-700">
                  <Server className="h-5 w-5" aria-hidden="true" />
                </div>
                <div>
                  <h3 className="text-sm font-semibold text-slate-900">
                    Backend API (FastAPI)
                  </h3>
                  <p className="text-xs text-slate-500">
                    GET /api/v1/health
                  </p>
                </div>
              </div>
              <StatusIndicator label="Backend" state={health.backendState} />
            </div>
            <p className="mt-4 text-sm text-slate-600">{health.backendMessage}</p>
            {health.appEnv && (
              <p className="mt-2 text-xs text-slate-500">
                Environment:{" "}
                <span className="font-medium text-slate-700">
                  {health.appEnv}
                </span>
              </p>
            )}
          </Card>

          <Card className="p-5">
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-center gap-3">
                <div className="flex h-10 w-10 items-center justify-center rounded-lg border border-slate-200 bg-slate-50 text-cyan-700">
                  <Database className="h-5 w-5" aria-hidden="true" />
                </div>
                <div>
                  <h3 className="text-sm font-semibold text-slate-900">
                    Database (MongoDB)
                  </h3>
                  <p className="text-xs text-slate-500">
                    GET /api/v1/health/db
                  </p>
                </div>
              </div>
              <StatusIndicator label="MongoDB" state={health.databaseState} />
            </div>
            <p className="mt-4 text-sm text-slate-600">
              {health.databaseMessage}
            </p>
            <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-xs text-slate-500">
              <span>
                Correlation ID:{" "}
                <code className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[11px] text-slate-700">
                  {health.correlationId ?? "Unavailable"}
                </code>
              </span>
              <button
                type="button"
                onClick={onRefreshHealth}
                disabled={isRefreshing}
                className="font-medium text-cyan-700 hover:text-cyan-800 disabled:opacity-50"
              >
                {isRefreshing ? "Checking..." : "Re-check"}
              </button>
            </div>
          </Card>
        </div>
      </section>

      {/* Overview Metric Cards (Honest Placeholders) */}
      <section aria-labelledby="modules-heading" className="space-y-3">
        <div className="flex items-center justify-between gap-2">
          <h2
            id="modules-heading"
            className="text-sm font-semibold uppercase tracking-wider text-slate-500"
          >
            Module Overview
          </h2>
          <span className="text-xs text-slate-500">
            Placeholder counters until backend modules are enabled
          </span>
        </div>

        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          {PREVIEW_METRICS.map((metric) => {
            const Icon = metric.icon;
            return (
              <Card key={metric.label} className="p-5">
                <div className="flex items-center justify-between">
                  <span className="text-sm font-medium text-slate-600">
                    {metric.label}
                  </span>
                  <Icon className="h-4 w-4 text-cyan-600" aria-hidden="true" />
                </div>
                <div className="mt-3 flex items-baseline justify-between gap-2">
                  <span className="text-2xl font-semibold text-slate-900">
                    {metric.value}
                  </span>
                  <Badge variant="neutral">Upcoming</Badge>
                </div>
                <p className="mt-2 text-xs text-slate-500">{metric.note}</p>
              </Card>
            );
          })}
        </div>
      </section>

      {/* Recent Activity (Clearly Marked Demo Preview) */}
      <section aria-labelledby="activity-heading" className="space-y-3">
        <div className="flex items-center justify-between gap-2">
          <h2
            id="activity-heading"
            className="text-sm font-semibold uppercase tracking-wider text-slate-500"
          >
            Recent Activity
          </h2>
          <Badge variant="warning">Demo Preview Data</Badge>
        </div>
        <Card className="divide-y divide-slate-200">
          {DEMO_ACTIVITY.map((entry) => (
            <div
              key={entry.id}
              className="flex flex-col gap-2 p-4 sm:flex-row sm:items-center sm:justify-between"
            >
              <div className="flex items-start gap-3">
                <Activity
                  className="mt-0.5 h-4 w-4 shrink-0 text-cyan-600"
                  aria-hidden="true"
                />
                <div>
                  <p className="text-sm font-medium text-slate-900">
                    {entry.title}
                  </p>
                  <p className="text-xs text-slate-500">{entry.detail}</p>
                </div>
              </div>
              <Badge variant="neutral" className="self-start sm:self-center">
                {entry.tag}
              </Badge>
            </div>
          ))}
        </Card>
      </section>
    </div>
  );
}
