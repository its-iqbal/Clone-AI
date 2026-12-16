import { FileText } from "lucide-react";
import type { CitationRecord } from "../../types/api";
import {
  EPISTEMIC_META,
  SCOPE_META,
  VERIFICATION_META,
} from "../../utils/epistemic";
import { Badge } from "../ui/Badge";

interface CitationListProps {
  citations: CitationRecord[];
}

export function CitationList({ citations }: CitationListProps) {
  if (!citations || citations.length === 0) {
    return null;
  }

  return (
    <div
      aria-label="Message sources"
      className="mt-3 space-y-2 border-t border-slate-200 pt-2.5"
    >
      <p className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wide text-slate-500">
        <FileText className="h-3 w-3" aria-hidden="true" />
        <span>Sources ({citations.length})</span>
      </p>
      <ul className="space-y-1.5">
        {citations.map((citation, index) => {
          const verification = citation.verification_status
            ? VERIFICATION_META[citation.verification_status]
            : null;
          const epistemic = citation.epistemic_tier
            ? EPISTEMIC_META[citation.epistemic_tier]
            : null;
          const scope = citation.visibility_scope
            ? SCOPE_META[citation.visibility_scope]
            : null;
          const hasChunkIndex =
            typeof citation.chunk_index === "number" &&
            Number.isFinite(citation.chunk_index);
          const hasScore =
            typeof citation.score === "number" &&
            Number.isFinite(citation.score);

          return (
            <li
              key={`${citation.document_id}-${citation.chunk_id}-${index}`}
              className="rounded-lg border border-slate-200 bg-white px-2.5 py-2 text-xs text-slate-700"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-medium text-slate-900">
                  {citation.title}
                </span>
                <div className="flex flex-wrap items-center gap-1 text-[11px] text-slate-500">
                  {hasChunkIndex && (
                    <span className="font-mono">
                      Chunk #{citation.chunk_index}
                    </span>
                  )}
                  {hasScore && (
                    <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[10px] text-slate-600">
                      {Math.round(citation.score! * 100)}% match
                    </span>
                  )}
                </div>
              </div>
              <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                {verification && (
                  <Badge variant={verification.variant}>
                    {verification.label}
                  </Badge>
                )}
                {epistemic && (
                  <Badge variant={epistemic.variant}>{epistemic.label}</Badge>
                )}
                {scope && <Badge variant={scope.variant}>{scope.label}</Badge>}
                {citation.source_origin && (
                  <span className="text-[11px] text-slate-500">
                    Origin: {citation.source_origin}
                  </span>
                )}
              </div>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
