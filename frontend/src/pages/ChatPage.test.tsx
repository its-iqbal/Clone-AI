import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AuthContext, type AuthContextValue } from "../context/AuthContext";
import { apiClient } from "../services/apiClient";
import type {
  ApiResult,
  ChatMessageRecord,
  ConversationListResponse,
  ConversationSummary,
  MessageListResponse,
  SystemHealthSnapshot,
  UserRole,
} from "../types/api";
import { writeStoredConversationId } from "../utils/chatStorage";
import { ChatPage } from "./ChatPage";

const HEALTH_OK: SystemHealthSnapshot = {
  backendState: "connected",
  databaseState: "connected",
  appName: "IQBAL AI",
  appEnv: "development",
  backendMessage: "FastAPI connected.",
  databaseMessage: "MongoDB connected.",
  correlationId: "cid-health",
  lastCheckedAt: "2026-12-15T10:00:00Z",
};

function makeAuth(role: UserRole = "OWNER"): AuthContextValue {
  return {
    status: "authenticated",
    user: {
      id: `user-${role.toLowerCase()}`,
      email: `${role.toLowerCase()}@example.com`,
      display_name: `Test ${role}`,
      role,
      allowed_scopes:
        role === "OWNER"
          ? ["PUBLIC", "TRUSTED", "PRIVATE", "CONFIDENTIAL"]
          : role === "TRUSTED"
          ? ["PUBLIC", "TRUSTED"]
          : ["PUBLIC"],
      can_access_cloned_voice: role === "OWNER",
      can_access_avatar: role === "OWNER",
      is_active: true,
    },
    errorMessage: null,
    login: vi.fn(),
    logout: vi.fn(),
    getAccessToken: vi.fn().mockResolvedValue(`token-${role}`),
    refreshProfile: vi.fn(),
  };
}

function makeConversation(
  overrides: Partial<ConversationSummary> = {}
): ConversationSummary {
  return {
    id: "conv-1",
    user_id: "user-owner",
    shared_with_user_ids: [],
    title: "Architecture Chat",
    channel: "TEXT",
    visibility_scope: "PRIVATE",
    personality_version: 0,
    created_at: "2026-12-15T10:00:00Z",
    updated_at: "2026-12-15T10:00:00Z",
    ...overrides,
  };
}

function makeMessage(
  overrides: Partial<ChatMessageRecord> = {}
): ChatMessageRecord {
  return {
    id: "msg-1",
    conversation_id: "conv-1",
    user_id: "user-owner",
    visibility_scope: "PRIVATE",
    sender: "USER",
    content: "Hello IQBAL AI",
    epistemic_tier: null,
    citations: [],
    attachments: [],
    created_at: "2026-12-15T10:00:00Z",
    ...overrides,
  };
}

function renderChatPage(authOverrides: Partial<AuthContextValue> = {}) {
  const authValue = { ...makeAuth("OWNER"), ...authOverrides };
  return render(
    <AuthContext.Provider value={authValue}>
      <ChatPage health={HEALTH_OK} />
    </AuthContext.Provider>
  );
}

function createDeferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

describe("ChatPage", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    window.sessionStorage.clear();
  });

  it("renders loading state then empty state when no conversations exist", async () => {
    vi.spyOn(apiClient, "listConversations").mockResolvedValue({
      ok: true,
      statusCode: 200,
      data: { items: [], total: 0, limit: 50, skip: 0 },
      correlationId: "cid-empty",
      errorMessage: null,
    });

    renderChatPage();
    expect(screen.getByText(/Loading conversations\.\.\./i)).toBeInTheDocument();

    expect(
      await screen.findByText(/Start a conversation with IQBAL AI/i)
    ).toBeInTheDocument();
    expect(
      screen.getByText(/No conversations yet\. Send a message to start one\./i)
    ).toBeInTheDocument();
  });

  it("creates a new conversation, renders ordered messages, and reuses conversation_id on turn 2", async () => {
    vi.spyOn(apiClient, "listConversations").mockResolvedValue({
      ok: true,
      statusCode: 200,
      data: { items: [], total: 0, limit: 50, skip: 0 },
      correlationId: "cid-list",
      errorMessage: null,
    });

    const conv = makeConversation({
      id: "65f000000000000000000101",
      title: "First question",
      visibility_scope: "CONFIDENTIAL",
    });

    const sendSpy = vi
      .spyOn(apiClient, "sendChatMessage")
      .mockResolvedValueOnce({
        ok: true,
        statusCode: 200,
        data: {
          conversation: conv,
          user_message: makeMessage({
            id: "u1",
            conversation_id: conv.id,
            sender: "USER",
            content: "First question",
            visibility_scope: "CONFIDENTIAL",
          }),
          assistant_message: makeMessage({
            id: "a1",
            conversation_id: conv.id,
            sender: "TWIN",
            content: "First Gemini reply",
            epistemic_tier: "AI_INFERENCE",
            visibility_scope: "CONFIDENTIAL",
            created_at: "2026-12-15T10:00:01Z",
          }),
          model: "gemini-3.5-flash-lite",
        },
        correlationId: "cid-turn-1",
        errorMessage: null,
      })
      .mockResolvedValueOnce({
        ok: true,
        statusCode: 200,
        data: {
          conversation: conv,
          user_message: makeMessage({
            id: "u2",
            conversation_id: conv.id,
            sender: "USER",
            content: "Follow up question",
            visibility_scope: "CONFIDENTIAL",
            created_at: "2026-12-15T10:00:05Z",
          }),
          assistant_message: makeMessage({
            id: "a2",
            conversation_id: conv.id,
            sender: "TWIN",
            content: "Second Gemini reply",
            epistemic_tier: "AI_INFERENCE",
            visibility_scope: "CONFIDENTIAL",
            created_at: "2026-12-15T10:00:06Z",
          }),
          model: "gemini-3.5-flash-lite",
        },
        correlationId: "cid-turn-2",
        errorMessage: null,
      });

    renderChatPage();
    await screen.findByText(/Start a conversation with IQBAL AI/i);

    fireEvent.change(
      screen.getByLabelText(/Conversation visibility scope/i),
      { target: { value: "CONFIDENTIAL" } }
    );
    const input = screen.getByLabelText(/Message IQBAL AI/i);
    fireEvent.change(input, { target: { value: "First question" } });
    fireEvent.click(screen.getByRole("button", { name: /Send/i }));

    expect(await screen.findByText("First Gemini reply")).toBeInTheDocument();
    expect(screen.getAllByText("AI Inference").length).toBeGreaterThanOrEqual(1);
    expect(sendSpy).toHaveBeenNthCalledWith(1, "token-OWNER", {
      message: "First question",
      visibility_scope: "CONFIDENTIAL",
    });

    // Scope selector disappears once inside an existing conversation; turn 2 reuses conversation_id
    expect(
      screen.queryByLabelText(/Conversation visibility scope/i)
    ).not.toBeInTheDocument();

    fireEvent.change(input, { target: { value: "Follow up question" } });
    fireEvent.click(screen.getByRole("button", { name: /Send/i }));

    expect(await screen.findByText("Second Gemini reply")).toBeInTheDocument();
    expect(sendSpy).toHaveBeenNthCalledWith(2, "token-OWNER", {
      conversation_id: conv.id,
      message: "Follow up question",
    });

    // Verify DOM order of all 4 rendered messages inside the transcript
    const transcript = within(
      screen.getByRole("log", { name: /Chat messages/i })
    );
    const ordered = [
      transcript.getByText("First question"),
      transcript.getByText("First Gemini reply"),
      transcript.getByText("Follow up question"),
      transcript.getByText("Second Gemini reply"),
    ];
    for (let i = 0; i < ordered.length - 1; i++) {
      expect(
        ordered[i].compareDocumentPosition(ordered[i + 1]) &
          Node.DOCUMENT_POSITION_FOLLOWING
      ).toBeTruthy();
    }
  });

  it("loads conversation history on selection, enforces read-only shared view, and starts New Chat", async () => {
    const ownedConv = makeConversation({
      id: "conv-owned",
      user_id: "user-guest",
      title: "My Guest Chat",
      visibility_scope: "PUBLIC",
    });
    const sharedConv = makeConversation({
      id: "conv-shared",
      user_id: "user-owner",
      title: "Shared From Owner",
      visibility_scope: "PUBLIC",
    });

    vi.spyOn(apiClient, "listConversations").mockResolvedValue({
      ok: true,
      statusCode: 200,
      data: { items: [ownedConv, sharedConv], total: 2, limit: 50, skip: 0 },
      correlationId: "cid-convs",
      errorMessage: null,
    });

    const historySpy = vi
      .spyOn(apiClient, "listConversationMessages")
      .mockResolvedValue({
        ok: true,
        statusCode: 200,
        data: {
          conversation: sharedConv,
          items: [
            makeMessage({
              id: "m-xss",
              conversation_id: sharedConv.id,
              user_id: sharedConv.user_id,
              sender: "USER",
              content: "<script>alert(1)</script> Plain user prompt",
              visibility_scope: "PUBLIC",
            }),
            makeMessage({
              id: "m-reply",
              conversation_id: sharedConv.id,
              user_id: sharedConv.user_id,
              sender: "TWIN",
              content: "Safe twin answer",
              epistemic_tier: "AI_INFERENCE",
              visibility_scope: "PUBLIC",
            }),
          ],
          total: 2,
          limit: 100,
          skip: 0,
        },
        correlationId: "cid-hist",
        errorMessage: null,
      });

    renderChatPage(makeAuth("GUEST"));

    const sharedBtn = await screen.findByRole("button", {
      name: /Shared From Owner/i,
    });
    fireEvent.click(sharedBtn);

    expect(await screen.findByText("Safe twin answer")).toBeInTheDocument();
    expect(
      screen.getByText("<script>alert(1)</script> Plain user prompt")
    ).toBeInTheDocument();
    // Unsafe HTML must not execute or inject script elements
    expect(document.querySelectorAll("script").length).toBe(0);

    expect(historySpy).toHaveBeenCalledWith("token-GUEST", "conv-shared", {
      limit: 100,
      skip: 0,
    });
    expect(screen.getByText(/Shared \(Read-only\)/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/Message IQBAL AI/i)).toBeDisabled();

    // New Chat resets active conversation and re-enables composer bounded to GUEST allowed scopes
    fireEvent.click(screen.getAllByRole("button", { name: /New Chat/i })[0]);
    expect(
      await screen.findByText(/Start a conversation with IQBAL AI/i)
    ).toBeInTheDocument();
    const scopeSelect = screen.getByLabelText(
      /Conversation visibility scope/i
    ) as HTMLSelectElement;
    expect(Array.from(scopeSelect.options).map((o) => o.value)).toEqual([
      "PUBLIC",
    ]);
    expect(screen.getByLabelText(/Message IQBAL AI/i)).not.toBeDisabled();
  });

  it("displays clear errors for 401, 403, 404, 429, 502, 503, network failure, and invalid 200 payload", async () => {
    vi.spyOn(apiClient, "listConversations").mockResolvedValue({
      ok: true,
      statusCode: 200,
      data: { items: [], total: 0, limit: 50, skip: 0 },
      correlationId: "cid-list",
      errorMessage: null,
    });

    const cases = [
      {
        result: {
          ok: false,
          statusCode: 401,
          data: null,
          correlationId: "cid-401",
          errorMessage: "Authentication required.",
        },
        expectedText: /session has expired/i,
      },
      {
        result: {
          ok: false,
          statusCode: 403,
          data: null,
          correlationId: "cid-403",
          errorMessage: "Forbidden",
        },
        expectedText: /do not have permission/i,
      },
      {
        result: {
          ok: false,
          statusCode: 404,
          data: null,
          correlationId: "cid-404",
          errorMessage: "Conversation not found.",
        },
        expectedText: /could not be found/i,
      },
      {
        result: {
          ok: false,
          statusCode: 409,
          data: null,
          correlationId: "cid-409",
          errorMessage: "Conflict",
        },
        expectedText: /currently being processed/i,
      },
      {
        result: {
          ok: false,
          statusCode: 422,
          data: null,
          correlationId: "cid-422",
          errorMessage: "Validation failed.",
        },
        expectedText: /could not be validated/i,
      },
      {
        result: {
          ok: false,
          statusCode: 429,
          data: null,
          correlationId: "cid-429",
          retryAfterSeconds: 25,
          errorMessage: "Rate limit exceeded.",
        },
        expectedText: /wait 25 seconds/i,
      },
      {
        result: {
          ok: false,
          statusCode: 502,
          data: null,
          correlationId: "cid-502",
          errorMessage: "Bad Gateway",
        },
        expectedText: /temporarily unavailable/i,
      },
      {
        result: {
          ok: false,
          statusCode: 503,
          data: null,
          correlationId: "cid-503",
          errorMessage: "AI provider unavailable",
        },
        expectedText: /temporarily unavailable/i,
      },
      {
        result: {
          ok: false,
          statusCode: 504,
          data: null,
          correlationId: "cid-504",
          errorMessage: "Gateway Timeout",
        },
        expectedText: /response timed out/i,
      },
      {
        result: {
          ok: false,
          statusCode: null,
          data: null,
          correlationId: null,
          errorMessage: "Unable to reach the backend API.",
        },
        expectedText: /Unable to reach the backend API/i,
      },
      {
        result: {
          ok: true,
          statusCode: 200,
          data: {} as never,
          correlationId: "cid-bad-200",
          errorMessage: null,
        },
        expectedText: /unexpected or incomplete response/i,
      },
    ];

    const sendSpy = vi.spyOn(apiClient, "sendChatMessage");
    for (const item of cases) {
      sendSpy.mockResolvedValueOnce(item.result);
    }

    renderChatPage();
    await screen.findByText(/Start a conversation with IQBAL AI/i);

    const input = screen.getByLabelText(/Message IQBAL AI/i);
    const sendButton = screen.getByRole("button", { name: /Send/i });

    // Blank/whitespace-only message shows validation error without calling API
    fireEvent.change(input, { target: { value: "   " } });
    fireEvent.click(sendButton);
    expect(screen.getByRole("alert")).toHaveTextContent(
      /Please enter a message before sending/i
    );
    expect(sendSpy).not.toHaveBeenCalled();

    for (const item of cases) {
      fireEvent.change(input, { target: { value: "Trigger test error" } });
      fireEvent.click(sendButton);
      await waitFor(() => {
        expect(screen.getByRole("alert")).toHaveTextContent(item.expectedText);
      });
    }
  });

  it("handles null/rejected getAccessToken safely without wedging buttons and never auto-retries POST 401", async () => {
    const listSpy = vi
      .spyOn(apiClient, "listConversations")
      .mockResolvedValue({
        ok: true,
        statusCode: 200,
        data: { items: [], total: 0, limit: 50, skip: 0 },
        correlationId: "cid-ok",
        errorMessage: null,
      });

    // Case A: null token on initial load recovers cleanly and offers recovery buttons
    const nullLoadView = renderChatPage({
      getAccessToken: vi.fn().mockResolvedValue(null),
    });
    expect(
      await screen.findByText(/Authentication token is unavailable/i)
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Re-verify session/i })
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Send/i })).not.toBeDisabled();
    nullLoadView.unmount();

    // Case B: rejected token on load then rejected token on submit resets states cleanly
    const tokenMock = vi
      .fn()
      .mockRejectedValueOnce(new Error("Firebase internal failure"))
      .mockResolvedValueOnce("valid-tok")
      .mockRejectedValueOnce(new Error("Refresh failed on send"));

    renderChatPage({ getAccessToken: tokenMock });
    expect(
      await screen.findByText(/Authentication token is unavailable/i)
    ).toBeInTheDocument();

    // Refresh recovers list cleanly (await listSpy call before submitting)
    fireEvent.click(screen.getByRole("button", { name: /Refresh/i }));
    await waitFor(() => {
      expect(listSpy).toHaveBeenCalledTimes(1);
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    });

    // Submit when getAccessToken rejects must re-enable Send button immediately
    fireEvent.change(screen.getByLabelText(/Message IQBAL AI/i), {
      target: { value: "Hello" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Send/i }));
    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(
        /Authentication token is unavailable/i
      );
      expect(screen.getByRole("button", { name: /Send/i })).not.toBeDisabled();
    });

    // Case C: GET 401 triggers 1 forced token refresh, while POST 401 NEVER auto-retries
    listSpy
      .mockResolvedValueOnce({
        ok: false,
        statusCode: 401,
        data: null,
        correlationId: "cid-401-get",
        errorMessage: "Expired",
      })
      .mockResolvedValueOnce({
        ok: true,
        statusCode: 200,
        data: { items: [], total: 0, limit: 50, skip: 0 },
        correlationId: "cid-200-retry",
        errorMessage: null,
      });
    tokenMock.mockResolvedValue("fresh-jwt");

    fireEvent.click(screen.getByRole("button", { name: /Refresh/i }));
    await waitFor(() => {
      expect(listSpy).toHaveBeenCalledTimes(3); // +2 calls on this refresh
      expect(tokenMock).toHaveBeenCalledWith(true);
    });

    const postSpy = vi
      .spyOn(apiClient, "sendChatMessage")
      .mockResolvedValue({
        ok: false,
        statusCode: 401,
        data: null,
        correlationId: "cid-401-post",
        errorMessage: "Expired",
      });
    fireEvent.change(screen.getByLabelText(/Message IQBAL AI/i), {
      target: { value: "Do not duplicate" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Send/i }));
    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(/session has expired/i);
    });
    expect(postSpy).toHaveBeenCalledTimes(1);
  });

  it("restores valid stored conversation, cleans up 403/404 storage, and isolates state on user switch", async () => {
    const convA = makeConversation({
      id: "conv-stored-a",
      user_id: "user-owner",
      title: "User A Stored Chat",
    });

    // 1. Valid sessionStorage restores conversation and loads its history (including SYSTEM sender)
    window.sessionStorage.setItem("iqbal_ai_active_conv_user-owner", convA.id);
    vi.spyOn(apiClient, "listConversations").mockResolvedValueOnce({
      ok: true,
      statusCode: 200,
      data: { items: [convA], total: 1, limit: 50, skip: 0 },
      correlationId: "cid-a",
      errorMessage: null,
    });
    vi.spyOn(apiClient, "listConversationMessages").mockResolvedValueOnce({
      ok: true,
      statusCode: 200,
      data: {
        conversation: convA,
        items: [
          makeMessage({
            id: "m-sys",
            conversation_id: convA.id,
            sender: "SYSTEM",
            content: "Restored system notice",
          }),
        ],
        total: 1,
        limit: 100,
        skip: 0,
      },
      correlationId: "cid-a-msgs",
      errorMessage: null,
    });

    const authA = makeAuth("OWNER");
    const { rerender } = render(
      <AuthContext.Provider value={authA}>
        <ChatPage health={HEALTH_OK} />
      </AuthContext.Provider>
    );
    expect(await screen.findByText("Restored system notice")).toBeInTheDocument();
    expect(screen.getByText("System")).toBeInTheDocument();

    // 2. Switching authenticated user while mounted immediately clears User A data & ignores delayed User A reply
    const delayedListForUserB = createDeferred<
      ApiResult<{ items: ConversationSummary[]; total: number; limit: number; skip: number }>
    >();
    vi.spyOn(apiClient, "listConversations").mockReturnValueOnce(
      delayedListForUserB.promise
    );

    const authB = makeAuth("GUEST");
    rerender(
      <AuthContext.Provider value={authB}>
        <ChatPage health={HEALTH_OK} />
      </AuthContext.Provider>
    );

    expect(
      screen.queryByText("Restored system notice")
    ).not.toBeInTheDocument();
    expect(screen.queryByText("User A Stored Chat")).not.toBeInTheDocument();

    // User B has inaccessible stored ID -> cleaned up automatically on list load
    window.sessionStorage.setItem(
      "iqbal_ai_active_conv_user-guest",
      "conv-forbidden"
    );
    await act(async () => {
      delayedListForUserB.resolve({
        ok: true,
        statusCode: 200,
        data: { items: [], total: 0, limit: 50, skip: 0 },
        correlationId: "cid-b",
        errorMessage: null,
      });
    });

    expect(
      await screen.findByText(/Start a conversation with IQBAL AI/i)
    ).toBeInTheDocument();
    expect(
      window.sessionStorage.getItem("iqbal_ai_active_conv_user-guest")
    ).toBeNull();
  });

  it("discards stale history responses across switching, New Chat, and validates malformed items", async () => {
    const convA = makeConversation({ id: "conv-a", title: "Thread Alpha" });
    const convB = makeConversation({ id: "conv-b", title: "Thread Beta" });

    vi.spyOn(apiClient, "listConversations").mockResolvedValue({
      ok: true,
      statusCode: 200,
      data: { items: [convA, convB], total: 2, limit: 50, skip: 0 },
      correlationId: "cid-list",
      errorMessage: null,
    });

    const deferredA = createDeferred<ApiResult<MessageListResponse>>();
    const deferredB = createDeferred<ApiResult<MessageListResponse>>();

    const historySpy = vi
      .spyOn(apiClient, "listConversationMessages")
      .mockImplementation((_token, conversationId) => {
        if (conversationId === "conv-a") return deferredA.promise;
        return deferredB.promise;
      });

    renderChatPage();
    const btnA = await screen.findByRole("button", { name: /Thread Alpha/i });
    const btnB = screen.getByRole("button", { name: /Thread Beta/i });

    // Select A -> composer is disabled while history loads
    fireEvent.click(btnA);
    expect(screen.getByLabelText(/Message IQBAL AI/i)).toBeDisabled();
    expect(screen.getByRole("button", { name: /Send/i })).toBeDisabled();
    await waitFor(() => {
      expect(historySpy).toHaveBeenCalledTimes(1);
    });

    // Switch to B before A resolves
    fireEvent.click(btnB);
    await waitFor(() => {
      expect(historySpy).toHaveBeenCalledTimes(2);
    });
    await act(async () => {
      deferredB.resolve({
        ok: true,
        statusCode: 200,
        data: {
          conversation: convB,
          items: [
            makeMessage({
              id: "msg-b",
              conversation_id: convB.id,
              sender: "TWIN",
              content: "Beta message only",
              epistemic_tier: "AI_INFERENCE",
            }),
          ],
          total: 1,
          limit: 100,
          skip: 0,
        },
        correlationId: "cid-b",
        errorMessage: null,
      });
    });
    expect(await screen.findByText("Beta message only")).toBeInTheDocument();

    // Now stale response A arrives -> MUST NOT overwrite Thread Beta
    await act(async () => {
      deferredA.resolve({
        ok: true,
        statusCode: 200,
        data: {
          conversation: convA,
          items: [
            makeMessage({
              id: "msg-a",
              conversation_id: convA.id,
              sender: "TWIN",
              content: "Stale Alpha message",
            }),
          ],
          total: 1,
          limit: 100,
          skip: 0,
        },
        correlationId: "cid-a",
        errorMessage: null,
      });
    });
    expect(screen.queryByText("Stale Alpha message")).not.toBeInTheDocument();
    expect(screen.getByText("Beta message only")).toBeInTheDocument();

    // Start pending load on A, wait until API request is in-flight, click New Chat,
    // submit a fresh turn, and resolve stale history afterward -> newly submitted turn stays intact!
    const deferredNewRace = createDeferred<ApiResult<MessageListResponse>>();
    historySpy.mockReturnValueOnce(deferredNewRace.promise);
    fireEvent.click(btnA);
    await waitFor(() => {
      expect(historySpy).toHaveBeenCalledTimes(3);
    });
    fireEvent.click(screen.getByRole("button", { name: /New Chat/i }));

    vi.spyOn(apiClient, "sendChatMessage").mockResolvedValueOnce({
      ok: true,
      statusCode: 200,
      data: {
        conversation: makeConversation({
          id: "conv-fresh",
          title: "Fresh Submit",
          visibility_scope: "PUBLIC",
        }),
        user_message: makeMessage({
          id: "m-fresh-u",
          conversation_id: "conv-fresh",
          sender: "USER",
          content: "Fresh turn",
          visibility_scope: "PUBLIC",
        }),
        assistant_message: makeMessage({
          id: "m-fresh-a",
          conversation_id: "conv-fresh",
          sender: "TWIN",
          content: "Fresh turn reply",
          epistemic_tier: "AI_INFERENCE",
          visibility_scope: "PUBLIC",
        }),
        model: "gemini-3.5-flash-lite",
      },
      correlationId: "cid-fresh",
      errorMessage: null,
    });
    fireEvent.change(screen.getByLabelText(/Message IQBAL AI/i), {
      target: { value: "Fresh turn" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Send/i }));
    expect(await screen.findByText("Fresh turn reply")).toBeInTheDocument();

    await act(async () => {
      deferredNewRace.resolve({
        ok: true,
        statusCode: 200,
        data: {
          conversation: convA,
          items: [
            makeMessage({
              id: "msg-race",
              conversation_id: convA.id,
              sender: "TWIN",
              content: "Should not appear after New Chat",
            }),
          ],
          total: 1,
          limit: 100,
          skip: 0,
        },
        correlationId: "cid-race",
        errorMessage: null,
      });
    });
    expect(
      screen.queryByText("Should not appear after New Chat")
    ).not.toBeInTheDocument();
    expect(screen.getByText("Fresh turn reply")).toBeInTheDocument();

    // Malformed element [null] inside 200 items fails runtime guard safely without crashing
    vi.spyOn(apiClient, "listConversationMessages").mockResolvedValueOnce({
      ok: true,
      statusCode: 200,
      data: {
        conversation: convA,
        items: [null as unknown as ChatMessageRecord],
        total: 1,
        limit: 100,
        skip: 0,
      },
      correlationId: "cid-corrupt",
      errorMessage: null,
    });
    fireEvent.click(btnA);
    expect(
      await screen.findByText(/unexpected or incomplete response/i)
    ).toBeInTheDocument();
  });

  it("clears conversation loading indicator when restoring a stored conversation on mount", async () => {
    const conv1 = makeConversation({
      id: "conv-stored-1",
      title: "First Saved Thread",
    });
    const conv2 = makeConversation({
      id: "conv-stored-2",
      title: "Second Saved Thread",
    });
    const conv3 = makeConversation({
      id: "conv-stored-3",
      title: "Third Saved Thread",
    });

    writeStoredConversationId("user-owner", conv2.id);

    vi.spyOn(apiClient, "listConversations").mockResolvedValueOnce({
      ok: true,
      statusCode: 200,
      data: {
        items: [conv1, conv2, conv3],
        total: 3,
        limit: 50,
        skip: 0,
      },
      correlationId: "cid-conv-3",
      errorMessage: null,
    });

    vi.spyOn(apiClient, "listConversationMessages").mockResolvedValueOnce({
      ok: true,
      statusCode: 200,
      data: {
        conversation: conv2,
        items: [
          makeMessage({
            id: "stored-u1",
            conversation_id: conv2.id,
            sender: "USER",
            content: "Restored user prompt",
          }),
          makeMessage({
            id: "stored-a1",
            conversation_id: conv2.id,
            sender: "TWIN",
            content: "Restored Gemini answer",
            epistemic_tier: "AI_INFERENCE",
          }),
        ],
        total: 2,
        limit: 100,
        skip: 0,
      },
      correlationId: "cid-hist-2",
      errorMessage: null,
    });

    renderChatPage();

    expect(
      await screen.findByText("Restored Gemini answer")
    ).toBeInTheDocument();
    expect(screen.getByText("Restored user prompt")).toBeInTheDocument();

    const sidebar = screen.getByLabelText(/Conversation history list/i);
    expect(
      within(sidebar).queryByText(/Loading conversations\.\.\./i)
    ).not.toBeInTheDocument();
    expect(within(sidebar).getByText("First Saved Thread")).toBeInTheDocument();
    expect(
      within(sidebar).getByText("Second Saved Thread")
    ).toBeInTheDocument();
    expect(within(sidebar).getByText("Third Saved Thread")).toBeInTheDocument();
    expect(screen.getByText("3")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Refresh/i })).toBeEnabled();
  });

  it("does not leave conversation loading stuck when New Chat is clicked mid-load", async () => {
    const conv1 = makeConversation({
      id: "conv-inflight-1",
      title: "Previously Stored Chat",
    });
    writeStoredConversationId("user-owner", conv1.id);

    const deferredList = createDeferred<ApiResult<ConversationListResponse>>();
    vi.spyOn(apiClient, "listConversations").mockReturnValueOnce(
      deferredList.promise
    );
    const historySpy = vi.spyOn(apiClient, "listConversationMessages");

    renderChatPage();
    expect(screen.getByText(/Loading conversations\.\.\./i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /New Chat/i }));

    await act(async () => {
      deferredList.resolve({
        ok: true,
        statusCode: 200,
        data: {
          items: [conv1],
          total: 1,
          limit: 50,
          skip: 0,
        },
        correlationId: "cid-inflight",
        errorMessage: null,
      });
    });

    const sidebar = screen.getByLabelText(/Conversation history list/i);
    expect(
      await within(sidebar).findByText("Previously Stored Chat")
    ).toBeInTheDocument();
    expect(
      within(sidebar).queryByText(/Loading conversations\.\.\./i)
    ).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Refresh/i })).toBeEnabled();
    expect(historySpy).not.toHaveBeenCalled();
    expect(screen.getByText("New Conversation")).toBeInTheDocument();
  });

  it("clears submitting state after a 403 error triggers conversation refresh", async () => {
    const conv1 = makeConversation({
      id: "conv-403-refresh",
      title: "Shared Thread",
    });

    const listSpy = vi
      .spyOn(apiClient, "listConversations")
      .mockResolvedValueOnce({
        ok: true,
        statusCode: 200,
        data: { items: [conv1], total: 1, limit: 50, skip: 0 },
        correlationId: "cid-init",
        errorMessage: null,
      })
      .mockResolvedValueOnce({
        ok: true,
        statusCode: 200,
        data: { items: [], total: 0, limit: 50, skip: 0 },
        correlationId: "cid-refresh-403",
        errorMessage: null,
      });

    vi.spyOn(apiClient, "listConversationMessages").mockResolvedValueOnce({
      ok: true,
      statusCode: 200,
      data: {
        conversation: conv1,
        items: [
          makeMessage({
            id: "msg-existing",
            conversation_id: conv1.id,
            sender: "USER",
            content: "Initial message",
          }),
        ],
        total: 1,
        limit: 100,
        skip: 0,
      },
      correlationId: "cid-hist",
      errorMessage: null,
    });

    vi.spyOn(apiClient, "sendChatMessage").mockResolvedValueOnce({
      ok: false,
      statusCode: 403,
      data: null,
      correlationId: "cid-403",
      errorMessage: "Permission denied.",
    });

    renderChatPage();
    fireEvent.click(await screen.findByText("Shared Thread"));
    expect(await screen.findByText("Initial message")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/Message IQBAL AI/i), {
      target: { value: "Attempt post" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Send/i }));

    expect(
      await screen.findByText(/do not have permission/i)
    ).toBeInTheDocument();
    await waitFor(() => {
      expect(listSpy).toHaveBeenCalledTimes(2);
    });

    expect(screen.queryByText(/Sending\.\.\./i)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Send$/i })).toBeEnabled();
    expect(
      screen.queryByText(/Loading conversations\.\.\./i)
    ).not.toBeInTheDocument();
  });

  it("renders grounded citations with epistemic/verification badges and omits Sources when empty", async () => {
    const conv = makeConversation({
      id: "conv-citations-1",
      title: "Architecture Chat",
      visibility_scope: "PRIVATE",
      personality_version: 2,
    });

    vi.spyOn(apiClient, "listConversations").mockResolvedValueOnce({
      ok: true,
      statusCode: 200,
      data: { items: [conv], total: 1, limit: 50, skip: 0 },
      correlationId: "cid-c-list",
      errorMessage: null,
    });

    vi.spyOn(apiClient, "listConversationMessages").mockResolvedValueOnce({
      ok: true,
      statusCode: 200,
      data: {
        conversation: conv,
        items: [
          makeMessage({
            id: "u-q1",
            conversation_id: conv.id,
            sender: "USER",
            content: "Where do you work?",
            visibility_scope: "PRIVATE",
          }),
          makeMessage({
            id: "a-r1",
            conversation_id: conv.id,
            sender: "TWIN",
            content: "According to your confirmed bio, you design AI systems.",
            epistemic_tier: "VERIFIED_FACT",
            visibility_scope: "PRIVATE",
            citations: [
              {
                document_id: "doc-1",
                chunk_id: "chunk-1",
                title: "Iqbal Biography",
                chunk_index: 2,
                visibility_scope: "PRIVATE",
                epistemic_tier: "VERIFIED_FACT",
                verification_status: "OWNER_CONFIRMED",
                source_origin: "owner_upload",
                score: 0.92,
              },
            ],
          }),
          makeMessage({
            id: "a-r2",
            conversation_id: conv.id,
            sender: "TWIN",
            content: "No knowledge documents matched this speculative question.",
            epistemic_tier: "AI_INFERENCE",
            visibility_scope: "PRIVATE",
            citations: [],
          }),
        ],
        total: 3,
        limit: 100,
        skip: 0,
      },
      correlationId: "cid-c-hist",
      errorMessage: null,
    });

    renderChatPage();
    fireEvent.click(await screen.findByText("Architecture Chat"));

    expect(await screen.findByText("Persona v2")).toBeInTheDocument();
    const sourcesBox = await screen.findByLabelText("Message sources");
    expect(within(sourcesBox).getByText("Iqbal Biography")).toBeInTheDocument();
    expect(within(sourcesBox).getByText("Chunk #2")).toBeInTheDocument();
    expect(within(sourcesBox).getByText("92% match")).toBeInTheDocument();
    expect(within(sourcesBox).getByText("Owner Confirmed")).toBeInTheDocument();
    expect(within(sourcesBox).getByText("Verified Fact")).toBeInTheDocument();
    expect(within(sourcesBox).getByText("Private")).toBeInTheDocument();
    expect(
      within(sourcesBox).getByText(/Origin: owner_upload/i)
    ).toBeInTheDocument();

    // Only 1 Sources section exists (empty citations array renders nothing).
    expect(screen.getAllByLabelText("Message sources")).toHaveLength(1);
  });
});
