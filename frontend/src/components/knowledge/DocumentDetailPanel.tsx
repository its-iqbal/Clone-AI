import {
  AlertTriangle,
  CheckCircle2,
  RefreshCw,
  ShieldCheck,
  Trash2,
} from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import type {
  ConfirmDocumentPayload,
  DocumentChunkRecord,
  DocumentRecord,
  EpistemicTier,
  UpdateDocumentPayload,
  VerificationStatus,
  VisibilityScope,
} from "../../types/api";
import {
  EPISTEMIC_META,
  INGESTION_STATUS_META,
  SCOPE_META,
  SOURCE_TYPE_LABELS,
  VERIFICATION_META,
  formatBytes,
  formatDateTime,
  isValidVerificationPair,
} from "../../utils/epistemic";
import { Badge } from "../ui/Badge";
import { Button } from "../ui/Button";
import { Card } from "../ui/Card";

const SCOPES: VisibilityScope[] = [
  "PUBLIC",
  "TRUSTED",
  "PRIVATE",
  "CONFIDENTIAL",
];

const VERIFICATION_OPTIONS: VerificationStatus[] = [
  "UNVERIFIED",
  "OWNER_CONFIRMED",
  "INDEPENDENTLY_VERIFIED",
];

const EPISTEMIC_OPTIONS: EpistemicTier[] = [
  "AI_INFERENCE",
  "VERIFIED_FACT",
  "EXPLICIT_OPINION",
];

interface DocumentDetailPanelProps {
  document: DocumentRecord | null;
  isLoadingDetail: boolean;
  isMutating: boolean;
  chunks: DocumentChunkRecord[];
  chunksTotal: number;
  chunksSkip: number;
  chunksLimit: number;
  isLoadingChunks: boolean;
  chunksError: string | null;
  onUpdateMetadata: (
    documentId: string,
    payload: UpdateDocumentPayload
  ) => Promise<void>;
  onConfirmVerification: (
    documentId: string,
    payload: ConfirmDocumentPayload
  ) => Promise<void>;
  onReindex: (documentId: string) => Promise<void>;
  onDelete: (documentId: string) => Promise<void>;
  onChangeChunksPage: (nextSkip: number) => void;
}

export function DocumentDetailPanel({
  document,
  isLoadingDetail,
  isMutating,
  chunks,
  chunksTotal,
  chunksSkip,
  chunksLimit,
  isLoadingChunks,
  chunksError,
  onUpdateMetadata,
  onConfirmVerification,
  onReindex,
  onDelete,
  onChangeChunksPage,
}: DocumentDetailPanelProps) {
  const [editTitle, setEditTitle] = useState("");
  const [editOrigin, setEditOrigin] = useState("");
  const [editScope, setEditScope] = useState<VisibilityScope>("PRIVATE");
  const [editTags, setEditTags] = useState("");

  const [verifyStatus, setVerifyStatus] =
    useState<VerificationStatus>("UNVERIFIED");
  const [verifyTier, setVerifyTier] = useState<EpistemicTier>("AI_INFERENCE");
  const [confirmingDelete, setConfirmingDelete] = useState(false);

  useEffect(() => {
    if (!document) {
      setConfirmingDelete(false);
      return;
    }
    setEditTitle(document.title);
    setEditOrigin(document.source_origin);
    setEditScope(document.visibility_scope);
    setEditTags(document.tags.join(", "));

    const initialVerification = document.verification_status;
    const initialTier = isValidVerificationPair(
      initialVerification,
      document.epistemic_tier
    )
      ? document.epistemic_tier
      : initialVerification === "UNVERIFIED"
        ? "AI_INFERENCE"
        : "VERIFIED_FACT";
    setVerifyStatus(initialVerification);
    setVerifyTier(initialTier);
    setConfirmingDelete(false);
  }, [document]);

  if (isLoadingDetail) {
    return (
      <Card className="p-6 text-sm text-slate-500">
        Loading document details...
      </Card>
    );
  }

  if (!document) {
    return (
      <Card className="p-6 text-center text-sm text-slate-500">
        Select a document from the list to inspect metadata, manage verification
        status, view indexed chunks, reindex, or delete.
      </Card>
    );
  }

  const ingestionMeta = INGESTION_STATUS_META[document.ingestion_status];
  const verificationMeta = VERIFICATION_META[document.verification_status];
  const epistemicMeta = EPISTEMIC_META[document.epistemic_tier];
  const scopeMeta = SCOPE_META[document.visibility_scope];

  const handleVerificationChange = (nextStatus: VerificationStatus) => {
    setVerifyStatus(nextStatus);
    if (nextStatus === "UNVERIFIED") {
      setVerifyTier("AI_INFERENCE");
    } else if (
      verifyTier !== "VERIFIED_FACT" &&
      verifyTier !== "EXPLICIT_OPINION"
    ) {
      setVerifyTier("VERIFIED_FACT");
    }
  };

  const handleMetadataSubmit = async (event: FormEvent) => {
    event.preventDefault();
    const parsedTags = editTags
      .split(",")
      .map((tag) => tag.trim())
      .filter((tag) => tag.length > 0);
    await onUpdateMetadata(document.id, {
      title: editTitle.trim(),
      source_origin: editOrigin.trim(),
      visibility_scope: editScope,
      tags: parsedTags,
    });
  };

  const handleConfirmSubmit = async (event: FormEvent) => {
    event.preventDefault();
    if (!isValidVerificationPair(verifyStatus, verifyTier)) {
      return;
    }
    await onConfirmVerification(document.id, {
      verification_status: verifyStatus,
      epistemic_tier: verifyTier,
    });
  };

  const pairIsValid = isValidVerificationPair(verifyStatus, verifyTier);

  return (
    <div className="space-y-4">
      <Card className="p-5">
        <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-200 pb-4">
          <div className="min-w-0">
            <h2 className="break-words text-lg font-semibold text-slate-900">
              {document.title}
            </h2>
            <p className="mt-1 text-xs text-slate-500">
              {SOURCE_TYPE_LABELS[document.source_type]} ·{" "}
              {formatBytes(document.file_size_bytes)} · Version v
              {document.version}
              {document.original_filename
                ? ` · File: ${document.original_filename}`
                : ""}
            </p>
            <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
              <Badge variant={ingestionMeta.variant}>
                {ingestionMeta.label}
              </Badge>
              <Badge variant={scopeMeta.variant}>{scopeMeta.label}</Badge>
              <Badge variant={verificationMeta.variant}>
                {verificationMeta.label}
              </Badge>
              <Badge variant={epistemicMeta.variant}>
                {epistemicMeta.label}
              </Badge>
              {document.requires_reindex && (
                <Badge variant="warning">Reindex Required</Badge>
              )}
              {!document.metadata_sync_verified && (
                <Badge variant="error">Metadata Sync Unverified</Badge>
              )}
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <Button
              type="button"
              variant="secondary"
              disabled={isMutating}
              onClick={() => void onReindex(document.id)}
            >
              <RefreshCw
                className={`h-4 w-4 ${isMutating ? "animate-spin" : ""}`}
                aria-hidden="true"
              />
              <span>{isMutating ? "Working..." : "Reindex"}</span>
            </Button>
            {!confirmingDelete && (
              <Button
                type="button"
                variant="secondary"
                disabled={isMutating}
                onClick={() => setConfirmingDelete(true)}
                className="border-rose-200 text-rose-700 hover:bg-rose-50"
              >
                <Trash2 className="h-4 w-4" aria-hidden="true" />
                <span>Delete</span>
              </Button>
            )}
          </div>
        </div>

        {confirmingDelete && (
          <div
            role="alertdialog"
            aria-label="Confirm document deletion"
            className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-xs text-rose-800"
          >
            <span>
              Delete <strong>{document.title}</strong> and all indexed chunks?
              This cannot be undone.
            </span>
            <div className="flex items-center gap-2">
              <Button
                type="button"
                variant="secondary"
                disabled={isMutating}
                onClick={() => setConfirmingDelete(false)}
              >
                Cancel
              </Button>
              <Button
                type="button"
                disabled={isMutating}
                onClick={() => void onDelete(document.id)}
                className="bg-rose-600 text-white hover:bg-rose-700"
              >
                Confirm Delete
              </Button>
            </div>
          </div>
        )}

        {document.last_error && (
          <div
            role="alert"
            className="mt-4 flex items-start gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2.5 text-xs text-rose-700"
          >
            <AlertTriangle
              className="mt-0.5 h-4 w-4 shrink-0"
              aria-hidden="true"
            />
            <div>
              <span className="font-semibold">Last ingestion error: </span>
              <span>{document.last_error}</span>
            </div>
          </div>
        )}

        {/* Provenance & Embedding Metadata */}
        <dl className="mt-4 grid gap-3 rounded-lg border border-slate-200 bg-slate-50/70 p-3.5 text-xs sm:grid-cols-2">
          <div>
            <dt className="text-slate-500">Document ID</dt>
            <dd className="mt-0.5 break-all font-mono text-slate-800">
              {document.id}
            </dd>
          </div>
          <div>
            <dt className="text-slate-500">Source Origin</dt>
            <dd className="mt-0.5 font-medium text-slate-800">
              {document.source_origin}
            </dd>
          </div>
          <div>
            <dt className="text-slate-500">Chunks Indexed</dt>
            <dd className="mt-0.5 font-medium text-slate-800">
              {document.chunk_count}
              {document.expected_chunk_count !== null
                ? ` / ${document.expected_chunk_count} expected`
                : ""}
            </dd>
          </div>
          <div>
            <dt className="text-slate-500">Embedding Model</dt>
            <dd className="mt-0.5 font-medium text-slate-800">
              {document.embedding_model
                ? `${document.embedding_model}${
                    document.embedding_model_version
                      ? ` (${document.embedding_model_version})`
                      : ""
                  }${
                    document.embedding_dimensions
                      ? ` · ${document.embedding_dimensions}d`
                      : ""
                  }`
                : "Not indexed"}
            </dd>
          </div>
          <div>
            <dt className="text-slate-500">Confirmed By / At</dt>
            <dd className="mt-0.5 text-slate-800">
              {document.confirmed_by
                ? `${document.confirmed_by} (${formatDateTime(document.confirmed_at)})`
                : "Not explicitly confirmed"}
            </dd>
          </div>
          <div>
            <dt className="text-slate-500">Updated / Created</dt>
            <dd className="mt-0.5 text-slate-800">
              {formatDateTime(document.updated_at)} (created{" "}
              {formatDateTime(document.created_at)})
            </dd>
          </div>
        </dl>

        {/* Edit Metadata & Explicit Verification Forms */}
        <div className="mt-5 grid gap-5 lg:grid-cols-2">
          <form
            onSubmit={(e) => void handleMetadataSubmit(e)}
            className="space-y-3 rounded-lg border border-slate-200 p-4"
          >
            <h3 className="text-sm font-semibold text-slate-900">
              Metadata & Visibility Scope
            </h3>
            <label className="block text-xs font-medium text-slate-700">
              Edit Title
              <input
                type="text"
                required
                value={editTitle}
                onChange={(e) => setEditTitle(e.target.value)}
                disabled={isMutating}
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-900 focus:border-cyan-600 focus:outline-none"
              />
            </label>
            <label className="block text-xs font-medium text-slate-700">
              Edit Visibility Scope
              <select
                value={editScope}
                onChange={(e) =>
                  setEditScope(e.target.value as VisibilityScope)
                }
                disabled={isMutating}
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900 focus:border-cyan-600 focus:outline-none"
              >
                {SCOPES.map((scope) => (
                  <option key={scope} value={scope}>
                    {scope}
                  </option>
                ))}
              </select>
            </label>
            <label className="block text-xs font-medium text-slate-700">
              Edit Source Origin
              <input
                type="text"
                required
                value={editOrigin}
                onChange={(e) => setEditOrigin(e.target.value)}
                disabled={isMutating}
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-900 focus:border-cyan-600 focus:outline-none"
              />
            </label>
            <label className="block text-xs font-medium text-slate-700">
              Edit Tags (comma-separated)
              <input
                type="text"
                value={editTags}
                onChange={(e) => setEditTags(e.target.value)}
                disabled={isMutating}
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-900 focus:border-cyan-600 focus:outline-none"
              />
            </label>
            <Button
              type="submit"
              variant="secondary"
              disabled={isMutating || !editTitle.trim()}
            >
              Save Metadata
            </Button>
          </form>

          <form
            onSubmit={(e) => void handleConfirmSubmit(e)}
            className="space-y-3 rounded-lg border border-slate-200 p-4"
          >
            <div className="flex items-center gap-2">
              <ShieldCheck
                className="h-4 w-4 text-cyan-700"
                aria-hidden="true"
              />
              <h3 className="text-sm font-semibold text-slate-900">
                Explicit Verification & Epistemic Tier
              </h3>
            </div>
            <p className="text-xs text-slate-500">
              Confirmation is an audited Owner action. Confirmed sources must be
              classified as Verified Fact or Explicit Opinion; Unverified
              sources remain AI Inference.
            </p>
            <label className="block text-xs font-medium text-slate-700">
              Verification Status
              <select
                value={verifyStatus}
                onChange={(e) =>
                  handleVerificationChange(e.target.value as VerificationStatus)
                }
                disabled={isMutating}
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900 focus:border-cyan-600 focus:outline-none"
              >
                {VERIFICATION_OPTIONS.map((statusOption) => (
                  <option key={statusOption} value={statusOption}>
                    {VERIFICATION_META[statusOption].label} ({statusOption})
                  </option>
                ))}
              </select>
            </label>

            <label className="block text-xs font-medium text-slate-700">
              Epistemic Tier
              <select
                value={verifyTier}
                onChange={(e) =>
                  setVerifyTier(e.target.value as EpistemicTier)
                }
                disabled={isMutating}
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900 focus:border-cyan-600 focus:outline-none"
              >
                {EPISTEMIC_OPTIONS.map((tierOption) => {
                  const allowed = isValidVerificationPair(
                    verifyStatus,
                    tierOption
                  );
                  return (
                    <option
                      key={tierOption}
                      value={tierOption}
                      disabled={!allowed}
                    >
                      {EPISTEMIC_META[tierOption].label} ({tierOption})
                    </option>
                  );
                })}
              </select>
            </label>

            <Button type="submit" disabled={isMutating || !pairIsValid}>
              <CheckCircle2 className="h-4 w-4" aria-hidden="true" />
              <span>Apply Verification Status</span>
            </Button>
          </form>
        </div>
      </Card>

      {/* Chunk Inspector */}
      <Card className="p-5">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 pb-3">
          <div>
            <h3 className="text-base font-semibold text-slate-900">
              Indexed Chunks
            </h3>
            <p className="text-xs text-slate-500">
              Inspect deterministic text chunks and synced chunk metadata. Raw
              embedding vectors are never exposed.
            </p>
          </div>
          <span className="text-xs text-slate-500">{chunksTotal} total</span>
        </div>

        {chunksError && (
          <p
            role="alert"
            className="mt-3 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700"
          >
            {chunksError}
          </p>
        )}

        {isLoadingChunks ? (
          <p className="py-6 text-center text-sm text-slate-500">
            Loading chunks...
          </p>
        ) : chunks.length === 0 ? (
          <p className="py-6 text-center text-sm text-slate-500">
            No indexed chunks are currently stored for this document.
          </p>
        ) : (
          <div className="mt-4 space-y-3">
            {chunks.map((chunk) => {
              const chunkScope = SCOPE_META[chunk.visibility_scope];
              const chunkVerify = VERIFICATION_META[chunk.verification_status];
              const chunkEpistemic = EPISTEMIC_META[chunk.epistemic_tier];
              return (
                <div
                  key={chunk.id}
                  className="rounded-lg border border-slate-200 bg-slate-50/70 p-3.5"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-mono text-xs font-semibold text-slate-800">
                      Chunk #{chunk.chunk_index} · {chunk.token_count} tokens
                    </span>
                    <div className="flex flex-wrap items-center gap-1.5">
                      <Badge variant={chunkScope.variant}>
                        {chunkScope.label}
                      </Badge>
                      <Badge variant={chunkVerify.variant}>
                        {chunkVerify.label}
                      </Badge>
                      <Badge variant={chunkEpistemic.variant}>
                        {chunkEpistemic.label}
                      </Badge>
                    </div>
                  </div>
                  <p className="mt-2 whitespace-pre-wrap break-words text-xs leading-relaxed text-slate-700">
                    {chunk.content}
                  </p>
                  <p className="mt-2 font-mono text-[11px] text-slate-400">
                    {chunk.embedding_model} ({chunk.embedding_model_version}) ·{" "}
                    {chunk.embedding_dimensions}d
                  </p>
                </div>
              );
            })}

            {chunksTotal > chunksLimit && (
              <div className="flex items-center justify-between border-t border-slate-200 pt-3 text-xs text-slate-600">
                <span>
                  Showing {chunksSkip + 1}–
                  {Math.min(chunksSkip + chunksLimit, chunksTotal)} of{" "}
                  {chunksTotal}
                </span>
                <div className="flex items-center gap-2">
                  <Button
                    type="button"
                    variant="secondary"
                    disabled={chunksSkip === 0 || isLoadingChunks}
                    onClick={() =>
                      onChangeChunksPage(Math.max(0, chunksSkip - chunksLimit))
                    }
                  >
                    Previous Chunks
                  </Button>
                  <Button
                    type="button"
                    variant="secondary"
                    disabled={
                      chunksSkip + chunksLimit >= chunksTotal || isLoadingChunks
                    }
                    onClick={() => onChangeChunksPage(chunksSkip + chunksLimit)}
                  >
                    Next Chunks
                  </Button>
                </div>
              </div>
            )}
          </div>
        )}
      </Card>
    </div>
  );
}
