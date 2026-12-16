import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AuthContext, type AuthContextValue } from "../context/AuthContext";
import { apiClient } from "../services/apiClient";
import type {
  DocumentChunkRecord,
  DocumentRecord,
  UserRole,
} from "../types/api";
import { KnowledgeBasePage } from "./KnowledgeBasePage";

function makeAuth(role: UserRole = "OWNER", id = `id-${role}`): AuthContextValue {
  return {
    status: "authenticated",
    user: {
      id,
      email: `${role.toLowerCase()}@example.com`,
      display_name: role,
      role,
      allowed_scopes:
        role === "OWNER"
          ? ["PUBLIC", "TRUSTED", "PRIVATE", "CONFIDENTIAL"]
          : ["PUBLIC", "TRUSTED"],
      can_access_cloned_voice: role === "OWNER",
      can_access_avatar: role === "OWNER",
      is_active: true,
    },
    errorMessage: null,
    login: vi.fn(),
    logout: vi.fn(),
    getAccessToken: vi.fn().mockResolvedValue(`token-${id}`),
    refreshProfile: vi.fn(),
  };
}

function makeDocument(overrides: Partial<DocumentRecord> = {}): DocumentRecord {
  return {
    id: "doc-1",
    title: "Architecture Spec",
    source_type: "markdown",
    source_origin: "owner_upload",
    original_filename: "spec.md",
    file_size_bytes: 2048,
    file_hash: "sha256-abc",
    visibility_scope: "PRIVATE",
    epistemic_tier: "AI_INFERENCE",
    verification_status: "UNVERIFIED",
    tags: ["architecture"],
    ingestion_status: "INDEXED",
    version: 1,
    chunk_count: 1,
    expected_chunk_count: 1,
    metadata_sync_verified: true,
    requires_reindex: false,
    embedding_model: "gemini-embedding-001",
    embedding_model_version: "001",
    embedding_dimensions: 768,
    last_error: null,
    uploaded_by: "id-OWNER",
    confirmed_by: null,
    confirmed_at: null,
    created_at: "2026-12-16T10:00:00Z",
    updated_at: "2026-12-16T10:00:00Z",
    ...overrides,
  };
}

function makeChunk(
  overrides: Partial<DocumentChunkRecord> = {}
): DocumentChunkRecord {
  return {
    id: "chunk-1",
    document_id: "doc-1",
    chunk_index: 0,
    content: "IQBAL AI stores vectors in MongoDB with deterministic chunking.",
    visibility_scope: "PRIVATE",
    epistemic_tier: "AI_INFERENCE",
    verification_status: "UNVERIFIED",
    embedding_model: "gemini-embedding-001",
    embedding_model_version: "001",
    embedding_dimensions: 768,
    token_count: 14,
    document_title: "Architecture Spec",
    source_origin: "owner_upload",
    created_at: "2026-12-16T10:00:00Z",
    ...overrides,
  };
}

function renderKnowledgePage(auth: AuthContextValue = makeAuth("OWNER")) {
  return render(
    <AuthContext.Provider value={auth}>
      <MemoryRouter>
        <KnowledgeBasePage />
      </MemoryRouter>
    </AuthContext.Provider>
  );
}

describe("KnowledgeBasePage", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("lists documents, inspects chunks without raw vectors, updates metadata, confirms verification, reindexes, and deletes with confirmation", async () => {
    const doc1 = makeDocument();
    const docUpdated = makeDocument({
      title: "Architecture Spec Revised",
      visibility_scope: "TRUSTED",
    });
    const docConfirmed = makeDocument({
      title: "Architecture Spec Revised",
      visibility_scope: "TRUSTED",
      verification_status: "OWNER_CONFIRMED",
      epistemic_tier: "VERIFIED_FACT",
      confirmed_by: "id-OWNER",
      confirmed_at: "2026-12-16T11:00:00Z",
    });

    vi.spyOn(apiClient, "listDocuments").mockResolvedValue({
      ok: true,
      statusCode: 200,
      data: { items: [doc1], total: 1, limit: 10, skip: 0 },
      correlationId: "cid-k-list",
      errorMessage: null,
    });
    vi.spyOn(apiClient, "getDocument").mockResolvedValue({
      ok: true,
      statusCode: 200,
      data: doc1,
      correlationId: "cid-k-det",
      errorMessage: null,
    });
    vi.spyOn(apiClient, "listDocumentChunks").mockResolvedValue({
      ok: true,
      statusCode: 200,
      data: {
        document_id: "doc-1",
        items: [makeChunk()],
        total: 1,
        limit: 10,
        skip: 0,
      },
      correlationId: "cid-k-chunks",
      errorMessage: null,
    });
    const updateSpy = vi
      .spyOn(apiClient, "updateDocument")
      .mockResolvedValueOnce({
        ok: true,
        statusCode: 200,
        data: docUpdated,
        correlationId: "cid-k-upd",
        errorMessage: null,
      });
    const confirmSpy = vi
      .spyOn(apiClient, "confirmDocument")
      .mockResolvedValueOnce({
        ok: true,
        statusCode: 200,
        data: docConfirmed,
        correlationId: "cid-k-conf",
        errorMessage: null,
      });
    const reindexSpy = vi
      .spyOn(apiClient, "reindexDocument")
      .mockResolvedValueOnce({
        ok: true,
        statusCode: 200,
        data: docConfirmed,
        correlationId: "cid-k-reidx",
        errorMessage: null,
      });
    const deleteSpy = vi
      .spyOn(apiClient, "deleteDocument")
      .mockResolvedValueOnce({
        ok: true,
        statusCode: 200,
        data: { deleted: true, document_id: "doc-1", deleted_chunks: 1 },
        correlationId: "cid-k-del",
        errorMessage: null,
      });

    renderKnowledgePage();
    fireEvent.click(await screen.findByText("Architecture Spec"));

    // Chunk content rendered without raw vector arrays
    expect(
      await screen.findByText(
        /IQBAL AI stores vectors in MongoDB with deterministic chunking\./i
      )
    ).toBeInTheDocument();
    expect(screen.getByText(/Chunk #0/i)).toBeInTheDocument();

    // Metadata update
    fireEvent.change(screen.getByLabelText("Edit Title"), {
      target: { value: "Architecture Spec Revised" },
    });
    fireEvent.change(screen.getByLabelText("Edit Visibility Scope"), {
      target: { value: "TRUSTED" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Save Metadata/i }));
    await waitFor(() => {
      expect(updateSpy).toHaveBeenCalledWith("token-id-OWNER", "doc-1", {
        title: "Architecture Spec Revised",
        source_origin: "owner_upload",
        visibility_scope: "TRUSTED",
        tags: ["architecture"],
      });
    });

    // Explicit Owner verification confirmation
    fireEvent.change(screen.getByLabelText("Verification Status"), {
      target: { value: "OWNER_CONFIRMED" },
    });
    fireEvent.click(
      screen.getByRole("button", { name: /Apply Verification Status/i })
    );
    await waitFor(() => {
      expect(confirmSpy).toHaveBeenCalledWith("token-id-OWNER", "doc-1", {
        verification_status: "OWNER_CONFIRMED",
        epistemic_tier: "VERIFIED_FACT",
      });
    });

    // Reindex
    fireEvent.click(screen.getByRole("button", { name: /Reindex/i }));
    await waitFor(() => {
      expect(reindexSpy).toHaveBeenCalledWith("token-id-OWNER", "doc-1");
    });

    // Delete requires confirmation first
    fireEvent.click(screen.getByRole("button", { name: /^Delete$/i }));
    expect(deleteSpy).not.toHaveBeenCalled();
    expect(
      screen.getByRole("alertdialog", { name: /Confirm document deletion/i })
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Confirm Delete/i }));
    await waitFor(() => {
      expect(deleteSpy).toHaveBeenCalledWith("token-id-OWNER", "doc-1");
    });
  });

  it("rejects files over 5 MB client-side and creates manual notes as UNVERIFIED", async () => {
    vi.spyOn(apiClient, "listDocuments").mockResolvedValue({
      ok: true,
      statusCode: 200,
      data: { items: [], total: 0, limit: 10, skip: 0 },
      correlationId: "cid-k-empty",
      errorMessage: null,
    });
    const uploadSpy = vi.spyOn(apiClient, "uploadDocument");
    const noteDoc = makeDocument({
      id: "doc-note-1",
      title: "Career Summary",
      source_type: "manual_note",
      source_origin: "owner_manual",
      original_filename: null,
      verification_status: "UNVERIFIED",
      epistemic_tier: "AI_INFERENCE",
    });
    const noteSpy = vi
      .spyOn(apiClient, "createManualNote")
      .mockResolvedValueOnce({
        ok: true,
        statusCode: 201,
        data: noteDoc,
        correlationId: "cid-k-note",
        errorMessage: null,
      });
    vi.spyOn(apiClient, "listDocumentChunks").mockResolvedValue({
      ok: true,
      statusCode: 200,
      data: {
        document_id: "doc-note-1",
        items: [],
        total: 0,
        limit: 10,
        skip: 0,
      },
      correlationId: "cid-k-note-chunks",
      errorMessage: null,
    });

    renderKnowledgePage();
    await screen.findByText(/No documents found/i);

    // Oversized file > 5 MB
    const bigFile = new File(["x"], "huge.txt", { type: "text/plain" });
    Object.defineProperty(bigFile, "size", { value: 5 * 1024 * 1024 + 1 });
    fireEvent.change(
      screen.getByLabelText(/Document File \(PDF, TXT, Markdown, JSON/i),
      { target: { files: [bigFile] } }
    );
    fireEvent.click(screen.getByRole("button", { name: /Upload Document/i }));
    expect(
      await screen.findByText(/File exceeds the 5 MB limit/i)
    ).toBeInTheDocument();
    expect(uploadSpy).not.toHaveBeenCalled();

    // Switch to Manual Note tab & submit note
    fireEvent.click(screen.getByRole("tab", { name: /Manual Note/i }));
    fireEvent.change(screen.getByLabelText("Note Title"), {
      target: { value: "Career Summary" },
    });
    fireEvent.change(screen.getByLabelText("Note Content"), {
      target: { value: "Built IQBAL AI architecture cleanly." },
    });
    fireEvent.click(
      screen.getByRole("button", { name: /Create Manual Note/i })
    );

    await waitFor(() => {
      expect(noteSpy).toHaveBeenCalledWith("token-id-OWNER", {
        title: "Career Summary",
        content: "Built IQBAL AI architecture cleanly.",
        visibility_scope: "PRIVATE",
        source_origin: "owner_manual",
        tags: [],
      });
    });
  });

  it("blocks non-owners cleanly, displays API errors with retry hint, and clears state on account switch", async () => {
    const nonOwnerView = renderKnowledgePage(makeAuth("TRUSTED"));
    expect(
      screen.getByText(/Owner role is required to manage Knowledge Base/i)
    ).toBeInTheDocument();
    nonOwnerView.unmount();

    const listSpy = vi
      .spyOn(apiClient, "listDocuments")
      .mockResolvedValueOnce({
        ok: false,
        statusCode: 429,
        data: null,
        retryAfterSeconds: 18,
        correlationId: "cid-429",
        errorMessage: "Too many knowledge requests.",
      })
      .mockResolvedValueOnce({
        ok: true,
        statusCode: 200,
        data: {
          items: [makeDocument({ id: "doc-u2", title: "Owner 2 Doc" })],
          total: 1,
          limit: 10,
          skip: 0,
        },
        correlationId: "cid-u2",
        errorMessage: null,
      });

    const auth1 = makeAuth("OWNER", "owner-1");
    const { rerender } = render(
      <AuthContext.Provider value={auth1}>
        <MemoryRouter>
          <KnowledgeBasePage />
        </MemoryRouter>
      </AuthContext.Provider>
    );

    expect(
      await screen.findByText(/Too many knowledge requests\. Retry after 18s\./i)
    ).toBeInTheDocument();
    expect(screen.getByText(/cid: cid-429/i)).toBeInTheDocument();

    const auth2 = makeAuth("OWNER", "owner-2");
    rerender(
      <AuthContext.Provider value={auth2}>
        <MemoryRouter>
          <KnowledgeBasePage />
        </MemoryRouter>
      </AuthContext.Provider>
    );

    expect(await screen.findByText("Owner 2 Doc")).toBeInTheDocument();
    expect(listSpy).toHaveBeenCalledTimes(2);
    expect(screen.queryByText(/cid: cid-429/i)).not.toBeInTheDocument();
  });

  it("discards in-flight mutation results if user changes mid-request", async () => {
    const doc1 = makeDocument({ id: "doc-u1", title: "Owner 1 Doc" });
    const doc2 = makeDocument({ id: "doc-u2", title: "Owner 2 Clean Doc" });

    vi.spyOn(apiClient, "listDocuments")
      .mockResolvedValueOnce({
        ok: true,
        statusCode: 200,
        data: { items: [doc1], total: 1, limit: 10, skip: 0 },
        correlationId: "cid-list-1",
        errorMessage: null,
      })
      .mockResolvedValueOnce({
        ok: true,
        statusCode: 200,
        data: { items: [doc2], total: 1, limit: 10, skip: 0 },
        correlationId: "cid-list-2",
        errorMessage: null,
      });

    vi.spyOn(apiClient, "getDocument").mockResolvedValueOnce({
      ok: true,
      statusCode: 200,
      data: doc1,
      correlationId: "cid-det-1",
      errorMessage: null,
    });
    const chunksSpy = vi
      .spyOn(apiClient, "listDocumentChunks")
      .mockResolvedValue({
        ok: true,
        statusCode: 200,
        data: { document_id: doc1.id, items: [], total: 0, limit: 10, skip: 0 },
        correlationId: "cid-ch-1",
        errorMessage: null,
      });

    let resolveSlowUpdate:
      | ((value: Awaited<ReturnType<typeof apiClient.updateDocument>>) => void)
      | null = null;
    vi.spyOn(apiClient, "updateDocument").mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveSlowUpdate = resolve;
        })
    );

    const { rerender } = render(
      <AuthContext.Provider value={makeAuth("OWNER", "owner-1")}>
        <MemoryRouter>
          <KnowledgeBasePage />
        </MemoryRouter>
      </AuthContext.Provider>
    );

    fireEvent.click(await screen.findByText("Owner 1 Doc"));
    const editTitleInput = await screen.findByLabelText("Edit Title");
    fireEvent.change(editTitleInput, {
      target: { value: "Stale Owner 1 Update" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Save Metadata/i }));

    // Switch user while updateDocument is still in flight.
    rerender(
      <AuthContext.Provider value={makeAuth("OWNER", "owner-2")}>
        <MemoryRouter>
          <KnowledgeBasePage />
        </MemoryRouter>
      </AuthContext.Provider>
    );
    expect(await screen.findByText("Owner 2 Clean Doc")).toBeInTheDocument();

    const chunksCallsBeforeResolve = chunksSpy.mock.calls.length;
    await act(async () => {
      resolveSlowUpdate?.({
        ok: true,
        statusCode: 200,
        data: { ...doc1, title: "Stale Owner 1 Update" },
        correlationId: "cid-stale-upd",
        errorMessage: null,
      });
    });

    expect(
      screen.queryByText(/Stale Owner 1 Update/i)
    ).not.toBeInTheDocument();
    expect(screen.getByText("Owner 2 Clean Doc")).toBeInTheDocument();
    expect(chunksSpy).toHaveBeenCalledTimes(chunksCallsBeforeResolve);
  });
});
