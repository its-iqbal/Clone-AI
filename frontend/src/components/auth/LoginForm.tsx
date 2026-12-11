import { AlertCircle, Lock, LogIn } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Button } from "../ui/Button";

interface LoginFormProps {
  onSubmit: (email: string, password: string) => Promise<void>;
  externalError?: string | null;
}

export function LoginForm({ onSubmit, externalError = null }: LoginFormProps) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [localError, setLocalError] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);

  const displayedError = localError ?? externalError;

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const trimmedEmail = email.trim();
    if (!trimmedEmail || !password) {
      setLocalError("Please enter both your email and password.");
      return;
    }

    setLocalError(null);
    setIsSubmitting(true);
    try {
      await onSubmit(trimmedEmail, password);
    } catch (error) {
      setLocalError(
        error instanceof Error
          ? error.message
          : "Authentication failed. Please try again."
      );
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <form onSubmit={handleSubmit} className="space-y-4" noValidate>
      {displayedError && (
        <div
          role="alert"
          className="flex items-start gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2.5 text-xs text-rose-700"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{displayedError}</span>
        </div>
      )}

      <div>
        <label
          htmlFor="login-email"
          className="block text-xs font-medium text-slate-700"
        >
          Email address
        </label>
        <input
          id="login-email"
          type="email"
          autoComplete="email"
          required
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          placeholder="you@example.com"
          className="mt-1.5 w-full rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-cyan-600 focus:outline-none"
        />
      </div>

      <div>
        <label
          htmlFor="login-password"
          className="block text-xs font-medium text-slate-700"
        >
          Password
        </label>
        <input
          id="login-password"
          type="password"
          autoComplete="current-password"
          required
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          placeholder="Enter your password"
          className="mt-1.5 w-full rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-cyan-600 focus:outline-none"
        />
      </div>

      <Button type="submit" disabled={isSubmitting} className="w-full">
        <LogIn className="h-4 w-4" aria-hidden="true" />
        <span>{isSubmitting ? "Signing in..." : "Sign in"}</span>
      </Button>

      <div className="flex items-start gap-2 rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs text-slate-600">
        <Lock className="mt-0.5 h-3.5 w-3.5 shrink-0 text-cyan-700" aria-hidden="true" />
        <p>
          Access to IQBAL AI is invitation-only. Accounts must be provisioned by
          the owner before sign-in grants access.
        </p>
      </div>
    </form>
  );
}
