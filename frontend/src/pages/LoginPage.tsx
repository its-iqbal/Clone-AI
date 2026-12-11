import { LogOut, ShieldAlert } from "lucide-react";
import { Navigate, useLocation } from "react-router-dom";
import { LoginForm } from "../components/auth/LoginForm";
import { Wordmark } from "../components/brand/Wordmark";
import { Button } from "../components/ui/Button";
import { Card } from "../components/ui/Card";
import { useAuth } from "../hooks/useAuth";

export function LoginPage() {
  const { status, errorMessage, login, logout } = useAuth();
  const location = useLocation();
  const fromPath =
    (location.state as { from?: { pathname?: string } } | null)?.from
      ?.pathname || "/";

  if (status === "authenticated") {
    return <Navigate to={fromPath} replace />;
  }

  return (
    <div className="flex min-h-screen flex-col items-center justify-center bg-slate-50 px-4 py-12">
      <div className="w-full max-w-md space-y-6">
        <div className="flex justify-center">
          <Wordmark />
        </div>

        {status === "unauthorized" ? (
          <Card className="p-6 sm:p-7">
            <div className="flex items-start gap-3">
              <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg border border-rose-200 bg-rose-50 text-rose-700">
                <ShieldAlert className="h-5 w-5" aria-hidden="true" />
              </div>
              <div className="space-y-3">
                <div>
                  <h1 className="text-lg font-semibold text-slate-900">
                    Account Not Provisioned
                  </h1>
                  <p className="mt-1 text-sm text-slate-600">
                    {errorMessage ??
                      "Your Firebase account does not have an active IQBAL AI application record."}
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
        ) : (
          <Card className="p-6 sm:p-7">
            <div className="mb-5">
              <h1 className="text-xl font-semibold tracking-tight text-slate-900">
                Sign in to IQBAL AI
              </h1>
              <p className="mt-1 text-sm text-slate-600">
                Authenticate with your invited account to continue.
              </p>
            </div>
            <LoginForm onSubmit={login} externalError={errorMessage} />
          </Card>
        )}
      </div>
    </div>
  );
}
