import {
  AlertCircle,
  CheckCircle2,
  Pencil,
  RefreshCw,
  ShieldCheck,
  UserPlus,
} from "lucide-react";
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Badge } from "../components/ui/Badge";
import { Button } from "../components/ui/Button";
import { Card } from "../components/ui/Card";
import { useAuth } from "../hooks/useAuth";
import { apiClient } from "../services/apiClient";
import type { AssignableRole, UserProfile } from "../types/api";

const PAGE_LIMIT = 20;

export function UsersPage() {
  const { getAccessToken } = useAuth();
  const [users, setUsers] = useState<UserProfile[]>([]);
  const [total, setTotal] = useState(0);
  const [skip, setSkip] = useState(0);
  const [isLoading, setIsLoading] = useState(true);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [successMessage, setSuccessMessage] = useState<string | null>(null);

  // Provisioning form state
  const [firebaseUid, setFirebaseUid] = useState("");
  const [email, setEmail] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [role, setRole] = useState<AssignableRole>("GUEST");
  const [canVoice, setCanVoice] = useState(false);
  const [canAvatar, setCanAvatar] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);

  // Inline profile editor state
  const [editingUserId, setEditingUserId] = useState<string | null>(null);
  const [editDisplayName, setEditDisplayName] = useState("");
  const [editVoice, setEditVoice] = useState(false);
  const [editAvatar, setEditAvatar] = useState(false);
  const [busyUserId, setBusyUserId] = useState<string | null>(null);

  const loadUsers = useCallback(async () => {
    setIsLoading(true);
    setErrorMessage(null);
    const token = await getAccessToken();
    if (!token) {
      setIsLoading(false);
      setErrorMessage("Authentication token is unavailable.");
      return;
    }

    const res = await apiClient.listUsers(token, { limit: PAGE_LIMIT, skip });
    if (res.ok && res.data) {
      setUsers(res.data.items);
      setTotal(res.data.total);
    } else {
      setErrorMessage(res.errorMessage ?? "Unable to load provisioned users.");
    }
    setIsLoading(false);
  }, [getAccessToken, skip]);

  useEffect(() => {
    void loadUsers();
  }, [loadUsers]);

  const handleProvision = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setErrorMessage(null);
    setSuccessMessage(null);

    if (!firebaseUid.trim() || !email.trim() || !displayName.trim()) {
      setErrorMessage("Firebase UID, email, and display name are required.");
      return;
    }

    const token = await getAccessToken();
    if (!token) {
      setErrorMessage("Authentication token is unavailable.");
      return;
    }

    setIsSubmitting(true);
    const res = await apiClient.provisionUser(token, {
      firebase_uid: firebaseUid.trim(),
      email: email.trim(),
      display_name: displayName.trim(),
      role,
      can_access_cloned_voice: canVoice,
      can_access_avatar: canAvatar,
    });
    setIsSubmitting(false);

    if (!res.ok || !res.data) {
      setErrorMessage(res.errorMessage ?? "Failed to provision user.");
      return;
    }

    setSuccessMessage(
      `Provisioned ${res.data.display_name} as ${res.data.role}.`
    );
    setFirebaseUid("");
    setEmail("");
    setDisplayName("");
    setRole("GUEST");
    setCanVoice(false);
    setCanAvatar(false);
    await loadUsers();
  };

  const handleRoleChange = async (
    target: UserProfile,
    newRole: AssignableRole
  ) => {
    if (newRole === target.role) return;
    setErrorMessage(null);
    setSuccessMessage(null);

    const token = await getAccessToken();
    if (!token) {
      setErrorMessage("Authentication token is unavailable.");
      return;
    }

    setBusyUserId(target.id);
    const res = await apiClient.updateUserRole(token, target.id, {
      role: newRole,
    });
    setBusyUserId(null);

    if (!res.ok || !res.data) {
      setErrorMessage(res.errorMessage ?? "Failed to update user role.");
      return;
    }
    setSuccessMessage(
      `Updated ${res.data.display_name}'s role to ${res.data.role}.`
    );
    await loadUsers();
  };

  const handleToggleStatus = async (target: UserProfile) => {
    setErrorMessage(null);
    setSuccessMessage(null);
    const token = await getAccessToken();
    if (!token) {
      setErrorMessage("Authentication token is unavailable.");
      return;
    }

    setBusyUserId(target.id);
    const res = await apiClient.updateUserStatus(token, target.id, {
      is_active: !target.is_active,
    });
    setBusyUserId(null);

    if (!res.ok || !res.data) {
      setErrorMessage(res.errorMessage ?? "Failed to update account status.");
      return;
    }
    setSuccessMessage(
      `${res.data.display_name} is now ${res.data.is_active ? "active" : "inactive"}.`
    );
    await loadUsers();
  };

  const startEditing = (target: UserProfile) => {
    setEditingUserId(target.id);
    setEditDisplayName(target.display_name);
    setEditVoice(target.can_access_cloned_voice);
    setEditAvatar(target.can_access_avatar);
  };

  const handleSaveProfile = async (userId: string) => {
    setErrorMessage(null);
    setSuccessMessage(null);
    const token = await getAccessToken();
    if (!token) {
      setErrorMessage("Authentication token is unavailable.");
      return;
    }

    setBusyUserId(userId);
    const res = await apiClient.updateUserProfile(token, userId, {
      display_name: editDisplayName.trim(),
      can_access_cloned_voice: editVoice,
      can_access_avatar: editAvatar,
    });
    setBusyUserId(null);

    if (!res.ok || !res.data) {
      setErrorMessage(res.errorMessage ?? "Failed to update user profile.");
      return;
    }
    setEditingUserId(null);
    setSuccessMessage(`Updated profile for ${res.data.display_name}.`);
    await loadUsers();
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <div className="flex h-11 w-11 items-center justify-center rounded-xl border border-cyan-200 bg-cyan-50 text-cyan-700">
            <ShieldCheck className="h-5 w-5" aria-hidden="true" />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <h1 className="text-2xl font-semibold tracking-tight text-slate-900">
                Users &amp; Permissions
              </h1>
              <Badge variant="cyan">OWNER Only</Badge>
            </div>
            <p className="mt-0.5 text-sm text-slate-600">
              Invitation-only user provisioning and server-side RBAC management.
            </p>
          </div>
        </div>
        <Button
          type="button"
          variant="secondary"
          onClick={() => void loadUsers()}
          disabled={isLoading}
        >
          <RefreshCw
            className={`h-4 w-4 ${isLoading ? "animate-spin" : ""}`}
            aria-hidden="true"
          />
          <span>Refresh</span>
        </Button>
      </div>

      {errorMessage && (
        <div
          role="alert"
          className="flex items-start gap-2 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{errorMessage}</span>
        </div>
      )}

      {successMessage && (
        <div
          role="status"
          className="flex items-start gap-2 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-700"
        >
          <CheckCircle2
            className="mt-0.5 h-4 w-4 shrink-0"
            aria-hidden="true"
          />
          <span>{successMessage}</span>
        </div>
      )}

      {/* Provision User Form */}
      <Card className="p-6">
        <div className="mb-4 flex items-center gap-2">
          <UserPlus className="h-4 w-4 text-cyan-700" aria-hidden="true" />
          <h2 className="text-base font-semibold text-slate-900">
            Provision Invited User
          </h2>
        </div>

        <form
          onSubmit={handleProvision}
          className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4"
        >
          <div>
            <label
              htmlFor="provision-uid"
              className="block text-xs font-medium text-slate-700"
            >
              Firebase UID
            </label>
            <input
              id="provision-uid"
              type="text"
              value={firebaseUid}
              onChange={(e) => setFirebaseUid(e.target.value)}
              placeholder="Existing Firebase UID"
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-cyan-600 focus:outline-none"
            />
          </div>

          <div>
            <label
              htmlFor="provision-email"
              className="block text-xs font-medium text-slate-700"
            >
              Email
            </label>
            <input
              id="provision-email"
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="user@example.com"
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-cyan-600 focus:outline-none"
            />
          </div>

          <div>
            <label
              htmlFor="provision-name"
              className="block text-xs font-medium text-slate-700"
            >
              Display Name
            </label>
            <input
              id="provision-name"
              type="text"
              value={displayName}
              onChange={(e) => setDisplayName(e.target.value)}
              placeholder="Full Name"
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-cyan-600 focus:outline-none"
            />
          </div>

          <div>
            <label
              htmlFor="provision-role"
              className="block text-xs font-medium text-slate-700"
            >
              Role
            </label>
            <select
              id="provision-role"
              value={role}
              onChange={(e) => setRole(e.target.value as AssignableRole)}
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-cyan-600 focus:outline-none"
            >
              <option value="GUEST">GUEST (PUBLIC)</option>
              <option value="TRUSTED">TRUSTED (PUBLIC, TRUSTED)</option>
              <option value="REVIEWER">REVIEWER (Audit Read-Only)</option>
            </select>
          </div>

          <div className="flex flex-wrap items-center gap-4 sm:col-span-2 lg:col-span-3">
            <label className="inline-flex items-center gap-2 text-xs text-slate-700">
              <input
                type="checkbox"
                checked={canVoice}
                onChange={(e) => setCanVoice(e.target.checked)}
                className="rounded border-slate-300 text-cyan-600"
              />
              <span>Permit Cloned Voice (Phase 4)</span>
            </label>
            <label className="inline-flex items-center gap-2 text-xs text-slate-700">
              <input
                type="checkbox"
                checked={canAvatar}
                onChange={(e) => setCanAvatar(e.target.checked)}
                className="rounded border-slate-300 text-cyan-600"
              />
              <span>Permit Avatar (Phase 4)</span>
            </label>
          </div>

          <div className="flex justify-end">
            <Button type="submit" disabled={isSubmitting} className="w-full sm:w-auto">
              {isSubmitting ? "Provisioning..." : "Provision User"}
            </Button>
          </div>
        </form>
      </Card>

      {/* Provisioned Users Table */}
      <Card className="overflow-hidden">
        <div className="flex items-center justify-between border-b border-slate-200 px-5 py-3.5">
          <h2 className="text-sm font-semibold text-slate-900">
            Provisioned Users ({total})
          </h2>
          <span className="text-xs text-slate-500">
            Single OWNER enforced server-side
          </span>
        </div>

        {isLoading ? (
          <div className="p-8 text-center text-sm text-slate-500">
            Loading users...
          </div>
        ) : users.length === 0 ? (
          <div className="p-8 text-center text-sm text-slate-500">
            No provisioned users found.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-left text-sm">
              <thead className="bg-slate-50 text-xs font-semibold uppercase tracking-wider text-slate-500">
                <tr>
                  <th className="px-5 py-3">User</th>
                  <th className="px-5 py-3">Role</th>
                  <th className="px-5 py-3">Effective Scopes</th>
                  <th className="px-5 py-3">Status</th>
                  <th className="px-5 py-3">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200 bg-white">
                {users.map((u) => {
                  const isOwnerRow = u.role === "OWNER";
                  const isBusy = busyUserId === u.id;
                  const isEditing = editingUserId === u.id;

                  return (
                    <tr key={u.id} className="align-top">
                      <td className="px-5 py-3.5">
                        {isEditing ? (
                          <div className="space-y-2">
                            <input
                              type="text"
                              aria-label={`Edit display name for ${u.email}`}
                              value={editDisplayName}
                              onChange={(e) => setEditDisplayName(e.target.value)}
                              className="w-full rounded border border-slate-300 px-2.5 py-1 text-xs"
                            />
                            <div className="flex flex-wrap gap-3 text-xs text-slate-600">
                              <label className="inline-flex items-center gap-1">
                                <input
                                  type="checkbox"
                                  checked={editVoice}
                                  onChange={(e) => setEditVoice(e.target.checked)}
                                />
                                <span>Voice</span>
                              </label>
                              <label className="inline-flex items-center gap-1">
                                <input
                                  type="checkbox"
                                  checked={editAvatar}
                                  onChange={(e) => setEditAvatar(e.target.checked)}
                                />
                                <span>Avatar</span>
                              </label>
                            </div>
                          </div>
                        ) : (
                          <div>
                            <p className="font-medium text-slate-900">
                              {u.display_name}
                            </p>
                            <p className="text-xs text-slate-500">{u.email}</p>
                          </div>
                        )}
                      </td>

                      <td className="px-5 py-3.5">
                        {isOwnerRow ? (
                          <Badge variant="cyan">OWNER</Badge>
                        ) : (
                          <select
                            aria-label={`Role for ${u.email}`}
                            value={u.role}
                            disabled={isBusy}
                            onChange={(e) =>
                              void handleRoleChange(
                                u,
                                e.target.value as AssignableRole
                              )
                            }
                            className="rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-800 focus:border-cyan-600 focus:outline-none"
                          >
                            <option value="GUEST">GUEST</option>
                            <option value="TRUSTED">TRUSTED</option>
                            <option value="REVIEWER">REVIEWER</option>
                          </select>
                        )}
                      </td>

                      <td className="px-5 py-3.5">
                        <div className="flex flex-wrap gap-1">
                          {u.allowed_scopes.map((scope) => (
                            <Badge key={scope} variant="neutral">
                              {scope}
                            </Badge>
                          ))}
                        </div>
                      </td>

                      <td className="px-5 py-3.5">
                        <Badge variant={u.is_active ? "success" : "error"}>
                          {u.is_active ? "Active" : "Inactive"}
                        </Badge>
                      </td>

                      <td className="px-5 py-3.5">
                        <div className="flex flex-wrap items-center gap-2">
                          {isEditing ? (
                            <>
                              <Button
                                type="button"
                                variant="primary"
                                disabled={isBusy}
                                onClick={() => void handleSaveProfile(u.id)}
                                className="px-2.5 py-1 text-xs"
                              >
                                Save
                              </Button>
                              <Button
                                type="button"
                                variant="ghost"
                                onClick={() => setEditingUserId(null)}
                                className="px-2.5 py-1 text-xs"
                              >
                                Cancel
                              </Button>
                            </>
                          ) : (
                            <Button
                              type="button"
                              variant="secondary"
                              onClick={() => startEditing(u)}
                              className="px-2.5 py-1 text-xs"
                            >
                              <Pencil className="h-3 w-3" aria-hidden="true" />
                              <span>Edit</span>
                            </Button>
                          )}

                          {isOwnerRow ? (
                            <Badge variant="neutral">Protected</Badge>
                          ) : (
                            <Button
                              type="button"
                              variant="secondary"
                              disabled={isBusy}
                              onClick={() => void handleToggleStatus(u)}
                              className="px-2.5 py-1 text-xs"
                            >
                              {u.is_active ? "Deactivate" : "Activate"}
                            </Button>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })}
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
