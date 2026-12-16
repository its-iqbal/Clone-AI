import {
  AlertCircle,
  BookOpen,
  CheckCircle2,
  RefreshCw,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { DocumentDetailPanel } from "../components/knowledge/DocumentDetailPanel";
import { DocumentIngestionPanel } from "../components/knowledge/DocumentIngestionPanel";
import { Badge } from "../components/ui/Badge";
import { Button } from "../components/ui/Button";
import { Card } from "../components/ui/Card";
import { useAuth } from "../hooks/useAuth";
import { apiClient } from "../services/apiClient";
import type {
  ApiResult,
  ConfirmDocumentPayload,
  CreateManualNotePayload,
  DocumentChunkRecord,
  DocumentQueryParams,
  DocumentRecord,
  DocumentSourceType,
  IngestionStatus,
  UpdateDocumentPayload,
  UploadDocumentPayload,
  VerificationStatus,
  VisibilityScope,
} from "../types/api";
import {
  EPISTEMIC_META,
  INGESTION_STATUS_META,
  SCOPE_META,
  SOURCE_TYPE_LABELS,
  VERIFICATION_META,
  formatBytes,
} from "../utils/epistemic";

const DOCS_PAGE_SIZE = 10;
const CHUNKS_PAGE_SIZE = 10;

export function KnowledgeBasePage() {
  const { user, getAccessToken } = useAuth();
  const isOwner = user?.role === "OWNER";

  const [documents, setDocuments] = useState<DocumentRecord[]>([]);
  const [totalDocuments, setTotalDocuments] = useState(0);
  const [skip, setSkip] = useState(0);
  const [filterScope, setFilterScope] = useState<VisibilityScope | "">("");
  const [filterIngestion, setFilterIngestion] = useState<IngestionStatus | "">(
    ""
  );
  const [filterVerification, setFilterVerification] = useState<
    VerificationStatus | ""
  >("");
  const [filterSourceType, setFilterSourceType] = useState<
    DocumentSourceType | ""
  >("");

  const [selectedDocId, setSelectedDocId] = useState<string | null>(null);
  const [selectedDoc, setSelectedDoc] = useState<DocumentRecord | null>(null);
  const [chunks, setChunks] = useState<DocumentChunkRecord[]>([]);
  const [chunksTotal, setChunksTotal] = useState(0);
  const [chunksSkip, setChunksSkip] = useState(0);

  const [isLoadingList, setIsLoadingList] = useState(true);
  const [isLoadingDetail, setIsLoadingDetail] = useState(false);
  const [isLoadingChunks, setIsLoadingChunks] = useState(false);
  const [isMutating, setIsMutating] = useState(false);

  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [chunksError, setChunksError] = useState<string | null>(null);
  const [successMessage, setSuccessMessage] = useState<string | null>(null);
  const [lastCorrelationId, setLastCorrelationId] = useState<string | null>(
    null
  );

  const listSeqRef = useRef(0);
  const detailSeqRef = useRef(0);
  const chunksSeqRef = useRef(0);
  const prevUserIdRef = useRef<string | null>(user?.id ?? null);
  const activeUserIdRef = useRef<string | null>(user?.id ?? null);
  activeUserIdRef.current = user?.id ?? null;

  const acquireToken = useCallback(
    async (forceRefresh = false): Promise<string | null> => {
      try {
        const token = await getAccessToken(forceRefresh);
        if (!token) {
          setErrorMessage(
            "Unable to retrieve authentication token. Sign out and sign in again."
          );
          return null;
        }
        return token;
      } catch {
        setErrorMessage(
          "Authentication session error. Please re-authenticate and retry."
        );
        return null;
      }
    },
    [getAccessToken]
  );

  // Single forced token refresh retry for idempotent GETs only.
  const executeIdempotentGet = useCallback(
    async <T,>(
      requestFn: (token: string) => Promise<ApiResult<T>>
    ): Promise<ApiResult<T> | null> => {
      const token = await acquireToken(false);
      if (!token) {
        return null;
      }
      let result = await requestFn(token);
      if (result.statusCode === 401) {
        const refreshedToken = await acquireToken(true);
        if (!refreshedToken) {
          return result;
        }
        result = await requestFn(refreshedToken);
      }
      return result;
    },
    [acquireToken]
  );

  const formatApiError = (
    res: ApiResult<unknown>,
    fallback: string
  ): string => {
    const base = res.errorMessage ?? fallback;
    if (res.statusCode === 429 && res.retryAfterSeconds) {
      return `${base} Retry after ${res.retryAfterSeconds}s.`;
    }
    return base;
  };

  // Account switching isolation: reset all state when user?.id changes.
  useEffect(() => {
    const nextId = user?.id ?? null;
    if (prevUserIdRef.current !== nextId) {
      prevUserIdRef.current = nextId;
      listSeqRef.current += 1;
      detailSeqRef.current += 1;
      chunksSeqRef.current += 1;
      setDocuments([]);
      setTotalDocuments(0);
      setSkip(0);
      setSelectedDocId(null);
      setSelectedDoc(null);
      setChunks([]);
      setChunksTotal(0);
      setChunksSkip(0);
      setErrorMessage(null);
      setChunksError(null);
      setSuccessMessage(null);
      setLastCorrelationId(null);
      setIsMutating(false);
    }
  }, [user?.id]);

  const loadChunks = useCallback(
    async (documentId: string, nextChunksSkip: number) => {
      const seq = ++chunksSeqRef.current;
      const expectedUserId = activeUserIdRef.current;
      setIsLoadingChunks(true);
      setChunksError(null);

      try {
        const res = await executeIdempotentGet((token) =>
          apiClient.listDocumentChunks(token, documentId, {
            limit: CHUNKS_PAGE_SIZE,
            skip: nextChunksSkip,
          })
        );
        if (
          seq !== chunksSeqRef.current ||
          activeUserIdRef.current !== expectedUserId
        ) {
          return;
        }
        if (!res) {
          return;
        }
        if (res.correlationId) {
          setLastCorrelationId(res.correlationId);
        }
        if (!res.ok || !res.data) {
          setChunks([]);
          setChunksTotal(0);
          setChunksError(
            formatApiError(res, "Unable to load document chunks.")
          );
          return;
        }
        setChunks(res.data.items);
        setChunksTotal(res.data.total);
        setChunksSkip(res.data.skip);
      } finally {
        if (
          seq === chunksSeqRef.current &&
          activeUserIdRef.current === expectedUserId
        ) {
          setIsLoadingChunks(false);
        }
      }
    },
    [executeIdempotentGet]
  );

  const loadDocumentDetail = useCallback(
    async (documentId: string) => {
      const seq = ++detailSeqRef.current;
      const expectedUserId = activeUserIdRef.current;
      setIsLoadingDetail(true);

      try {
        const res = await executeIdempotentGet((token) =>
          apiClient.getDocument(token, documentId)
        );
        if (
          seq !== detailSeqRef.current ||
          activeUserIdRef.current !== expectedUserId
        ) {
          return;
        }
        if (!res) {
          return;
        }
        if (res.correlationId) {
          setLastCorrelationId(res.correlationId);
        }
        if (!res.ok || !res.data) {
          setErrorMessage(
            formatApiError(res, "Unable to load document details.")
          );
          return;
        }
        setSelectedDoc(res.data);
      } finally {
        if (
          seq === detailSeqRef.current &&
          activeUserIdRef.current === expectedUserId
        ) {
          setIsLoadingDetail(false);
        }
      }
    },
    [executeIdempotentGet]
  );

  const loadDocuments = useCallback(
    async (nextSkip = skip) => {
      if (!isOwner) {
        setIsLoadingList(false);
        return;
      }
      const seq = ++listSeqRef.current;
      const expectedUserId = activeUserIdRef.current;
      setIsLoadingList(true);
      setErrorMessage(null);

      try {
        const params: DocumentQueryParams = {
          limit: DOCS_PAGE_SIZE,
          skip: nextSkip,
        };
        if (filterScope) params.visibility_scope = filterScope;
        if (filterIngestion) params.ingestion_status = filterIngestion;
        if (filterVerification) params.verification_status = filterVerification;
        if (filterSourceType) params.source_type = filterSourceType;

        const res = await executeIdempotentGet((token) =>
          apiClient.listDocuments(token, params)
        );
        if (
          seq !== listSeqRef.current ||
          activeUserIdRef.current !== expectedUserId
        ) {
          return;
        }
        if (!res) {
          return;
        }
        if (res.correlationId) {
          setLastCorrelationId(res.correlationId);
        }
        if (!res.ok || !res.data) {
          setDocuments([]);
          setTotalDocuments(0);
          setErrorMessage(
            formatApiError(res, "Failed to load Knowledge Base documents.")
          );
          return;
        }
        setDocuments(res.data.items);
        setTotalDocuments(res.data.total);
        setSkip(res.data.skip);
      } finally {
        if (
          seq === listSeqRef.current &&
          activeUserIdRef.current === expectedUserId
        ) {
          setIsLoadingList(false);
        }
      }
    },
    [
      executeIdempotentGet,
      filterIngestion,
      filterScope,
      filterSourceType,
      filterVerification,
      isOwner,
      skip,
    ]
  );

  useEffect(() => {
    void loadDocuments(skip);
  }, [loadDocuments, skip]);

  const handleSelectDocument = (doc: DocumentRecord) => {
    setSelectedDocId(doc.id);
    setSelectedDoc(doc);
    setChunksSkip(0);
    setErrorMessage(null);
    void loadDocumentDetail(doc.id);
    void loadChunks(doc.id, 0);
  };

  const applyMutationResult = async (
    expectedUserId: string | null,
    doc: DocumentRecord,
    message: string,
    reloadChunksToo = true
  ) => {
    if (activeUserIdRef.current !== expectedUserId) return;
    setSelectedDocId(doc.id);
    setSelectedDoc(doc);
    setDocuments((prev) => {
      const exists = prev.some((item) => item.id === doc.id);
      return exists ? prev.map((item) => (item.id === doc.id ? doc : item)) : prev;
    });
    setSuccessMessage(message);
    await loadDocuments(0);
    if (activeUserIdRef.current !== expectedUserId) return;
    if (reloadChunksToo) {
      await loadChunks(doc.id, 0);
    }
  };

  const handleUploadFile = async (
    payload: UploadDocumentPayload
  ): Promise<boolean> => {
    const expectedUserId = activeUserIdRef.current;
    setIsMutating(true);
    setErrorMessage(null);
    setSuccessMessage(null);
    try {
      const token = await acquireToken(false);
      if (!token || activeUserIdRef.current !== expectedUserId) return false;
      const res = await apiClient.uploadDocument(token, payload);
      if (activeUserIdRef.current !== expectedUserId) return false;
      if (res.correlationId) setLastCorrelationId(res.correlationId);
      if (!res.ok || !res.data) {
        setErrorMessage(formatApiError(res, "Document upload failed."));
        return false;
      }
      await applyMutationResult(
        expectedUserId,
        res.data,
        `Uploaded "${res.data.title}" (${res.data.ingestion_status}, ${res.data.chunk_count} chunks).`
      );
      return true;
    } finally {
      if (activeUserIdRef.current === expectedUserId) {
        setIsMutating(false);
      }
    }
  };

  const handleCreateNote = async (
    payload: CreateManualNotePayload
  ): Promise<boolean> => {
    const expectedUserId = activeUserIdRef.current;
    setIsMutating(true);
    setErrorMessage(null);
    setSuccessMessage(null);
    try {
      const token = await acquireToken(false);
      if (!token || activeUserIdRef.current !== expectedUserId) return false;
      const res = await apiClient.createManualNote(token, payload);
      if (activeUserIdRef.current !== expectedUserId) return false;
      if (res.correlationId) setLastCorrelationId(res.correlationId);
      if (!res.ok || !res.data) {
        setErrorMessage(formatApiError(res, "Failed to create manual note."));
        return false;
      }
      await applyMutationResult(
        expectedUserId,
        res.data,
        `Created manual note "${res.data.title}" (${res.data.chunk_count} chunks).`
      );
      return true;
    } finally {
      if (activeUserIdRef.current === expectedUserId) {
        setIsMutating(false);
      }
    }
  };

  const handleUpdateMetadata = async (
    documentId: string,
    payload: UpdateDocumentPayload
  ) => {
    const expectedUserId = activeUserIdRef.current;
    setIsMutating(true);
    setErrorMessage(null);
    setSuccessMessage(null);
    try {
      const token = await acquireToken(false);
      if (!token || activeUserIdRef.current !== expectedUserId) return;
      const res = await apiClient.updateDocument(token, documentId, payload);
      if (activeUserIdRef.current !== expectedUserId) return;
      if (res.correlationId) setLastCorrelationId(res.correlationId);
      if (!res.ok || !res.data) {
        setErrorMessage(formatApiError(res, "Failed to update metadata."));
        return;
      }
      await applyMutationResult(
        expectedUserId,
        res.data,
        `Updated metadata for "${res.data.title}".`
      );
    } finally {
      if (activeUserIdRef.current === expectedUserId) {
        setIsMutating(false);
      }
    }
  };

  const handleConfirmVerification = async (
    documentId: string,
    payload: ConfirmDocumentPayload
  ) => {
    const expectedUserId = activeUserIdRef.current;
    setIsMutating(true);
    setErrorMessage(null);
    setSuccessMessage(null);
    try {
      const token = await acquireToken(false);
      if (!token || activeUserIdRef.current !== expectedUserId) return;
      const res = await apiClient.confirmDocument(token, documentId, payload);
      if (activeUserIdRef.current !== expectedUserId) return;
      if (res.correlationId) setLastCorrelationId(res.correlationId);
      if (!res.ok || !res.data) {
        setErrorMessage(
          formatApiError(res, "Failed to update verification status.")
        );
        return;
      }
      await applyMutationResult(
        expectedUserId,
        res.data,
        `Verification set to ${VERIFICATION_META[res.data.verification_status].label} (${EPISTEMIC_META[res.data.epistemic_tier].label}).`
      );
    } finally {
      if (activeUserIdRef.current === expectedUserId) {
        setIsMutating(false);
      }
    }
  };

  const handleReindex = async (documentId: string) => {
    const expectedUserId = activeUserIdRef.current;
    setIsMutating(true);
    setErrorMessage(null);
    setSuccessMessage(null);
    try {
      const token = await acquireToken(false);
      if (!token || activeUserIdRef.current !== expectedUserId) return;
      const res = await apiClient.reindexDocument(token, documentId);
      if (activeUserIdRef.current !== expectedUserId) return;
      if (res.correlationId) setLastCorrelationId(res.correlationId);
      if (!res.ok || !res.data) {
        setErrorMessage(formatApiError(res, "Reindex failed."));
        return;
      }
      await applyMutationResult(
        expectedUserId,
        res.data,
        `Reindexed "${res.data.title}" (${res.data.chunk_count} chunks).`
      );
    } finally {
      if (activeUserIdRef.current === expectedUserId) {
        setIsMutating(false);
      }
    }
  };

  const handleDelete = async (documentId: string) => {
    const expectedUserId = activeUserIdRef.current;
    setIsMutating(true);
    setErrorMessage(null);
    setSuccessMessage(null);
    try {
      const token = await acquireToken(false);
      if (!token || activeUserIdRef.current !== expectedUserId) return;
      const res = await apiClient.deleteDocument(token, documentId);
      if (activeUserIdRef.current !== expectedUserId) return;
      if (res.correlationId) setLastCorrelationId(res.correlationId);
      if (!res.ok || !res.data) {
        setErrorMessage(formatApiError(res, "Failed to delete document."));
        return;
      }
      const deletedTitle = selectedDoc?.title ?? documentId;
      setSelectedDocId(null);
      setSelectedDoc(null);
      setChunks([]);
      setChunksTotal(0);
      setChunksSkip(0);
      setSuccessMessage(
        `Deleted "${deletedTitle}" (${res.data.deleted_chunks} chunks removed).`
      );
      await loadDocuments(0);
    } finally {
      if (activeUserIdRef.current === expectedUserId) {
        setIsMutating(false);
      }
    }
  };

  if (!isOwner) {
    return (
      <Card className="p-6 text-sm text-rose-700">
        Owner role is required to manage Knowledge Base documents.
      </Card>
    );
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <h1 className="text-2xl font-semibold tracking-tight text-slate-900">
              Knowledge Base
            </h1>
            <Badge variant="cyan">OWNER Only</Badge>
          </div>
          <p className="mt-1 text-sm text-slate-600">
            Ingest files and notes, verify facts explicitly, inspect indexed
            chunks, and control visibility scopes.
          </p>
        </div>
        <Button
          type="button"
          variant="secondary"
          disabled={isLoadingList || isMutating}
          onClick={() => void loadDocuments(skip)}
        >
          <RefreshCw
            className={`h-4 w-4 ${isLoadingList ? "animate-spin" : ""}`}
            aria-hidden="true"
          />
          <span>Refresh</span>
        </Button>
      </div>

      {errorMessage && (
        <div
          role="alert"
          className="flex items-start justify-between gap-2 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700"
        >
          <div className="flex items-start gap-2">
            <AlertCircle
              className="mt-0.5 h-4 w-4 shrink-0"
              aria-hidden="true"
            />
            <span>{errorMessage}</span>
          </div>
          {lastCorrelationId && (
            <span className="shrink-0 font-mono text-xs text-rose-500">
              cid: {lastCorrelationId}
            </span>
          )}
        </div>
      )}

      {successMessage && (
        <div
          role="status"
          className="flex items-center gap-2 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-800"
        >
          <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{successMessage}</span>
        </div>
      )}

      <DocumentIngestionPanel
        isSubmitting={isMutating}
        onUploadFile={handleUploadFile}
        onCreateNote={handleCreateNote}
      />

      {/* Filter Bar */}
      <Card className="p-4">
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
          <label className="block text-xs font-medium text-slate-700">
            Filter Scope
            <select
              value={filterScope}
              onChange={(e) => {
                setFilterScope(e.target.value as VisibilityScope | "");
                setSkip(0);
              }}
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900 focus:border-cyan-600 focus:outline-none"
            >
              <option value="">All Scopes</option>
              <option value="PUBLIC">PUBLIC</option>
              <option value="TRUSTED">TRUSTED</option>
              <option value="PRIVATE">PRIVATE</option>
              <option value="CONFIDENTIAL">CONFIDENTIAL</option>
            </select>
          </label>

          <label className="block text-xs font-medium text-slate-700">
            Filter Ingestion Status
            <select
              value={filterIngestion}
              onChange={(e) => {
                setFilterIngestion(e.target.value as IngestionStatus | "");
                setSkip(0);
              }}
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900 focus:border-cyan-600 focus:outline-none"
            >
              <option value="">All Statuses</option>
              <option value="INDEXED">INDEXED</option>
              <option value="PENDING">PENDING</option>
              <option value="FAILED">FAILED</option>
            </select>
          </label>

          <label className="block text-xs font-medium text-slate-700">
            Filter Verification
            <select
              value={filterVerification}
              onChange={(e) => {
                setFilterVerification(
                  e.target.value as VerificationStatus | ""
                );
                setSkip(0);
              }}
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900 focus:border-cyan-600 focus:outline-none"
            >
              <option value="">All Verification States</option>
              <option value="UNVERIFIED">UNVERIFIED</option>
              <option value="OWNER_CONFIRMED">OWNER_CONFIRMED</option>
              <option value="INDEPENDENTLY_VERIFIED">
                INDEPENDENTLY_VERIFIED
              </option>
            </select>
          </label>

          <label className="block text-xs font-medium text-slate-700">
            Filter Source Type
            <select
              value={filterSourceType}
              onChange={(e) => {
                setFilterSourceType(e.target.value as DocumentSourceType | "");
                setSkip(0);
              }}
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900 focus:border-cyan-600 focus:outline-none"
            >
              <option value="">All Formats</option>
              <option value="pdf">PDF</option>
              <option value="text">Text</option>
              <option value="markdown">Markdown</option>
              <option value="json">JSON</option>
              <option value="manual_note">Manual Note</option>
            </select>
          </label>

          <div className="flex items-end">
            <Button
              type="button"
              variant="secondary"
              className="w-full"
              onClick={() => {
                setFilterScope("");
                setFilterIngestion("");
                setFilterVerification("");
                setFilterSourceType("");
                setSkip(0);
              }}
            >
              Reset Filters
            </Button>
          </div>
        </div>
      </Card>

      {/* Master-Detail Documents Layout */}
      <div className="grid gap-5 lg:grid-cols-[360px_minmax(0,1fr)]">
        <Card className="flex flex-col overflow-hidden">
          <div className="flex items-center justify-between border-b border-slate-200 px-4 py-3">
            <h2 className="text-sm font-semibold text-slate-900">Documents</h2>
            <span className="text-xs text-slate-500">{totalDocuments}</span>
          </div>

          <div className="divide-y divide-slate-200">
            {isLoadingList ? (
              <p className="p-6 text-center text-sm text-slate-500">
                Loading documents...
              </p>
            ) : documents.length === 0 ? (
              <div className="p-6 text-center">
                <BookOpen
                  className="mx-auto h-7 w-7 text-slate-400"
                  aria-hidden="true"
                />
                <p className="mt-2 text-sm font-medium text-slate-700">
                  No documents found
                </p>
                <p className="mt-1 text-xs text-slate-500">
                  Upload a file or create a manual note above to begin building
                  your Knowledge Base.
                </p>
              </div>
            ) : (
              documents.map((doc) => {
                const isSelected = doc.id === selectedDocId;
                const ingestionMeta = INGESTION_STATUS_META[doc.ingestion_status];
                const verifyMeta = VERIFICATION_META[doc.verification_status];
                const scopeMeta = SCOPE_META[doc.visibility_scope];
                return (
                  <button
                    key={doc.id}
                    type="button"
                    onClick={() => handleSelectDocument(doc)}
                    className={`w-full px-4 py-3.5 text-left transition-colors ${
                      isSelected
                        ? "bg-cyan-50/80"
                        : "bg-white hover:bg-slate-50"
                    }`}
                  >
                    <p className="truncate text-sm font-semibold text-slate-900">
                      {doc.title}
                    </p>
                    <p className="mt-0.5 text-xs text-slate-500">
                      {SOURCE_TYPE_LABELS[doc.source_type]} ·{" "}
                      {formatBytes(doc.file_size_bytes)} · {doc.chunk_count}{" "}
                      chunks
                    </p>
                    <div className="mt-2 flex flex-wrap items-center gap-1">
                      <Badge variant={ingestionMeta.variant}>
                        {ingestionMeta.label}
                      </Badge>
                      <Badge variant={scopeMeta.variant}>
                        {scopeMeta.label}
                      </Badge>
                      <Badge variant={verifyMeta.variant}>
                        {verifyMeta.label}
                      </Badge>
                      {doc.requires_reindex && (
                        <Badge variant="warning">Reindex Required</Badge>
                      )}
                    </div>
                  </button>
                );
              })
            )}
          </div>

          {totalDocuments > DOCS_PAGE_SIZE && (
            <div className="flex items-center justify-between border-t border-slate-200 px-4 py-3 text-xs text-slate-600">
              <span>
                {skip + 1}–{Math.min(skip + DOCS_PAGE_SIZE, totalDocuments)} of{" "}
                {totalDocuments}
              </span>
              <div className="flex items-center gap-2">
                <Button
                  type="button"
                  variant="secondary"
                  disabled={skip === 0 || isLoadingList}
                  onClick={() =>
                    setSkip((prev) => Math.max(0, prev - DOCS_PAGE_SIZE))
                  }
                >
                  Previous
                </Button>
                <Button
                  type="button"
                  variant="secondary"
                  disabled={
                    skip + DOCS_PAGE_SIZE >= totalDocuments || isLoadingList
                  }
                  onClick={() => setSkip((prev) => prev + DOCS_PAGE_SIZE)}
                >
                  Next
                </Button>
              </div>
            </div>
          )}
        </Card>

        <DocumentDetailPanel
          document={selectedDoc}
          isLoadingDetail={isLoadingDetail}
          isMutating={isMutating}
          chunks={chunks}
          chunksTotal={chunksTotal}
          chunksSkip={chunksSkip}
          chunksLimit={CHUNKS_PAGE_SIZE}
          isLoadingChunks={isLoadingChunks}
          chunksError={chunksError}
          onUpdateMetadata={handleUpdateMetadata}
          onConfirmVerification={handleConfirmVerification}
          onReindex={handleReindex}
          onDelete={handleDelete}
          onChangeChunksPage={(nextSkip) => {
            if (selectedDoc) {
              void loadChunks(selectedDoc.id, nextSkip);
            }
          }}
        />
      </div>
    </div>
  );
}
