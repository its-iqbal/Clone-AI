import { AlertCircle, Info, MessageSquare, Send } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Badge } from "../components/ui/Badge";
import { Button } from "../components/ui/Button";
import { Card } from "../components/ui/Card";
import type { SystemHealthSnapshot } from "../types/api";

interface ChatMessage {
  id: string;
  sender: "user" | "system";
  text: string;
  timestamp: string;
}

interface ChatPageProps {
  health: SystemHealthSnapshot;
}

export function ChatPage({ health }: ChatPageProps) {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [noticeError, setNoticeError] = useState<string | null>(null);

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const trimmed = input.trim();
    if (!trimmed) {
      setNoticeError("Please enter a message before sending.");
      return;
    }

    setNoticeError(null);
    setIsSubmitting(true);

    const userMsg: ChatMessage = {
      id: `user-${Date.now()}`,
      sender: "user",
      text: trimmed,
      timestamp: new Date().toLocaleTimeString(),
    };

    const statusMsg: ChatMessage = {
      id: `sys-${Date.now() + 1}`,
      sender: "system",
      text: "AI Chat is not enabled yet. Google Gemini integration will be connected in Milestone 1.5 after Firebase Authentication & RBAC (Milestone 1.4).",
      timestamp: new Date().toLocaleTimeString(),
    };

    setMessages((prev) => [...prev, userMsg, statusMsg]);
    setInput("");
    setIsSubmitting(false);
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <h1 className="text-2xl font-semibold tracking-tight text-slate-900">
              AI Chat
            </h1>
            <Badge variant="cyan">Preview UI</Badge>
          </div>
          <p className="mt-1 text-sm text-slate-600">
            Conversational interface for IQBAL AI. Gemini intelligence will be
            enabled in Milestone 1.5.
          </p>
        </div>
      </div>

      {/* Honest Availability Notice */}
      <div
        role="status"
        className="flex items-start gap-3 rounded-xl border border-cyan-200 bg-cyan-50/70 p-4 text-sm text-cyan-900"
      >
        <Info className="mt-0.5 h-4 w-4 shrink-0 text-cyan-700" aria-hidden="true" />
        <div>
          <p className="font-medium">AI Chat Not Yet Enabled (Milestone 1.5)</p>
          <p className="mt-0.5 text-xs text-cyan-800">
            This interface is ready for upcoming milestones. Backend status:{" "}
            <span className="font-semibold">{health.backendState}</span>. No
            messages are sent to Gemini or persisted yet.
          </p>
        </div>
      </div>

      <Card className="flex min-h-[420px] flex-col overflow-hidden">
        {/* Message Area */}
        <div className="flex-1 space-y-4 overflow-y-auto p-5">
          {messages.length === 0 ? (
            <div className="flex h-full min-h-[260px] flex-col items-center justify-center text-center">
              <div className="flex h-12 w-12 items-center justify-center rounded-xl border border-slate-200 bg-slate-50 text-cyan-600">
                <MessageSquare className="h-6 w-6" aria-hidden="true" />
              </div>
              <h2 className="mt-4 text-base font-semibold text-slate-900">
                Start a conversation preview
              </h2>
              <p className="mt-1 max-w-md text-sm text-slate-500">
                Once Milestone 1.4 (Authentication) and Milestone 1.5 (Gemini
                Integration) are complete, verified answers and citations will
                appear here.
              </p>
            </div>
          ) : (
            messages.map((msg) => (
              <div
                key={msg.id}
                className={`flex flex-col ${
                  msg.sender === "user" ? "items-end" : "items-start"
                }`}
              >
                <div
                  className={`max-w-xl rounded-xl px-4 py-2.5 text-sm ${
                    msg.sender === "user"
                      ? "bg-cyan-600 text-white"
                      : "border border-slate-200 bg-slate-50 text-slate-700"
                  }`}
                >
                  <p>{msg.text}</p>
                </div>
                <span className="mt-1 text-[11px] text-slate-400">
                  {msg.sender === "user" ? "You" : "System Notice"} ·{" "}
                  {msg.timestamp}
                </span>
              </div>
            ))
          )}
        </div>

        {/* Input Form */}
        <div className="border-t border-slate-200 bg-slate-50/70 p-4">
          {noticeError && (
            <div
              role="alert"
              className="mb-3 flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700"
            >
              <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{noticeError}</span>
            </div>
          )}
          <form onSubmit={handleSubmit} className="flex gap-2">
            <label htmlFor="chat-message-input" className="sr-only">
              Message IQBAL AI
            </label>
            <input
              id="chat-message-input"
              type="text"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder="Type a message (Gemini integration scheduled for Milestone 1.5)..."
              className="min-w-0 flex-1 rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-cyan-600 focus:outline-none"
            />
            <Button type="submit" disabled={isSubmitting}>
              <Send className="h-4 w-4" aria-hidden="true" />
              <span>{isSubmitting ? "Sending..." : "Send"}</span>
            </Button>
          </form>
        </div>
      </Card>
    </div>
  );
}
