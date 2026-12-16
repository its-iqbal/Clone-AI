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

export type EpistemicTier =
  | "VERIFIED_FACT"
  | "EXPLICIT_OPINION"
  | "AI_INFERENCE"
  | "MIXED";

export type MessageSender = "USER" | "TWIN" | "SYSTEM";

export type ConversationChannel = "TEXT" | "VOICE" | "AVATAR";

export type VerificationStatus =
  | "UNVERIFIED"
  | "OWNER_CONFIRMED"
  | "INDEPENDENTLY_VERIFIED";

export interface CitationRecord {
  document_id: string;
  chunk_id: string;
  title: string;
  visibility_scope?: VisibilityScope | null;
  chunk_index?: number | null;
  epistemic_tier?: EpistemicTier | null;
  verification_status?: VerificationStatus | null;
  source_origin?: string | null;
  score?: number | null;
}

export interface AttachmentRecord {
  attachment_id: string;
  filename: string;
  visibility_scope: VisibilityScope;
}

export interface ConversationSummary {
  id: string;
  user_id: string;
  shared_with_user_ids: string[];
  title: string;
  channel: ConversationChannel;
  visibility_scope: VisibilityScope;
  personality_version: number;
  created_at: string;
  updated_at: string;
}

export interface ChatMessageRecord {
  id: string;
  conversation_id: string;
  user_id: string;
  visibility_scope: VisibilityScope;
  sender: MessageSender;
  content: string;
  epistemic_tier: EpistemicTier | null;
  citations: CitationRecord[];
  attachments: AttachmentRecord[];
  created_at: string;
}

export interface ChatRequestPayload {
  message: string;
  conversation_id?: string;
  title?: string;
  visibility_scope?: VisibilityScope;
}

export interface ChatResponse {
  conversation: ConversationSummary;
  user_message: ChatMessageRecord;
  assistant_message: ChatMessageRecord;
  model: string;
}

export interface ConversationListResponse {
  items: ConversationSummary[];
  total: number;
  limit: number;
  skip: number;
}

export interface MessageListResponse {
  conversation: ConversationSummary;
  items: ChatMessageRecord[];
  total: number;
  limit: number;
  skip: number;
}

export interface ApiResult<T> {
  ok: boolean;
  statusCode: number | null;
  data: T | null;
  correlationId: string | null;
  retryAfterSeconds?: number | null;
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
