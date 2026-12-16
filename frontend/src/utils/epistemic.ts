import type { BadgeVariant } from "../components/ui/Badge";
import type {
  DocumentSourceType,
  EpistemicTier,
  IngestionStatus,
  VerificationStatus,
  VisibilityScope,
} from "../types/api";

export const EPISTEMIC_META: Record<
  EpistemicTier,
  { label: string; variant: BadgeVariant }
> = {
  VERIFIED_FACT: { label: "Verified Fact", variant: "success" },
  EXPLICIT_OPINION: { label: "Explicit Opinion", variant: "cyan" },
  AI_INFERENCE: { label: "AI Inference", variant: "warning" },
  MIXED: { label: "Mixed", variant: "neutral" },
};

export const VERIFICATION_META: Record<
  VerificationStatus,
  { label: string; variant: BadgeVariant }
> = {
  OWNER_CONFIRMED: { label: "Owner Confirmed", variant: "success" },
  INDEPENDENTLY_VERIFIED: { label: "Independently Verified", variant: "cyan" },
  UNVERIFIED: { label: "Unverified", variant: "warning" },
};

export const SCOPE_META: Record<
  VisibilityScope,
  { label: string; variant: BadgeVariant }
> = {
  PUBLIC: { label: "Public", variant: "neutral" },
  TRUSTED: { label: "Trusted", variant: "cyan" },
  PRIVATE: { label: "Private", variant: "warning" },
  CONFIDENTIAL: { label: "Confidential", variant: "error" },
};

export const INGESTION_STATUS_META: Record<
  IngestionStatus,
  { label: string; variant: BadgeVariant }
> = {
  INDEXED: { label: "Indexed", variant: "success" },
  PENDING: { label: "Pending", variant: "cyan" },
  FAILED: { label: "Failed", variant: "error" },
};

export const SOURCE_TYPE_LABELS: Record<DocumentSourceType, string> = {
  pdf: "PDF",
  text: "Text",
  markdown: "Markdown",
  json: "JSON",
  manual_note: "Manual Note",
};

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) {
    return "0 B";
  }
  if (bytes < 1024) {
    return `${bytes} B`;
  }
  if (bytes < 1024 * 1024) {
    return `${(bytes / 1024).toFixed(1)} KB`;
  }
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function formatDateTime(isoTimestamp: string | null | undefined): string {
  if (!isoTimestamp) {
    return "—";
  }
  const parsed = new Date(isoTimestamp);
  if (Number.isNaN(parsed.getTime())) {
    return "—";
  }
  return parsed.toLocaleString([], {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function isValidVerificationPair(
  verificationStatus: VerificationStatus,
  epistemicTier: EpistemicTier
): boolean {
  if (verificationStatus === "UNVERIFIED") {
    return epistemicTier === "AI_INFERENCE";
  }
  return (
    epistemicTier === "VERIFIED_FACT" || epistemicTier === "EXPLICIT_OPINION"
  );
}
