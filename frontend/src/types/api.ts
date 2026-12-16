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

export type DocumentSourceType =
  | "pdf"
  | "text"
  | "markdown"
  | "json"
  | "manual_note";

export type IngestionStatus = "PENDING" | "INDEXED" | "FAILED";

export interface DocumentRecord {
  id: string;
  title: string;
  source_type: DocumentSourceType;
  source_origin: string;
  original_filename: string | null;
  file_size_bytes: number;
  file_hash: string;
  visibility_scope: VisibilityScope;
  epistemic_tier: EpistemicTier;
  verification_status: VerificationStatus;
  tags: string[];
  ingestion_status: IngestionStatus;
  version: number;
  chunk_count: number;
  expected_chunk_count: number | null;
  metadata_sync_verified: boolean;
  requires_reindex: boolean;
  embedding_model: string | null;
  embedding_model_version: string | null;
  embedding_dimensions: number | null;
  last_error: string | null;
  uploaded_by: string;
  confirmed_by: string | null;
  confirmed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface DocumentListResponse {
  items: DocumentRecord[];
  total: number;
  limit: number;
  skip: number;
}

export interface DocumentQueryParams {
  limit?: number;
  skip?: number;
  visibility_scope?: VisibilityScope;
  ingestion_status?: IngestionStatus;
  verification_status?: VerificationStatus;
  source_type?: DocumentSourceType;
  tag?: string;
}

export interface UploadDocumentPayload {
  file: File;
  title?: string;
  visibility_scope?: VisibilityScope;
  source_origin?: string;
  tags?: string[];
}

export interface CreateManualNotePayload {
  title: string;
  content: string;
  visibility_scope?: VisibilityScope;
  source_origin?: string;
  tags?: string[];
}

export interface UpdateDocumentPayload {
  title?: string;
  source_origin?: string;
  visibility_scope?: VisibilityScope;
  tags?: string[];
}

export interface ConfirmDocumentPayload {
  verification_status: VerificationStatus;
  epistemic_tier: EpistemicTier;
}

export interface DocumentDeleteResponse {
  deleted: boolean;
  document_id: string;
  deleted_chunks: number;
}

export interface DocumentChunkRecord {
  id: string;
  document_id: string;
  chunk_index: number;
  content: string;
  visibility_scope: VisibilityScope;
  epistemic_tier: EpistemicTier;
  verification_status: VerificationStatus;
  embedding_model: string;
  embedding_model_version: string;
  embedding_dimensions: number;
  token_count: number;
  document_title: string;
  source_origin: string;
  created_at: string;
}

export interface DocumentChunkListResponse {
  document_id: string;
  items: DocumentChunkRecord[];
  total: number;
  limit: number;
  skip: number;
}

export type RoleToneMap = Record<UserRole, string>;

export type RoleInstructionMap = Record<UserRole, string>;

export interface ActivePersonalityResponse {
  version: number;
  is_active: boolean;
  name: string;
  core_traits: string[];
  effective_role: UserRole;
  effective_tone: string;
  effective_role_instruction: string;
  epistemic_notice: string;
  created_at: string;
  id: string | null;
  tone_by_role: RoleToneMap | null;
  role_instructions: RoleInstructionMap | null;
  boundaries: string[] | null;
  style_examples: string[] | null;
  created_by: string | null;
  activated_by: string | null;
  activated_at: string | null;
}

export interface PersonalityProfileResponse {
  id: string;
  version: number;
  is_active: boolean;
  name: string;
  core_traits: string[];
  tone_by_role: RoleToneMap;
  role_instructions: RoleInstructionMap;
  boundaries: string[];
  style_examples: string[];
  created_by: string;
  activated_by: string | null;
  created_at: string;
  activated_at: string | null;
}

export interface PersonalityVersionListResponse {
  items: PersonalityProfileResponse[];
  total: number;
  limit: number;
  skip: number;
  active_version: number;
}

export interface CreatePersonalityVersionPayload {
  name: string;
  core_traits: string[];
  tone_by_role: RoleToneMap;
  role_instructions: RoleInstructionMap;
  boundaries: string[];
  style_examples: string[];
  activate: boolean;
}
