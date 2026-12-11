import { LogOut, Menu, RefreshCw, X } from "lucide-react";
import { useState, type ReactNode } from "react";
import { NavLink } from "react-router-dom";
import { NAV_ITEMS } from "../../data/navigation";
import type { SystemHealthSnapshot, UserProfile } from "../../types/api";
import { Wordmark } from "../brand/Wordmark";
import { Badge } from "../ui/Badge";
import { Button } from "../ui/Button";
import { StatusIndicator } from "../ui/StatusIndicator";

interface AppShellProps {
  health: SystemHealthSnapshot;
  isRefreshing: boolean;
  onRefreshHealth: () => void;
  user: UserProfile | null;
  onLogout: () => void;
  children: ReactNode;
}

export function AppShell({
  health,
  isRefreshing,
  onRefreshHealth,
  user,
  onLogout,
  children,
}: AppShellProps) {
  const [mobileOpen, setMobileOpen] = useState(false);

  const visibleNavItems = user
    ? NAV_ITEMS.filter((item) => item.allowedRoles.includes(user.role))
    : [];

  const renderNavLinks = (onNavigate?: () => void) => (
    <nav aria-label="Main navigation" className="space-y-1 px-3 py-4">
      {visibleNavItems.map((item) => {
        const Icon = item.icon;
        return (
          <NavLink
            key={item.id}
            to={item.path}
            end={item.path === "/"}
            onClick={onNavigate}
            className={({ isActive }) =>
              `group flex items-center justify-between rounded-lg px-3 py-2 text-sm font-medium transition-colors ${
                isActive
                  ? "bg-cyan-50 text-cyan-800 ring-1 ring-inset ring-cyan-200"
                  : "text-slate-600 hover:bg-slate-100 hover:text-slate-900"
              }`
            }
          >
            {({ isActive }) => (
              <>
                <span className="flex min-w-0 items-center gap-2.5">
                  <Icon
                    className={`h-4 w-4 shrink-0 ${
                      isActive
                        ? "text-cyan-600"
                        : "text-slate-400 group-hover:text-slate-600"
                    }`}
                    aria-hidden="true"
                  />
                  <span className="truncate">{item.label}</span>
                </span>
                {item.status !== "live" && (
                  <span className="ml-2 shrink-0 rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-medium text-slate-500">
                    Soon
                  </span>
                )}
              </>
            )}
          </NavLink>
        );
      })}
    </nav>
  );

  const renderAccountFooter = (onAction?: () => void) => (
    <div className="border-t border-slate-200 px-4 py-3.5">
      {user ? (
        <div className="space-y-3">
          <div className="flex items-center justify-between gap-2">
            <div className="min-w-0">
              <p className="truncate text-xs font-semibold text-slate-800">
                {user.display_name}
              </p>
              <p className="truncate text-[11px] text-slate-500">
                {user.email}
              </p>
            </div>
            <Badge variant="cyan">{user.role}</Badge>
          </div>
          <Button
            type="button"
            variant="secondary"
            onClick={() => {
              onAction?.();
              onLogout();
            }}
            className="w-full py-1.5 text-xs"
          >
            <LogOut className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Sign out</span>
          </Button>
        </div>
      ) : (
        <div className="text-xs text-slate-500">
          <p className="font-medium text-slate-700">Milestone 1.4</p>
          <p>Authentication &amp; RBAC</p>
        </div>
      )}
    </div>
  );

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900 lg:flex">
      {/* Desktop sidebar */}
      <aside className="hidden lg:flex lg:w-64 lg:shrink-0 lg:flex-col lg:border-r lg:border-slate-200 lg:bg-white">
        <div className="flex h-16 items-center border-b border-slate-200 px-5">
          <Wordmark />
        </div>
        <div className="flex-1 overflow-y-auto">{renderNavLinks()}</div>
        {renderAccountFooter()}
      </aside>

      {/* Mobile drawer */}
      {mobileOpen && (
        <div
          className="fixed inset-0 z-40 flex lg:hidden"
          role="dialog"
          aria-modal="true"
          aria-label="Mobile navigation"
        >
          <div
            className="fixed inset-0 bg-slate-900/30"
            onClick={() => setMobileOpen(false)}
          />
          <div className="relative z-50 flex w-72 max-w-[85vw] flex-col border-r border-slate-200 bg-white shadow-lg">
            <div className="flex h-16 items-center justify-between border-b border-slate-200 px-4">
              <Wordmark />
              <button
                type="button"
                onClick={() => setMobileOpen(false)}
                aria-label="Close navigation menu"
                className="rounded-lg p-1.5 text-slate-500 hover:bg-slate-100 hover:text-slate-800"
              >
                <X className="h-5 w-5" />
              </button>
            </div>
            <div className="flex-1 overflow-y-auto">
              {renderNavLinks(() => setMobileOpen(false))}
            </div>
            {renderAccountFooter(() => setMobileOpen(false))}
          </div>
        </div>
      )}

      {/* Main content column */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex min-h-16 flex-wrap items-center justify-between gap-3 border-b border-slate-200 bg-white/95 px-4 py-2.5 backdrop-blur-xs sm:px-6 lg:px-8">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => setMobileOpen(true)}
              aria-label="Open navigation menu"
              className="rounded-lg border border-slate-200 p-2 text-slate-600 hover:bg-slate-100 hover:text-slate-900 lg:hidden"
            >
              <Menu className="h-5 w-5" />
            </button>
            <div className="lg:hidden">
              <Wordmark />
            </div>
            <div className="hidden text-xs text-slate-500 lg:block">
              Personal Digital Twin Operating System
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <StatusIndicator label="API" state={health.backendState} />
            <StatusIndicator label="MongoDB" state={health.databaseState} />
            <Button
              type="button"
              variant="secondary"
              onClick={onRefreshHealth}
              disabled={isRefreshing}
              aria-label="Refresh system health"
              className="px-2.5 py-1.5 text-xs"
            >
              <RefreshCw
                className={`h-3.5 w-3.5 ${isRefreshing ? "animate-spin" : ""}`}
                aria-hidden="true"
              />
              <span>Refresh</span>
            </Button>
          </div>
        </header>

        <main className="mx-auto w-full max-w-6xl flex-1 px-4 py-6 sm:px-6 lg:px-8 lg:py-8">
          {children}
        </main>
      </div>
    </div>
  );
}
