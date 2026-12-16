import { FileUp, StickyNote } from "lucide-react";
import { useRef, useState, type ChangeEvent, type FormEvent } from "react";
import type {
  CreateManualNotePayload,
  UploadDocumentPayload,
  VisibilityScope,
} from "../../types/api";
import { formatBytes } from "../../utils/epistemic";
import { Button } from "../ui/Button";
import { Card } from "../ui/Card";

export const MAX_UPLOAD_BYTES = 5 * 1024 * 1024;
const ALLOWED_EXTENSIONS = [".pdf", ".txt", ".md", ".markdown", ".json"];
const SCOPES: VisibilityScope[] = [
  "PUBLIC",
  "TRUSTED",
  "PRIVATE",
  "CONFIDENTIAL",
];

interface DocumentIngestionPanelProps {
  isSubmitting: boolean;
  onUploadFile: (payload: UploadDocumentPayload) => Promise<boolean>;
  onCreateNote: (payload: CreateManualNotePayload) => Promise<boolean>;
}

function parseTagInput(raw: string): string[] {
  return raw
    .split(",")
    .map((part) => part.trim())
    .filter((part) => part.length > 0);
}

function hasAllowedExtension(filename: string): boolean {
  const lower = filename.toLowerCase();
  return ALLOWED_EXTENSIONS.some((ext) => lower.endsWith(ext));
}

export function DocumentIngestionPanel({
  isSubmitting,
  onUploadFile,
  onCreateNote,
}: DocumentIngestionPanelProps) {
  const [activeTab, setActiveTab] = useState<"upload" | "note">("upload");
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  // File upload state
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [uploadTitle, setUploadTitle] = useState("");
  const [uploadScope, setUploadScope] = useState<VisibilityScope>("PRIVATE");
  const [uploadOrigin, setUploadOrigin] = useState("owner_upload");
  const [uploadTags, setUploadTags] = useState("");
  const [uploadValidationError, setUploadValidationError] = useState<
    string | null
  >(null);

  // Manual note state
  const [noteTitle, setNoteTitle] = useState("");
  const [noteContent, setNoteContent] = useState("");
  const [noteScope, setNoteScope] = useState<VisibilityScope>("PRIVATE");
  const [noteOrigin, setNoteOrigin] = useState("owner_manual");
  const [noteTags, setNoteTags] = useState("");
  const [noteValidationError, setNoteValidationError] = useState<string | null>(
    null
  );

  const handleFileChange = (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0] ?? null;
    setSelectedFile(file);
    setUploadValidationError(null);
  };

  const handleUploadSubmit = async (event: FormEvent) => {
    event.preventDefault();
    setUploadValidationError(null);

    if (!selectedFile) {
      setUploadValidationError("Select a PDF, TXT, Markdown, or JSON file.");
      return;
    }
    if (!hasAllowedExtension(selectedFile.name)) {
      setUploadValidationError(
        "Unsupported file extension. Allowed formats: .pdf, .txt, .md, .markdown, .json."
      );
      return;
    }
    if (selectedFile.size === 0) {
      setUploadValidationError("The selected file is empty.");
      return;
    }
    if (selectedFile.size > MAX_UPLOAD_BYTES) {
      setUploadValidationError(
        `File exceeds the 5 MB limit (${formatBytes(selectedFile.size)}).`
      );
      return;
    }

    const succeeded = await onUploadFile({
      file: selectedFile,
      title: uploadTitle.trim() || undefined,
      visibility_scope: uploadScope,
      source_origin: uploadOrigin.trim() || "owner_upload",
      tags: parseTagInput(uploadTags),
    });

    if (succeeded) {
      setSelectedFile(null);
      setUploadTitle("");
      setUploadTags("");
      if (fileInputRef.current) {
        fileInputRef.current.value = "";
      }
    }
  };

  const handleNoteSubmit = async (event: FormEvent) => {
    event.preventDefault();
    setNoteValidationError(null);

    const trimmedTitle = noteTitle.trim();
    const trimmedContent = noteContent.trim();
    if (!trimmedTitle) {
      setNoteValidationError("Note title is required.");
      return;
    }
    if (!trimmedContent) {
      setNoteValidationError("Note content cannot be empty.");
      return;
    }

    const succeeded = await onCreateNote({
      title: trimmedTitle,
      content: trimmedContent,
      visibility_scope: noteScope,
      source_origin: noteOrigin.trim() || "owner_manual",
      tags: parseTagInput(noteTags),
    });

    if (succeeded) {
      setNoteTitle("");
      setNoteContent("");
      setNoteTags("");
    }
  };

  return (
    <Card className="p-5">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 pb-3">
        <div>
          <h2 className="text-base font-semibold text-slate-900">
            Ingest Knowledge
          </h2>
          <p className="text-xs text-slate-500">
            All uploaded files and manual notes start as Unverified (AI
            Inference) until explicitly confirmed by the Owner.
          </p>
        </div>
        <div
          role="tablist"
          aria-label="Knowledge ingestion mode"
          className="inline-flex rounded-lg border border-slate-200 bg-slate-100 p-0.5"
        >
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "upload"}
            onClick={() => setActiveTab("upload")}
            className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition-colors ${
              activeTab === "upload"
                ? "bg-white text-slate-900 shadow-xs"
                : "text-slate-600 hover:text-slate-900"
            }`}
          >
            <FileUp className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Upload File</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "note"}
            onClick={() => setActiveTab("note")}
            className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition-colors ${
              activeTab === "note"
                ? "bg-white text-slate-900 shadow-xs"
                : "text-slate-600 hover:text-slate-900"
            }`}
          >
            <StickyNote className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Manual Note</span>
          </button>
        </div>
      </div>

      {activeTab === "upload" ? (
        <form
          key="upload-form"
          onSubmit={(e) => void handleUploadSubmit(e)}
          className="mt-4 space-y-4"
        >
          {uploadValidationError && (
            <p
              role="alert"
              className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700"
            >
              {uploadValidationError}
            </p>
          )}
          <div className="grid gap-4 sm:grid-cols-2">
            <label className="block text-xs font-medium text-slate-700 sm:col-span-2">
              Document File (PDF, TXT, Markdown, JSON — max 5 MB)
              <input
                ref={fileInputRef}
                type="file"
                accept=".pdf,.txt,.md,.markdown,.json"
                onChange={handleFileChange}
                disabled={isSubmitting}
                className="mt-1.5 block w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-700 file:mr-3 file:rounded-md file:border-0 file:bg-cyan-50 file:px-3 file:py-1 file:text-xs file:font-semibold file:text-cyan-800 hover:file:bg-cyan-100"
              />
              {selectedFile && (
                <span className="mt-1 block text-[11px] text-slate-500">
                  Selected: {selectedFile.name} (
                  {formatBytes(selectedFile.size)})
                </span>
              )}
            </label>

            <label className="block text-xs font-medium text-slate-700">
              Document Title (optional)
              <input
                type="text"
                value={uploadTitle}
                onChange={(e) => setUploadTitle(e.target.value)}
                disabled={isSubmitting}
                placeholder="Defaults to sanitized filename"
                maxLength={200}
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-cyan-600 focus:outline-none"
              />
            </label>

            <label className="block text-xs font-medium text-slate-700">
              Upload Visibility Scope
              <select
                value={uploadScope}
                onChange={(e) =>
                  setUploadScope(e.target.value as VisibilityScope)
                }
                disabled={isSubmitting}
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-cyan-600 focus:outline-none"
              >
                {SCOPES.map((scope) => (
                  <option key={scope} value={scope}>
                    {scope}
                  </option>
                ))}
              </select>
            </label>

            <label className="block text-xs font-medium text-slate-700">
              Upload Source Origin
              <input
                type="text"
                value={uploadOrigin}
                onChange={(e) => setUploadOrigin(e.target.value)}
                disabled={isSubmitting}
                maxLength={120}
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-cyan-600 focus:outline-none"
              />
            </label>

            <label className="block text-xs font-medium text-slate-700">
              Upload Tags (comma-separated)
              <input
                type="text"
                value={uploadTags}
                onChange={(e) => setUploadTags(e.target.value)}
                disabled={isSubmitting}
                placeholder="architecture, bio, projects"
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-cyan-600 focus:outline-none"
              />
            </label>
          </div>
          <div className="flex justify-end">
            <Button type="submit" disabled={isSubmitting}>
              <FileUp className="h-4 w-4" aria-hidden="true" />
              <span>
                {isSubmitting ? "Uploading & indexing..." : "Upload Document"}
              </span>
            </Button>
          </div>
        </form>
      ) : (
        <form
          key="note-form"
          onSubmit={(e) => void handleNoteSubmit(e)}
          className="mt-4 space-y-4"
        >
          {noteValidationError && (
            <p
              role="alert"
              className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700"
            >
              {noteValidationError}
            </p>
          )}
          <div className="grid gap-4 sm:grid-cols-2">
            <label className="block text-xs font-medium text-slate-700">
              Note Title
              <input
                type="text"
                required
                value={noteTitle}
                onChange={(e) => setNoteTitle(e.target.value)}
                disabled={isSubmitting}
                placeholder="Career summary or design note"
                maxLength={200}
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-cyan-600 focus:outline-none"
              />
            </label>

            <label className="block text-xs font-medium text-slate-700">
              Note Visibility Scope
              <select
                value={noteScope}
                onChange={(e) =>
                  setNoteScope(e.target.value as VisibilityScope)
                }
                disabled={isSubmitting}
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-cyan-600 focus:outline-none"
              >
                {SCOPES.map((scope) => (
                  <option key={scope} value={scope}>
                    {scope}
                  </option>
                ))}
              </select>
            </label>

            <label className="block text-xs font-medium text-slate-700">
              Note Source Origin
              <input
                type="text"
                value={noteOrigin}
                onChange={(e) => setNoteOrigin(e.target.value)}
                disabled={isSubmitting}
                maxLength={120}
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-cyan-600 focus:outline-none"
              />
            </label>

            <label className="block text-xs font-medium text-slate-700">
              Note Tags (comma-separated)
              <input
                type="text"
                value={noteTags}
                onChange={(e) => setNoteTags(e.target.value)}
                disabled={isSubmitting}
                placeholder="personal, preferences"
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-cyan-600 focus:outline-none"
              />
            </label>

            <label className="block text-xs font-medium text-slate-700 sm:col-span-2">
              Note Content
              <textarea
                required
                rows={4}
                value={noteContent}
                onChange={(e) => setNoteContent(e.target.value)}
                disabled={isSubmitting}
                placeholder="Enter personal knowledge, notes, or structured reference text..."
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-cyan-600 focus:outline-none"
              />
            </label>
          </div>
          <div className="flex justify-end">
            <Button type="submit" disabled={isSubmitting}>
              <StickyNote className="h-4 w-4" aria-hidden="true" />
              <span>
                {isSubmitting ? "Saving & indexing..." : "Create Manual Note"}
              </span>
            </Button>
          </div>
        </form>
      )}
    </Card>
  );
}
