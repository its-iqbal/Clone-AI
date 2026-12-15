import {
  AlertCircle,
  Info,
  Lock,
  MessageSquare,
  Plus,
  RefreshCw,
  Send,
} from "lucide-react";
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
} from "react";
import { Badge, type BadgeVariant } from "../components/ui/Badge";
import { Button } from "../components/ui/Button";
import { Card } from "../components/ui/Card";
import { useAuth } from "../hooks/useAuth";
import { apiClient } from "../services/apiClient";
import type {
  ApiResult,
  ChatMessageRecord,
  ChatResponse,
  ConversationListResponse,
  ConversationSummary,
  EpistemicTier,
  MessageListResponse,
  MessageSender,
  SystemHealthSnapshot,
  VisibilityScope,
} from "../types/api";
import {
  readStoredConversationId,
  writeStoredConversationId,
} from "../utils/chatStorage";

const MAX_MESSAGE_LENGTH = 4000;

interface ChatPageProps {
  health: SystemHealthSnapshot;
}

const EPISTEMIC_LABELS: Record<
  EpistemicTier,
  { label: string; variant: BadgeVariant }
> = {
  AI_INFERENCE: { label: "AI Inference", variant: "cyan" },
  VERIFIED_FACT: { label: "Verified Fact", variant: "success" },
  EXPLICIT_OPINION: { label: "Explicit Opinion", variant: "neutral" },
  MIXED: { label: "Mixed", variant: "warning" },
};

const SCOPE_LABELS: Record<VisibilityScope, string> = {
  PUBLIC: "Public",
  TRUSTED: "Trusted",
  PRIVATE: "Private",
  CONFIDENTIAL: "Confidential",
};

const SENDER_LABELS: Record<MessageSender, string> = {
  USER: "You",
  TWIN: "IQBAL AI",
  SYSTEM: "System",
};

function isValidVisibilityScope(value: unknown): value is VisibilityScope {
  return (
    value === "PUBLIC" ||
    value === "TRUSTED" ||
    value === "PRIVATE" ||
    value === "CONFIDENTIAL"
  );
}

function isValidMessageSender(value: unknown): value is MessageSender {
  return value === "USER" || value === "TWIN" || value === "SYSTEM";
}

function isValidConversationSummary(
  value: unknown
): value is ConversationSummary {
  if (!value || typeof value !== "object") return false;
  const candidate = value as Record<string, unknown>;
  return (
    typeof candidate.id === "string" &&
    candidate.id.length > 0 &&
    typeof candidate.user_id === "string" &&
    Array.isArray(candidate.shared_with_user_ids) &&
    candidate.shared_with_user_ids.every((id) => typeof id === "string") &&
    typeof candidate.title === "string" &&
    isValidVisibilityScope(candidate.visibility_scope) &&
    typeof candidate.created_at === "string" &&
    typeof candidate.updated_at === "string"
  );
}

function isValidChatMessage(value: unknown): value is ChatMessageRecord {
  if (!value || typeof value !== "object") return false;
  const candidate = value as Record<string, unknown>;
  return (
    typeof candidate.id === "string" &&
    candidate.id.length > 0 &&
    typeof candidate.conversation_id === "string" &&
    typeof candidate.user_id === "string" &&
    isValidVisibilityScope(candidate.visibility_scope) &&
    isValidMessageSender(candidate.sender) &&
    typeof candidate.content === "string" &&
    Array.isArray(candidate.citations) &&
    Array.isArray(candidate.attachments) &&
    typeof candidate.created_at === "string"
  );
}

function isValidChatResponse(data: ChatResponse | null): data is ChatResponse {
  if (!data || typeof data !== "object") return false;
  return (
    isValidConversationSummary(data.conversation) &&
    isValidChatMessage(data.user_message) &&
    isValidChatMessage(data.assistant_message) &&
    typeof data.model === "string"
  );
}

function isValidConversationList(
  data: ConversationListResponse | null
): data is ConversationListResponse {
  return Boolean(
    data &&
      Array.isArray(data.items) &&
      data.items.every((item) => isValidConversationSummary(item))
  );
}

function isValidMessageList(
  data: MessageListResponse | null
): data is MessageListResponse {
  return Boolean(
    data &&
      isValidConversationSummary(data.conversation) &&
      Array.isArray(data.items) &&
      data.items.every((item) => isValidChatMessage(item))
  );
}

function formatMessageTime(isoTimestamp: string): string {
  const parsed = new Date(isoTimestamp);
  if (Number.isNaN(parsed.getTime())) {
    return "";
  }
  return parsed.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

function formatConversationDate(isoTimestamp: string): string {
  const parsed = new Date(isoTimestamp);
  if (Number.isNaN(parsed.getTime())) {
    return "";
  }
  return parsed.toLocaleDateString([], { month: "short", day: "numeric" });
}

function formatChatError(res: ApiResult<unknown>): string {
  if (res.statusCode === null) {
    return (
      res.errorMessage ??
      "Unable to reach the backend API. Verify the FastAPI server is running."
    );
  }
  if (res.statusCode === 401) {
    return "Your session has expired or is invalid. Please sign in again.";
  }
  if (res.statusCode === 403) {
    return "You do not have permission to access or post to this conversation.";
  }
  if (res.statusCode === 404) {
    return "This conversation could not be found.";
  }
  if (res.statusCode === 409) {
    return "Another message is currently being processed for this conversation. Please wait and try again.";
  }
  if (res.statusCode === 422) {
    return "Your message could not be validated. Ensure it is non-empty and under 4,000 characters.";
  }
  if (res.statusCode === 429) {
    return res.retryAfterSeconds
      ? `Rate limit reached. Please wait ${res.retryAfterSeconds} seconds before sending another message.`
      : "Rate limit reached. Please wait a moment before sending another message.";
  }
  if (res.statusCode === 502 || res.statusCode === 503) {
    return "The AI chat service is temporarily unavailable. No messages were saved; please try again shortly.";
  }
  if (res.statusCode === 504) {
    return "The AI response timed out. No messages were saved; please retry.";
  }
  if (res.ok) {
    return "Received an unexpected or incomplete response from the backend API.";
  }
  return res.errorMessage ?? "Unable to complete chat request.";
}

export function ChatPage({ health }: ChatPageProps) {
  const { user, getAccessToken, logout, refreshProfile } = useAuth();
  const userId = user?.id;

  const allowedScopes = useMemo<VisibilityScope[]>(() => {
    const scopes = user?.allowed_scopes;
    return scopes && scopes.length > 0 ? scopes : ["PUBLIC"];
  }, [user?.allowed_scopes]);

  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [activeConversationId, setActiveConversationId] = useState<
    string | null
  >(() => readStoredConversationId(userId));
  const [selectedScope, setSelectedScope] = useState<VisibilityScope>("PUBLIC");
  const [messages, setMessages] = useState<ChatMessageRecord[]>([]);
  const [activeModel, setActiveModel] = useState<string | null>(null);
  const [lastCorrelationId, setLastCorrelationId] = useState<string | null>(
    null
  );

  const [input, setInput] = useState("");
  const [isLoadingConversations, setIsLoadingConversations] = useState(true);
  const [isLoadingMessages, setIsLoadingMessages] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [isAuthError, setIsAuthError] = useState(false);

  const conversationsSeqRef = useRef(0);
  const historySeqRef = useRef(0);
  const submitSeqRef = useRef(0);
  const activeUserIdRef = useRef<string | undefined>(userId);
  const previousUserIdRef = useRef<string | undefined>(userId);
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (!allowedScopes.includes(selectedScope)) {
      setSelectedScope(allowedScopes[0] ?? "PUBLIC");
    }
  }, [allowedScopes, selectedScope]);

  const activeConversation = useMemo(
    () => conversations.find((c) => c.id === activeConversationId) ?? null,
    [conversations, activeConversationId]
  );

  const isReadOnlyShared = Boolean(
    activeConversation &&
      user &&
      activeConversation.user_id !== user.id &&
      user.role !== "OWNER"
  );

  const resolveToken = useCallback(
    async (forceRefresh = false): Promise<string | null> => {
      try {
        return await getAccessToken(forceRefresh);
      } catch {
        return null;
      }
    },
    [getAccessToken]
  );

  const loadHistory = useCallback(
    async (conversationId: string, expectedUserId: string | undefined) => {
      const seq = ++historySeqRef.current;
      setIsLoadingMessages(true);
      setErrorMessage(null);
      setIsAuthError(false);

      try {
        let token = await resolveToken(false);
        if (
          seq !== historySeqRef.current ||
          activeUserIdRef.current !== expectedUserId
        ) {
          return;
        }

        if (!token) {
          setErrorMessage(
            "Authentication token is unavailable. Please sign in again."
          );
          setIsAuthError(true);
          return;
        }

        let res = await apiClient.listConversationMessages(
          token,
          conversationId,
          { limit: 100, skip: 0 }
        );
        if (
          seq !== historySeqRef.current ||
          activeUserIdRef.current !== expectedUserId
        ) {
          return;
        }

        // Safe idempotent GET retry once with forced Firebase ID token refresh on 401.
        if (res.statusCode === 401) {
          const freshToken = await resolveToken(true);
          if (
            seq !== historySeqRef.current ||
            activeUserIdRef.current !== expectedUserId
          ) {
            return;
          }
          if (freshToken) {
            res = await apiClient.listConversationMessages(
              freshToken,
              conversationId,
              { limit: 100, skip: 0 }
            );
            if (
              seq !== historySeqRef.current ||
              activeUserIdRef.current !== expectedUserId
            ) {
              return;
            }
          }
        }

        setLastCorrelationId(res.correlationId);

        if (!res.ok || !isValidMessageList(res.data)) {
          if (res.statusCode === 401) {
            setIsAuthError(true);
          } else if (res.statusCode === 404 || res.statusCode === 403) {
            setActiveConversationId(null);
            writeStoredConversationId(expectedUserId, null);
            setMessages([]);
          }
          setErrorMessage(formatChatError(res));
          return;
        }

        setMessages(res.data.items);
        setConversations((prev) => {
          const idx = prev.findIndex((c) => c.id === res.data!.conversation.id);
          if (idx === -1) return [res.data!.conversation, ...prev];
          const next = [...prev];
          next[idx] = res.data!.conversation;
          return next;
        });
      } catch {
        if (
          seq === historySeqRef.current &&
          activeUserIdRef.current === expectedUserId
        ) {
          setErrorMessage("Unable to load conversation history.");
        }
      } finally {
        if (
          seq === historySeqRef.current &&
          activeUserIdRef.current === expectedUserId
        ) {
          setIsLoadingMessages(false);
        }
      }
    },
    [resolveToken]
  );

  const loadConversations = useCallback(
    async (options: { preserveError?: boolean } = {}) => {
      const targetUserId = activeUserIdRef.current;
      const seq = ++conversationsSeqRef.current;
      const initialHistorySeq = historySeqRef.current;

      if (!targetUserId) {
        historySeqRef.current += 1;
        submitSeqRef.current += 1;
        setConversations([]);
        setMessages([]);
        setActiveConversationId(null);
        setIsLoadingConversations(false);
        setIsLoadingMessages(false);
        return;
      }

      setIsLoadingConversations(true);
      if (!options.preserveError) {
        setErrorMessage(null);
        setIsAuthError(false);
      }

      try {
        let token = await resolveToken(false);
        if (
          seq !== conversationsSeqRef.current ||
          activeUserIdRef.current !== targetUserId
        ) {
          return;
        }

        if (!token) {
          setErrorMessage(
            "Authentication token is unavailable. Please sign in again."
          );
          setIsAuthError(true);
          return;
        }

        let res = await apiClient.listConversations(token, {
          limit: 50,
          skip: 0,
        });
        if (
          seq !== conversationsSeqRef.current ||
          activeUserIdRef.current !== targetUserId
        ) {
          return;
        }

        // Safe idempotent GET retry once with forced token refresh on 401.
        if (res.statusCode === 401) {
          const freshToken = await resolveToken(true);
          if (
            seq !== conversationsSeqRef.current ||
            activeUserIdRef.current !== targetUserId
          ) {
            return;
          }
          if (freshToken) {
            res = await apiClient.listConversations(freshToken, {
              limit: 50,
              skip: 0,
            });
            if (
              seq !== conversationsSeqRef.current ||
              activeUserIdRef.current !== targetUserId
            ) {
              return;
            }
          }
        }

        setLastCorrelationId(res.correlationId);

        if (!res.ok || !isValidConversationList(res.data)) {
          if (res.statusCode === 401) {
            setIsAuthError(true);
          }
          if (!options.preserveError) {
            setErrorMessage(formatChatError(res));
          }
          return;
        }

        const loaded = res.data.items;
        setConversations(loaded);

        if (historySeqRef.current === initialHistorySeq) {
          const storedId = readStoredConversationId(targetUserId);
          if (storedId && loaded.some((c) => c.id === storedId)) {
            setActiveConversationId(storedId);
            void loadHistory(storedId, targetUserId);
          } else {
            if (storedId) {
              writeStoredConversationId(targetUserId, null);
            }
            setActiveConversationId(null);
            setMessages([]);
          }
        }
      } catch {
        if (
          seq === conversationsSeqRef.current &&
          activeUserIdRef.current === targetUserId &&
          !options.preserveError
        ) {
          setErrorMessage("Unable to load conversations.");
        }
      } finally {
        if (
          seq === conversationsSeqRef.current &&
          activeUserIdRef.current === targetUserId
        ) {
          setIsLoadingConversations(false);
        }
      }
    },
    [loadHistory, resolveToken]
  );

  useEffect(() => {
    const userChanged = previousUserIdRef.current !== userId;
    activeUserIdRef.current = userId;

    if (userChanged) {
      previousUserIdRef.current = userId;
      conversationsSeqRef.current += 1;
      historySeqRef.current += 1;
      submitSeqRef.current += 1;
      setConversations([]);
      setMessages([]);
      setActiveConversationId(readStoredConversationId(userId));
      setActiveModel(null);
      setInput("");
      setSelectedScope("PUBLIC");
      setErrorMessage(null);
      setIsAuthError(false);
      setIsLoadingMessages(false);
      setIsSubmitting(false);
    }

    void loadConversations();
  }, [userId, loadConversations]);

  const handleSelectConversation = (conversation: ConversationSummary) => {
    if (isSubmitting || !userId) return;
    setActiveConversationId(conversation.id);
    writeStoredConversationId(userId, conversation.id);
    setMessages([]);
    setActiveModel(null);
    void loadHistory(conversation.id, userId);
  };

  const handleNewChat = () => {
    if (isSubmitting) return;
    historySeqRef.current += 1;
    setIsLoadingMessages(false);
    setActiveConversationId(null);
    writeStoredConversationId(userId, null);
    setMessages([]);
    setSelectedScope("PUBLIC");
    setActiveModel(null);
    setErrorMessage(null);
    setIsAuthError(false);
    inputRef.current?.focus();
  };

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (isSubmitting || isLoadingMessages || isReadOnlyShared) return;

    const trimmed = input.trim();
    if (!trimmed) {
      setErrorMessage("Please enter a message before sending.");
      return;
    }
    if (trimmed.length > MAX_MESSAGE_LENGTH) {
      setErrorMessage(
        `Message exceeds maximum length of ${MAX_MESSAGE_LENGTH} characters.`
      );
      return;
    }

    const expectedUserId = userId;
    const submitSeq = ++submitSeqRef.current;
    historySeqRef.current += 1;
    setErrorMessage(null);
    setIsAuthError(false);
    setIsSubmitting(true);

    try {
      const token = await resolveToken(false);
      if (
        activeUserIdRef.current !== expectedUserId ||
        submitSeq !== submitSeqRef.current
      ) {
        return;
      }

      if (!token) {
        setErrorMessage(
          "Authentication token is unavailable. Please sign in again."
        );
        setIsAuthError(true);
        return;
      }

      const payload = activeConversationId
        ? { conversation_id: activeConversationId, message: trimmed }
        : { message: trimmed, visibility_scope: selectedScope };

      // Do NOT auto-retry POST /chat on 401 so duplicate turns cannot occur.
      const res = await apiClient.sendChatMessage(token, payload);
      if (
        activeUserIdRef.current !== expectedUserId ||
        submitSeq !== submitSeqRef.current
      ) {
        return;
      }

      setLastCorrelationId(res.correlationId);

      if (!res.ok || !isValidChatResponse(res.data)) {
        if (res.statusCode === 401) {
          setIsAuthError(true);
        } else if (res.statusCode === 404 && activeConversationId) {
          setActiveConversationId(null);
          writeStoredConversationId(expectedUserId, null);
        } else if (res.statusCode === 403 && activeConversationId) {
          void loadConversations({ preserveError: true });
        }
        setErrorMessage(formatChatError(res));
        return;
      }

      const { conversation, user_message, assistant_message, model } =
        res.data;
      setActiveConversationId(conversation.id);
      writeStoredConversationId(expectedUserId, conversation.id);
      setActiveModel(model);
      setMessages((prev) => [...prev, user_message, assistant_message]);
      setConversations((prev) => [
        conversation,
        ...prev.filter((item) => item.id !== conversation.id),
      ]);
      setInput("");
    } catch {
      if (
        activeUserIdRef.current === expectedUserId &&
        submitSeq === submitSeqRef.current
      ) {
        setErrorMessage("Unable to complete chat request.");
      }
    } finally {
      if (
        activeUserIdRef.current === expectedUserId &&
        submitSeq === submitSeqRef.current
      ) {
        setIsSubmitting(false);
      }
    }
  };

  const composerDisabled = isSubmitting || isLoadingMessages || isReadOnlyShared;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <h1 className="text-2xl font-semibold tracking-tight text-slate-900">
              AI Chat
            </h1>
            <Badge variant="cyan">Preview — Milestone 1.5</Badge>
            {activeModel && <Badge variant="neutral">{activeModel}</Badge>}
          </div>
          <p className="mt-1 text-sm text-slate-600">
            Authenticated conversational workspace backed by Google Gemini and
            MongoDB persistence.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button
            type="button"
            variant="secondary"
            onClick={() => void loadConversations()}
            disabled={isLoadingConversations || isSubmitting}
          >
            <RefreshCw
              className={`h-4 w-4 ${isLoadingConversations ? "animate-spin" : ""}`}
              aria-hidden="true"
            />
            <span>Refresh</span>
          </Button>
          <Button
            type="button"
            variant="primary"
            onClick={handleNewChat}
            disabled={isSubmitting}
          >
            <Plus className="h-4 w-4" aria-hidden="true" />
            <span>New Chat</span>
          </Button>
        </div>
      </div>

      {/* Honest Epistemic Scope Notice */}
      <div
        role="status"
        className="flex items-start gap-3 rounded-xl border border-cyan-200 bg-cyan-50/70 p-4 text-sm text-cyan-900"
      >
        <Info
          className="mt-0.5 h-4 w-4 shrink-0 text-cyan-700"
          aria-hidden="true"
        />
        <div>
          <p className="font-medium">
            Milestone 1.5 Baseline — Unverified AI Inference Mode
          </p>
          <p className="mt-0.5 text-xs text-cyan-800">
            Responses come directly from Gemini and are classified as{" "}
            <span className="font-semibold">AI Inference</span>. Personal RAG
            documents, personality profiles, and approved long-term memory will
            be connected in Phases 2–3. Backend status:{" "}
            <span className="font-semibold">{health.backendState}</span>.
          </p>
        </div>
      </div>

      <div className="grid gap-4 lg:grid-cols-[280px_minmax(0,1fr)]">
        {/* Conversations Sidebar */}
        <Card className="flex flex-col overflow-hidden">
          <div className="flex items-center justify-between border-b border-slate-200 px-4 py-3">
            <h2 className="text-sm font-semibold text-slate-900">
              Conversations
            </h2>
            <span className="text-xs text-slate-500">
              {conversations.length}
            </span>
          </div>
          <div
            aria-label="Conversation history list"
            className="max-h-[520px] flex-1 space-y-1 overflow-y-auto p-2"
          >
            {isLoadingConversations ? (
              <p className="px-3 py-6 text-center text-xs text-slate-500">
                Loading conversations...
              </p>
            ) : conversations.length === 0 ? (
              <p className="px-3 py-6 text-center text-xs text-slate-500">
                No conversations yet. Send a message to start one.
              </p>
            ) : (
              conversations.map((conv) => {
                const isSelected = conv.id === activeConversationId;
                const sharedWithViewer =
                  Boolean(user) &&
                  conv.user_id !== user!.id &&
                  user!.role !== "OWNER";
                return (
                  <button
                    key={conv.id}
                    type="button"
                    onClick={() => handleSelectConversation(conv)}
                    disabled={isSubmitting}
                    className={`w-full rounded-lg border px-3 py-2.5 text-left transition-colors ${
                      isSelected
                        ? "border-cyan-200 bg-cyan-50/80 text-cyan-950"
                        : "border-transparent bg-white text-slate-700 hover:bg-slate-50"
                    }`}
                  >
                    <p className="truncate text-sm font-medium">{conv.title}</p>
                    <div className="mt-1.5 flex items-center justify-between gap-2 text-[11px] text-slate-500">
                      <span className="inline-flex items-center gap-1 font-medium text-slate-600">
                        {SCOPE_LABELS[conv.visibility_scope]}
                        {sharedWithViewer ? " · Shared" : ""}
                      </span>
                      <span>{formatConversationDate(conv.updated_at)}</span>
                    </div>
                  </button>
                );
              })
            )}
          </div>
        </Card>

        {/* Chat Workspace */}
        <Card className="flex min-h-[520px] flex-col overflow-hidden">
          {/* Active Conversation Header */}
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 bg-slate-50/70 px-5 py-3">
            <div className="min-w-0">
              <p className="truncate text-sm font-semibold text-slate-900">
                {activeConversation
                  ? activeConversation.title
                  : "New Conversation"}
              </p>
              <p className="text-xs text-slate-500">
                {activeConversation
                  ? `Visibility: ${SCOPE_LABELS[activeConversation.visibility_scope]}`
                  : "Choose an allowed visibility scope for this new chat."}
              </p>
            </div>
            <div className="flex items-center gap-2">
              {activeConversation ? (
                <>
                  <Badge variant="neutral">
                    {SCOPE_LABELS[activeConversation.visibility_scope]}
                  </Badge>
                  {isReadOnlyShared && (
                    <Badge variant="warning">
                      <Lock className="h-3 w-3" aria-hidden="true" />
                      Shared (Read-only)
                    </Badge>
                  )}
                </>
              ) : (
                <label className="flex items-center gap-2 text-xs text-slate-600">
                  <span>Scope</span>
                  <select
                    aria-label="Conversation visibility scope"
                    value={selectedScope}
                    onChange={(e) =>
                      setSelectedScope(e.target.value as VisibilityScope)
                    }
                    disabled={isSubmitting}
                    className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-800 focus:border-cyan-600 focus:outline-none"
                  >
                    {allowedScopes.map((scope) => (
                      <option key={scope} value={scope}>
                        {SCOPE_LABELS[scope]}
                      </option>
                    ))}
                  </select>
                </label>
              )}
            </div>
          </div>

          {/* Message Area */}
          <div
            role="log"
            aria-label="Chat messages"
            className="flex-1 space-y-4 overflow-y-auto p-5"
          >
            {isLoadingMessages ? (
              <div className="flex h-full min-h-[280px] items-center justify-center text-sm text-slate-500">
                Loading conversation history...
              </div>
            ) : messages.length === 0 ? (
              <div className="flex h-full min-h-[280px] flex-col items-center justify-center text-center">
                <div className="flex h-12 w-12 items-center justify-center rounded-xl border border-slate-200 bg-slate-50 text-cyan-600">
                  <MessageSquare className="h-6 w-6" aria-hidden="true" />
                </div>
                <h2 className="mt-4 text-base font-semibold text-slate-900">
                  {activeConversation
                    ? "No messages in this conversation yet"
                    : "Start a conversation with IQBAL AI"}
                </h2>
                <p className="mt-1 max-w-md text-sm text-slate-500">
                  Messages are verified by Firebase Auth, checked against your
                  server-side visibility scope, and persisted in MongoDB.
                </p>
              </div>
            ) : (
              messages.map((msg) => {
                const isUser = msg.sender === "USER";
                const senderLabel = SENDER_LABELS[msg.sender] ?? "IQBAL AI";
                const tierInfo = msg.epistemic_tier
                  ? EPISTEMIC_LABELS[msg.epistemic_tier]
                  : null;
                return (
                  <div
                    key={msg.id}
                    className={`flex flex-col ${
                      isUser ? "items-end" : "items-start"
                    }`}
                  >
                    <div
                      className={`max-w-xl rounded-xl px-4 py-2.5 text-sm ${
                        isUser
                          ? "bg-cyan-600 text-white"
                          : "border border-slate-200 bg-slate-50 text-slate-800"
                      }`}
                    >
                      <p className="whitespace-pre-wrap break-words">
                        {msg.content}
                      </p>
                      {!isUser && (msg.citations?.length ?? 0) > 0 && (
                        <div className="mt-2 border-t border-slate-200 pt-2 text-xs text-slate-600">
                          <span className="font-medium">Sources: </span>
                          {msg.citations.map((c) => c.title).join(", ")}
                        </div>
                      )}
                      {!isUser && (msg.attachments?.length ?? 0) > 0 && (
                        <div className="mt-1 text-xs text-slate-600">
                          <span className="font-medium">Attachments: </span>
                          {msg.attachments.map((a) => a.filename).join(", ")}
                        </div>
                      )}
                    </div>
                    <div className="mt-1.5 flex flex-wrap items-center gap-2 text-[11px] text-slate-500">
                      <span>{senderLabel}</span>
                      {tierInfo && (
                        <Badge variant={tierInfo.variant}>{tierInfo.label}</Badge>
                      )}
                      {formatMessageTime(msg.created_at) && (
                        <span>{formatMessageTime(msg.created_at)}</span>
                      )}
                    </div>
                  </div>
                );
              })
            )}
          </div>

          {/* Input Form */}
          <div className="border-t border-slate-200 bg-slate-50/70 p-4">
            {errorMessage && (
              <div
                role="alert"
                className="mb-3 space-y-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700"
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="flex items-start gap-2">
                    <AlertCircle
                      className="mt-0.5 h-4 w-4 shrink-0"
                      aria-hidden="true"
                    />
                    <span>{errorMessage}</span>
                  </div>
                  {lastCorrelationId && (
                    <span className="shrink-0 font-mono text-[10px] text-rose-500">
                      cid: {lastCorrelationId}
                    </span>
                  )}
                </div>
                {isAuthError && (
                  <div className="flex flex-wrap items-center gap-2 pl-6">
                    <button
                      type="button"
                      onClick={() => void refreshProfile()}
                      className="rounded border border-rose-300 bg-white px-2 py-0.5 font-medium text-rose-800 hover:bg-rose-100"
                    >
                      Re-verify session
                    </button>
                    <button
                      type="button"
                      onClick={() => void logout()}
                      className="rounded border border-rose-300 bg-white px-2 py-0.5 font-medium text-rose-800 hover:bg-rose-100"
                    >
                      Sign out
                    </button>
                  </div>
                )}
              </div>
            )}

            {isReadOnlyShared && (
              <p className="mb-2 text-xs text-amber-700">
                This conversation was shared with you in read-only mode. Start a{" "}
                <button
                  type="button"
                  onClick={handleNewChat}
                  className="font-semibold underline hover:text-amber-900"
                >
                  New Chat
                </button>{" "}
                to send messages.
              </p>
            )}

            <form onSubmit={(e) => void handleSubmit(e)} className="flex gap-2">
              <label htmlFor="chat-message-input" className="sr-only">
                Message IQBAL AI
              </label>
              <input
                ref={inputRef}
                id="chat-message-input"
                type="text"
                value={input}
                onChange={(e) => setInput(e.target.value)}
                disabled={composerDisabled}
                maxLength={MAX_MESSAGE_LENGTH}
                placeholder={
                  isLoadingMessages
                    ? "Loading conversation history..."
                    : isReadOnlyShared
                      ? "Read-only shared conversation..."
                      : "Ask IQBAL AI a question..."
                }
                className="min-w-0 flex-1 rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-cyan-600 focus:outline-none disabled:bg-slate-100 disabled:text-slate-500"
              />
              <Button type="submit" disabled={composerDisabled}>
                <Send className="h-4 w-4" aria-hidden="true" />
                <span>{isSubmitting ? "Sending..." : "Send"}</span>
              </Button>
            </form>
          </div>
        </Card>
      </div>
    </div>
  );
}
