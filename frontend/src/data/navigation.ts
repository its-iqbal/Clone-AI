import type { LucideIcon } from "lucide-react";
import {
  AudioLines,
  BookOpen,
  Bot,
  Brain,
  FileCheck2,
  LayoutDashboard,
  MessageSquare,
  Settings,
  ShieldCheck,
  Sparkles,
} from "lucide-react";

export interface NavItemConfig {
  id: string;
  label: string;
  path: string;
  icon: LucideIcon;
  status: "live" | "preview" | "planned";
  milestone: string;
  summary: string;
  plannedCapabilities?: string[];
}

export const NAV_ITEMS: NavItemConfig[] = [
  {
    id: "overview",
    label: "Overview",
    path: "/",
    icon: LayoutDashboard,
    status: "live",
    milestone: "Milestone 1.3",
    summary: "System health, backend connectivity, and module readiness.",
  },
  {
    id: "chat",
    label: "AI Chat",
    path: "/chat",
    icon: MessageSquare,
    status: "preview",
    milestone: "Milestone 1.5",
    summary: "Authenticated text chat interface powered by Google Gemini.",
  },
  {
    id: "personality",
    label: "My Personality",
    path: "/personality",
    icon: Sparkles,
    status: "planned",
    milestone: "Phase 2",
    summary:
      "Versioned communication style, core values, tone-by-role rules, and epistemic guardrails.",
    plannedCapabilities: [
      "Versioned personality profiles authored solely by the owner",
      "Role-aware tone adaptation (Owner, Trusted, Guest) without altering facts",
      "Explicit boundaries to prevent fabricated personal claims",
    ],
  },
  {
    id: "knowledge",
    label: "Knowledge Base",
    path: "/knowledge",
    icon: BookOpen,
    status: "planned",
    milestone: "Phase 2",
    summary:
      "Personal document ingestion, deterministic chunking, and scope-filtered RAG retrieval.",
    plannedCapabilities: [
      "Ingest Markdown, PDF, text, and structured notes with preserved provenance",
      "Pre-retrieval visibility_scope filtering (Public, Trusted, Private, Confidential)",
      "Source citations and verification status (never auto-promoted on upload)",
    ],
  },
  {
    id: "memory",
    label: "Memory",
    path: "/memory",
    icon: Brain,
    status: "planned",
    milestone: "Phase 3",
    summary:
      "Hybrid working, episodic, and semantic long-term memory with owner approval gates.",
    plannedCapabilities: [
      "Candidate memories enter as PENDING_APPROVAL (AI_INFERENCE)",
      "Separate owner approval vs. explicit VERIFIED_FACT confirmation",
      "Full source conversation/message provenance tracking",
    ],
  },
  {
    id: "voice-avatar",
    label: "Voice & Avatar",
    path: "/voice-avatar",
    icon: AudioLines,
    status: "planned",
    milestone: "Phase 4",
    summary:
      "Replaceable Speech-to-Text, Text-to-Speech, and async AI avatar rendering.",
    plannedCapabilities: [
      "Two-layer authorization: global owner consent + per-user feature permission",
      "Replaceable VoiceProvider (ElevenLabs candidate) and AvatarProvider",
      "Async media job queue with graceful fallback to text chat",
    ],
  },
  {
    id: "agents",
    label: "Agents & Tasks",
    path: "/agents",
    icon: Bot,
    status: "planned",
    milestone: "Phase 5",
    summary:
      "Safe AI task execution starting with knowledge search, summarization, and drafting.",
    plannedCapabilities: [
      "Read-only and low-impact draft tools only in initial phases",
      "Tamper-resistant HITL approvals with SHA-256 argument hashes and expiry",
      "Atomic APPROVED -> EXECUTING state transition to prevent duplicate runs",
    ],
  },
  {
    id: "users",
    label: "Users & Permissions",
    path: "/users",
    icon: ShieldCheck,
    status: "planned",
    milestone: "Milestone 1.4",
    summary:
      "Firebase Authentication integration, server-side RBAC roles, and visibility scopes.",
    plannedCapabilities: [
      "Server-resolved OWNER, TRUSTED, GUEST, and REVIEWER roles",
      "Secure one-time OWNER bootstrap locked after initial owner setup",
      "Per-user scope and voice/avatar permission management",
    ],
  },
  {
    id: "audit",
    label: "Audit Logs",
    path: "/audit",
    icon: FileCheck2,
    status: "planned",
    milestone: "Milestone 1.4 / Phase 2",
    summary:
      "Immutable, append-only security and operational event log viewer for authorized roles.",
    plannedCapabilities: [
      "Tracks logins, scope denials, memory confirmations, and agent executions",
      "Protected by collection-scoped MongoDB permissions (insert/find only)",
      "Correlation ID search across backend requests",
    ],
  },
  {
    id: "settings",
    label: "Settings",
    path: "/settings",
    icon: Settings,
    status: "planned",
    milestone: "Milestone 1.4+",
    summary:
      "Runtime environment overview, provider configuration, and owner consent controls.",
    plannedCapabilities: [
      "Manage system-level owner likeness consent (voice clone & avatar)",
      "Inspect non-secret active model and embedding configuration",
      "Trigger manual knowledge/memory portability exports",
    ],
  },
];
