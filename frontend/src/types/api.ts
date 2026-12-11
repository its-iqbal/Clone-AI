export type ConnectivityState =
  | "loading"
  | "connected"
  | "degraded"
  | "offline";

export type UserRole = "OWNER" | "TRUSTED" | "GUEST" | "REVIEWER";

export type AssignableRole = "TRUSTED" | "GUEST" | "REVIEWER";

export type VisibilityScope =
  | "PUBLIC"
  | "TRUSTED"
  | "PRIVATE"
  | "CONFIDENTIAL";

export interface LivenessResponse {
  status: string;
  app: string;
  env: string;
}

export interface DatabaseHealthResponse {
  status: string;
  database: "connected" | "disconnected" | string;
}

export interface UserProfile {
  id: string;
  email: string;
  display_name: string;
  role: UserRole;
  allowed_scopes: VisibilityScope[];
  can_access_cloned_voice: boolean;
  can_access_avatar: boolean;
  is_active: boolean;
  created_at?: string | null;
  last_login_at?: string | null;
}

export interface UserListResponse {
  items: UserProfile[];
  total: number;
  limit: number;
  skip: number;
}

export interface ProvisionUserPayload {
  firebase_uid: string;
  email: string;
  display_name: string;
  role: AssignableRole;
  can_access_cloned_voice?: boolean;
  can_access_avatar?: boolean;
  is_active?: boolean;
}

export interface UpdateUserProfilePayload {
  display_name?: string;
  can_access_cloned_voice?: boolean;
  can_access_avatar?: boolean;
}

export interface UpdateUserStatusPayload {
  is_active: boolean;
}

export interface UpdateUserRolePayload {
  role: AssignableRole;
}

export type AuditOutcome = "SUCCESS" | "DENIED" | "ERROR";

export interface AuditLogRecord {
  id: string;
  timestamp: string;
  correlation_id: string;
  actor_user_id: string | null;
  actor_role: string;
  action: string;
  resource_type: string;
  resource_id: string | null;
  outcome: AuditOutcome;
  ip_address: string | null;
  metadata: Record<string, unknown>;
}

export interface AuditLogListResponse {
  items: AuditLogRecord[];
  total: number;
  limit: number;
  skip: number;
}

export interface AuditLogQueryParams {
  limit?: number;
  skip?: number;
  action?: string;
  outcome?: AuditOutcome | "";
  resource_type?: string;
}

export interface ApiResult<T> {
  ok: boolean;
  statusCode: number | null;
  data: T | null;
  correlationId: string | null;
  errorMessage: string | null;
}

export interface SystemHealthSnapshot {
  backendState: ConnectivityState;
  databaseState: ConnectivityState;
  appName: string | null;
  appEnv: string | null;
  backendMessage: string;
  databaseMessage: string;
  correlationId: string | null;
  lastCheckedAt: string | null;
}
