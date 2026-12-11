import {
  AlertCircle,
  FileCheck2,
  Filter,
  Info,
  RefreshCw,
} from "lucide-react";
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Badge, type BadgeVariant } from "../components/ui/Badge";
import { Button } from "../components/ui/Button";
import { Card } from "../components/ui/Card";
import { useAuth } from "../hooks/useAuth";
import { apiClient } from "../services/apiClient";
import type { AuditLogRecord, AuditOutcome } from "../types/api";

const PAGE_LIMIT = 25;

const OUTCOME_VARIANTS: Record<AuditOutcome, BadgeVariant> = {
  SUCCESS: "success",
  DENIED: "warning",
  ERROR: "error",
};

export function AuditLogsPage() {
  const { user, getAccessToken } = useAuth();
  const [logs, setLogs] = useState<AuditLogRecord[]>([]);
  const [total, setTotal] = useState(0);
  const [skip, setSkip] = useState(0);
  const [isLoading, setIsLoading] = useState(true);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const [actionFilter, setActionFilter] = useState("");
  const [outcomeFilter, setOutcomeFilter] = useState<AuditOutcome | "">("");
  const [resourceFilter, setResourceFilter] = useState("");

  const [appliedFilters, setAppliedFilters] = useState<{
    action: string;
    outcome: AuditOutcome | "";
    resource_type: string;
  }>({ action: "", outcome: "", resource_type: "" });

  const loadLogs = useCallback(async () => {
    setIsLoading(true);
    setErrorMessage(null);
    const token = await getAccessToken();
    if (!token) {
      setIsLoading(false);
      setErrorMessage("Authentication token is unavailable.");
      return;
    }

    const res = await apiClient.listAuditLogs(token, {
      limit: PAGE_LIMIT,
      skip,
      action: appliedFilters.action || undefined,
      outcome: appliedFilters.outcome || undefined,
      resource_type: appliedFilters.resource_type || undefined,
    });
    if (res.ok && res.data) {
      setLogs(res.data.items);
      setTotal(res.data.total);
    } else {
      setErrorMessage(res.errorMessage ?? "Unable to load audit logs.");
    }
    setIsLoading(false);
  }, [getAccessToken, skip, appliedFilters]);

  useEffect(() => {
    void loadLogs();
  }, [loadLogs]);

  const handleApplyFilters = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setSkip(0);
    setAppliedFilters({
      action: actionFilter.trim().toUpperCase(),
      outcome: outcomeFilter,
      resource_type: resourceFilter.trim().toLowerCase(),
    });
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <div className="flex h-11 w-11 items-center justify-center rounded-xl border border-cyan-200 bg-cyan-50 text-cyan-700">
            <FileCheck2 className="h-5 w-5" aria-hidden="true" />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <h1 className="text-2xl font-semibold tracking-tight text-slate-900">
                Audit Logs
              </h1>
              <Badge variant="neutral">Read-Only</Badge>
            </div>
            <p className="mt-0.5 text-sm text-slate-600">
              Append-only security and operational event history.
            </p>
          </div>
        </div>
        <Button
          type="button"
          variant="secondary"
          onClick={() => void loadLogs()}
          disabled={isLoading}
        >
          <RefreshCw
            className={`h-4 w-4 ${isLoading ? "animate-spin" : ""}`}
            aria-hidden="true"
          />
          <span>Refresh</span>
        </Button>
      </div>

      {user?.role === "REVIEWER" && (
        <div
          role="status"
          className="flex items-start gap-3 rounded-xl border border-cyan-200 bg-cyan-50/70 p-4 text-sm text-cyan-900"
        >
          <Info
            className="mt-0.5 h-4 w-4 shrink-0 text-cyan-700"
            aria-hidden="true"
          />
          <div>
            <p className="font-medium">Sanitized Read-Only Audit View</p>
            <p className="mt-0.5 text-xs text-cyan-800">
              Personal identifiers, IP addresses, and private or confidential
              metadata are redacted server-side for REVIEWER accounts.
            </p>
          </div>
        </div>
      )}

      {/* Filter Bar */}
      <Card className="p-4">
        <form
          onSubmit={handleApplyFilters}
          className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4"
        >
          <div>
            <label
              htmlFor="audit-action-filter"
              className="block text-xs font-medium text-slate-700"
            >
              Action
            </label>
            <input
              id="audit-action-filter"
              type="text"
              value={actionFilter}
              onChange={(e) => setActionFilter(e.target.value)}
              placeholder="e.g. USER_PROVISION"
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900 focus:border-cyan-600 focus:outline-none"
            />
          </div>

          <div>
            <label
              htmlFor="audit-outcome-filter"
              className="block text-xs font-medium text-slate-700"
            >
              Outcome
            </label>
            <select
              id="audit-outcome-filter"
              value={outcomeFilter}
              onChange={(e) =>
                setOutcomeFilter(e.target.value as AuditOutcome | "")
              }
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900 focus:border-cyan-600 focus:outline-none"
            >
              <option value="">All Outcomes</option>
              <option value="SUCCESS">SUCCESS</option>
              <option value="DENIED">DENIED</option>
              <option value="ERROR">ERROR</option>
            </select>
          </div>

          <div>
            <label
              htmlFor="audit-resource-filter"
              className="block text-xs font-medium text-slate-700"
            >
              Resource Type
            </label>
            <select
              id="audit-resource-filter"
              value={resourceFilter}
              onChange={(e) => setResourceFilter(e.target.value)}
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900 focus:border-cyan-600 focus:outline-none"
            >
              <option value="">All Resources</option>
              <option value="user">user</option>
              <option value="document">document</option>
              <option value="conversation">conversation</option>
              <option value="system">system</option>
            </select>
          </div>

          <div className="flex items-end">
            <Button type="submit" variant="primary" className="w-full">
              <Filter className="h-4 w-4" aria-hidden="true" />
              <span>Apply Filters</span>
            </Button>
          </div>
        </form>
      </Card>

      {errorMessage && (
        <div
          role="alert"
          className="flex items-start gap-2 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{errorMessage}</span>
        </div>
      )}

      <Card className="overflow-hidden">
        <div className="flex items-center justify-between border-b border-slate-200 px-5 py-3.5">
          <h2 className="text-sm font-semibold text-slate-900">
            Events ({total})
          </h2>
          <span className="text-xs text-slate-500">
            Immutable append-only log
          </span>
        </div>

        {isLoading ? (
          <div className="p-8 text-center text-sm text-slate-500">
            Loading audit logs...
          </div>
        ) : logs.length === 0 ? (
          <div className="p-8 text-center text-sm text-slate-500">
            No audit events match the current filters.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
              <thead className="bg-slate-50 font-semibold uppercase tracking-wider text-slate-500">
                <tr>
                  <th className="px-4 py-3">Timestamp</th>
                  <th className="px-4 py-3">Action</th>
                  <th className="px-4 py-3">Outcome</th>
                  <th className="px-4 py-3">Actor Role</th>
                  <th className="px-4 py-3">Resource</th>
                  <th className="px-4 py-3">Metadata</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200 bg-white">
                {logs.map((entry) => (
                  <tr key={entry.id} className="align-top">
                    <td className="whitespace-nowrap px-4 py-3 text-slate-600">
                      {new Date(entry.timestamp).toLocaleString()}
                    </td>
                    <td className="px-4 py-3 font-mono font-medium text-slate-900">
                      {entry.action}
                    </td>
                    <td className="px-4 py-3">
                      <Badge variant={OUTCOME_VARIANTS[entry.outcome]}>
                        {entry.outcome}
                      </Badge>
                    </td>
                    <td className="px-4 py-3 text-slate-700">
                      {entry.actor_role}
                    </td>
                    <td className="px-4 py-3 text-slate-700">
                      <span>{entry.resource_type}</span>
                      {entry.resource_id && (
                        <span className="ml-1 font-mono text-[11px] text-slate-500">
                          ({entry.resource_id})
                        </span>
                      )}
                    </td>
                    <td className="px-4 py-3 font-mono text-[11px] text-slate-600">
                      {Object.keys(entry.metadata).length > 0
                        ? JSON.stringify(entry.metadata)
                        : "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {total > PAGE_LIMIT && (
          <div className="flex items-center justify-between border-t border-slate-200 px-5 py-3 text-xs text-slate-600">
            <span>
              Showing {skip + 1}–{Math.min(skip + PAGE_LIMIT, total)} of {total}
            </span>
            <div className="flex gap-2">
              <Button
                type="button"
                variant="secondary"
                disabled={skip === 0 || isLoading}
                onClick={() => setSkip(Math.max(0, skip - PAGE_LIMIT))}
                className="px-2.5 py-1 text-xs"
              >
                Previous
              </Button>
              <Button
                type="button"
                variant="secondary"
                disabled={skip + PAGE_LIMIT >= total || isLoading}
                onClick={() => setSkip(skip + PAGE_LIMIT)}
                className="px-2.5 py-1 text-xs"
              >
                Next
              </Button>
            </div>
          </div>
        )}
      </Card>
    </div>
  );
}
