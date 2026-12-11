import { AlertTriangle, LogOut, RefreshCw, ShieldAlert } from "lucide-react";
import type { ReactNode } from "react";
import { Link, Navigate, useLocation } from "react-router-dom";
import { useAuth } from "../../hooks/useAuth";
import type { UserRole } from "../../types/api";
import { Button } from "../ui/Button";
import { Card } from "../ui/Card";

interface ProtectedRouteProps {
  children: ReactNode;
  allowedRoles?: UserRole[];
}

export function ProtectedRoute({
  children,
  allowedRoles,
}: ProtectedRouteProps) {
  const { status, user, errorMessage, logout, refreshProfile } = useAuth();
  const location = useLocation();

  if (status === "loading") {
    return (
      <div className="flex min-h-[60vh] items-center justify-center px-4">
        <Card className="w-full max-w-md p-6 text-center">
          <div className="mx-auto h-6 w-6 animate-spin rounded-full border-2 border-cyan-600 border-t-transparent" />
          <p className="mt-3 text-sm font-medium text-slate-700">
            Verifying session...
          </p>
        </Card>
      </div>
    );
  }

  if (status === "unauthenticated") {
    return <Navigate to="/login" replace state={{ from: location }} />;
  }

  if (status === "unauthorized") {
    return (
      <div className="flex min-h-[60vh] items-center justify-center px-4">
        <Card className="w-full max-w-md p-6">
          <div className="flex items-start gap-3">
            <ShieldAlert
              className="mt-0.5 h-5 w-5 shrink-0 text-rose-600"
              aria-hidden="true"
            />
            <div className="space-y-3">
              <div>
                <h1 className="text-lg font-semibold text-slate-900">
                  Access Denied
                </h1>
                <p className="mt-1 text-sm text-slate-600">
                  {errorMessage ??
                    "Your account is not provisioned or active for IQBAL AI."}
                </p>
              </div>
              <Button
                type="button"
                variant="secondary"
                onClick={() => void logout()}
              >
                <LogOut className="h-4 w-4" aria-hidden="true" />
                <span>Sign out</span>
              </Button>
            </div>
          </div>
        </Card>
      </div>
    );
  }

  if (status === "error" || !user) {
    return (
      <div className="flex min-h-[60vh] items-center justify-center px-4">
        <Card className="w-full max-w-md p-6">
          <div className="flex items-start gap-3">
            <AlertTriangle
              className="mt-0.5 h-5 w-5 shrink-0 text-amber-600"
              aria-hidden="true"
            />
            <div className="space-y-3">
              <div>
                <h1 className="text-lg font-semibold text-slate-900">
                  Session Verification Failed
                </h1>
                <p className="mt-1 text-sm text-slate-600">
                  {errorMessage ??
                    "Unable to verify your permissions with the backend API."}
                </p>
              </div>
              <div className="flex flex-wrap gap-2">
                <Button
                  type="button"
                  variant="primary"
                  onClick={() => void refreshProfile()}
                >
                  <RefreshCw className="h-4 w-4" aria-hidden="true" />
                  <span>Retry</span>
                </Button>
                <Button
                  type="button"
                  variant="secondary"
                  onClick={() => void logout()}
                >
                  <LogOut className="h-4 w-4" aria-hidden="true" />
                  <span>Sign out</span>
                </Button>
              </div>
            </div>
          </div>
        </Card>
      </div>
    );
  }

  if (allowedRoles && !allowedRoles.includes(user.role)) {
    return (
      <Card className="p-6">
        <div className="flex items-start gap-3">
          <ShieldAlert
            className="mt-0.5 h-5 w-5 shrink-0 text-rose-600"
            aria-hidden="true"
          />
          <div className="space-y-3">
            <div>
              <h1 className="text-lg font-semibold text-slate-900">
                403 — Insufficient Permissions
              </h1>
              <p className="mt-1 text-sm text-slate-600">
                Your current role (
                <span className="font-medium text-slate-800">{user.role}</span>)
                does not have access to this section. Authorization is enforced
                server-side.
              </p>
            </div>
            <Link to="/">
              <Button type="button" variant="secondary">
                Return to Overview
              </Button>
            </Link>
          </div>
        </div>
      </Card>
    );
  }

  return <>{children}</>;
}
