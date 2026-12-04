import { FormEvent, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import {
  AlertTriangle,
  CheckCircle2,
  ExternalLink,
  MessageSquareCode,
  Plus,
  Send,
  Trash2,
} from "lucide-react";
import { ApiError, apiClient } from "../services/api";
import type {
  ChatMessage,
  Conversation,
  LLMUnavailableDetail,
  PublicSettings,
  Repository,
} from "../types/api";
import { EvidenceBadge } from "../components/EvidenceBadge";
import { CitationCard } from "../components/CitationCard";

const SUGGESTED_QUESTIONS = [
  "Where is owner creation and validation handled?",
  "How does dependency injection work in this repository?",
  "How are veterinary visits recorded for a pet?",
  "Which repository handles owner lookup queries?",
];

function renderMarkdownWithCode(content: string) {
  const parts = content.split(/(```[\s\S]*?```)/g);
  return parts.map((part, idx) => {
    if (part.startsWith("```") && part.endsWith("```")) {
      const inner = part.slice(3, -3).replace(/^[a-zA-Z0-9_-]+\n/, "");
      return (
        <pre
          key={idx}
          className="my-2 overflow-x-auto rounded border border-border-subtle bg-surface-0 p-3 text-xs font-mono text-ink-primary whitespace-pre"
        >
          {inner}
        </pre>
      );
    }
    return (
      <div key={idx} className="whitespace-pre-wrap leading-relaxed">
        {part}
      </div>
    );
  });
}

export function ChatPage() {
  const [repos, setRepos] = useState<Repository[]>([]);
  const [settings, setSettings] = useState<PublicSettings | null>(null);
  const [selectedRepoId, setSelectedRepoId] = useState("");
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [activeConvId, setActiveConvId] = useState<string>("");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [question, setQuestion] = useState("");
  const [sending, setSending] = useState(false);
  const [loadingMessages, setLoadingMessages] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [unavailableEvidence, setUnavailableEvidence] = useState<LLMUnavailableDetail | null>(null);

  const completedRepos = useMemo(
    () =>
      repos.filter(
        (r) =>
          r.active_version_id !== null ||
          r.latest_version?.status === "COMPLETED" ||
          r.latest_version?.status === "READY"
      ),
    [repos]
  );

  useEffect(() => {
    Promise.all([apiClient.listRepositories(), apiClient.getSettings()])
      .then(([repoRes, settingsRes]) => {
        setRepos(repoRes.items);
        setSettings(settingsRes);
        const ready = repoRes.items.find(
          (r) =>
            r.active_version_id !== null ||
            r.latest_version?.status === "COMPLETED" ||
            r.latest_version?.status === "READY"
        );
        if (ready) setSelectedRepoId(ready.id);
      })
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to initialize chat."));
  }, []);

  useEffect(() => {
    if (!selectedRepoId) {
      setConversations([]);
      setActiveConvId("");
      setMessages([]);
      return;
    }
    setError(null);
    setUnavailableEvidence(null);
    apiClient
      .listConversations(selectedRepoId)
      .then((list) => {
        setConversations(list);
        setActiveConvId(list[0]?.id ?? "");
      })
      .catch((err) =>
        setError(err instanceof Error ? err.message : "Failed to load conversations.")
      );
  }, [selectedRepoId]);

  useEffect(() => {
    if (!selectedRepoId || !activeConvId) {
      setMessages([]);
      return;
    }
    setLoadingMessages(true);
    apiClient
      .listMessages(selectedRepoId, activeConvId)
      .then(setMessages)
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load messages."))
      .finally(() => setLoadingMessages(false));
  }, [selectedRepoId, activeConvId]);

  async function handleNewConversation(): Promise<string | null> {
    if (!selectedRepoId) return null;
    setError(null);
    try {
      const created = await apiClient.createConversation(selectedRepoId);
      setConversations((prev) => [created, ...prev]);
      setActiveConvId(created.id);
      setMessages([]);
      setUnavailableEvidence(null);
      return created.id;
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create conversation.");
      return null;
    }
  }

  async function handleDeleteConversation(convId: string) {
    if (!selectedRepoId) return;
    try {
      await apiClient.deleteConversation(selectedRepoId, convId);
      const remaining = conversations.filter((c) => c.id !== convId);
      setConversations(remaining);
      if (activeConvId === convId) {
        setActiveConvId(remaining[0]?.id ?? "");
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to delete conversation.");
    }
  }

  async function handleAsk(event: FormEvent) {
    event.preventDefault();
    const trimmed = question.trim();
    if (!selectedRepoId || !trimmed) return;

    setError(null);
    setUnavailableEvidence(null);
    setSending(true);
    try {
      let convId = activeConvId;
      if (!convId) {
        const createdId = await handleNewConversation();
        if (!createdId) return;
        convId = createdId;
      }

      const res = await apiClient.askQuestion(selectedRepoId, convId, trimmed);
      setMessages((prev) => [...prev, res.user_message, res.assistant_message]);
      setQuestion("");
      // Refresh conversation title in sidebar
      const updatedConvs = await apiClient.listConversations(selectedRepoId);
      setConversations(updatedConvs);
    } catch (err) {
      if (err instanceof ApiError && err.status === 503 && err.detail && typeof err.detail === "object") {
        const detail = err.detail as LLMUnavailableDetail;
        if (detail.code === "llm_not_configured") {
          setUnavailableEvidence(detail);
          return;
        }
      }
      setError(err instanceof Error ? err.message : "Failed to get AI response.");
    } finally {
      setSending(false);
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">AI Code Chat</h1>
          <p className="text-xs text-ink-secondary mt-0.5">
            Evidence-grounded repository Q&A with independent citation verification and abstention.
          </p>
        </div>

        <select
          value={selectedRepoId}
          onChange={(e) => setSelectedRepoId(e.target.value)}
          className="rounded-md border border-border-subtle bg-surface-1 px-3 py-1.5 text-xs font-mono focus:border-accent-violet focus:outline-none"
        >
          <option value="">Select indexed repository...</option>
          {completedRepos.map((repo) => (
            <option key={repo.id} value={repo.id}>
              {repo.owner}/{repo.name}
            </option>
          ))}
        </select>
      </div>

      {/* Explicit AI Provider Status Banner */}
      {settings && (
        <div
          className={`flex items-start gap-2.5 rounded-lg border px-4 py-3 text-xs ${
            settings.llm_configured
              ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
              : "border-amber-500/30 bg-amber-500/10 text-amber-300"
          }`}
        >
          {settings.llm_configured ? (
            <>
              <CheckCircle2 className="h-4 w-4 shrink-0 mt-0.5" />
              <div>
                <span className="font-semibold">AI Provider Configured: </span>
                <span className="font-mono">
                  {settings.llm_provider} · {settings.openai_chat_model}
                </span>
              </div>
            </>
          ) : (
            <>
              <AlertTriangle className="h-4 w-4 shrink-0 mt-0.5" />
              <div>
                <div className="font-semibold">
                  Live AI Answers Unavailable ({settings.llm_provider} API key not configured)
                </div>
                <div className="opacity-90 mt-0.5">
                  Set <code className="font-mono">OPENAI_API_KEY</code> in{" "}
                  <code className="font-mono">backend/.env</code> and restart the backend to enable live AI synthesis. Submitting a question right now will run real BM25 retrieval and display retrieved source snippets without fabricating an AI answer.
                </div>
              </div>
            </>
          )}
        </div>
      )}

      {error && (
        <div className="rounded-md border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-300">
          {error}
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        {/* Conversations Sidebar */}
        <div className="lg:col-span-3 rounded-lg border border-border-subtle bg-surface-1 flex flex-col max-h-[68vh]">
          <div className="border-b border-border-subtle p-3 flex items-center justify-between">
            <span className="text-xs font-semibold">Conversations</span>
            <button
              type="button"
              onClick={handleNewConversation}
              disabled={!selectedRepoId}
              className="inline-flex items-center gap-1 rounded bg-accent-violet/15 border border-accent-violet/30 px-2 py-1 text-[11px] font-medium text-accent-violet hover:bg-accent-violet/25 disabled:opacity-50 cursor-pointer"
            >
              <Plus className="h-3 w-3" />
              New
            </button>
          </div>
          <div className="flex-1 overflow-y-auto p-2 space-y-1">
            {conversations.length === 0 ? (
              <div className="p-3 text-xs text-ink-muted">
                No conversations yet. Ask a question to start one.
              </div>
            ) : (
              conversations.map((conv) => (
                <div
                  key={conv.id}
                  className={`flex items-center justify-between gap-1 rounded px-2.5 py-2 text-xs transition-colors ${
                    conv.id === activeConvId
                      ? "bg-accent-violet/15 text-accent-violet border border-accent-violet/25"
                      : "text-ink-secondary hover:bg-surface-2"
                  }`}
                >
                  <button
                    type="button"
                    onClick={() => {
                      setActiveConvId(conv.id);
                      setUnavailableEvidence(null);
                    }}
                    className="flex-1 text-left truncate cursor-pointer"
                  >
                    {conv.title}
                  </button>
                  <button
                    type="button"
                    onClick={() => handleDeleteConversation(conv.id)}
                    aria-label="Delete conversation"
                    className="p-1 text-ink-muted hover:text-rose-400 cursor-pointer"
                  >
                    <Trash2 className="h-3 w-3" />
                  </button>
                </div>
              ))
            )}
          </div>
        </div>

        {/* Chat Thread & Input */}
        <div className="lg:col-span-9 rounded-lg border border-border-subtle bg-surface-1 flex flex-col h-[68vh]">
          <div className="flex-1 overflow-y-auto p-4 space-y-4">
            {loadingMessages ? (
              <div className="text-xs text-ink-secondary">Loading messages...</div>
            ) : messages.length === 0 && !unavailableEvidence ? (
              <div className="h-full flex flex-col items-center justify-center text-center space-y-4 max-w-lg mx-auto">
                <MessageSquareCode className="h-9 w-9 text-accent-violet opacity-80" />
                <div>
                  <div className="text-sm font-semibold">Ask About This Codebase</div>
                  <p className="text-xs text-ink-secondary mt-1">
                    Questions retrieve repository chunks via Hybrid RRF / BM25 and verify every citation independently against the active snapshot.
                  </p>
                </div>
                <div className="flex flex-wrap justify-center gap-2">
                  {SUGGESTED_QUESTIONS.map((q) => (
                    <button
                      key={q}
                      type="button"
                      onClick={() => setQuestion(q)}
                      className="rounded-md border border-border-subtle bg-surface-0 px-2.5 py-1.5 text-xs text-ink-secondary hover:border-accent-violet/50 hover:text-ink-primary cursor-pointer"
                    >
                      {q}
                    </button>
                  ))}
                </div>
              </div>
            ) : (
              <>
                {messages.map((msg) => (
                  <div
                    key={msg.id}
                    className={`rounded-lg border p-4 space-y-3 text-sm ${
                      msg.role === "USER"
                        ? "border-accent-violet/30 bg-accent-violet/8 ml-8"
                        : "border-border-subtle bg-surface-0 mr-4"
                    }`}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                      <span className="font-mono font-semibold text-ink-muted">
                        {msg.role === "USER" ? "DEVELOPER" : "COGNICODE"}
                      </span>
                      <div className="flex items-center gap-2">
                        {msg.evidence_status && <EvidenceBadge status={msg.evidence_status} />}
                        {typeof msg.retrieval_debug_json?.retrieval_mode === "string" && (
                          <span className="rounded bg-surface-2 px-1.5 py-0.5 text-[10px] font-mono text-ink-muted">
                            {msg.retrieval_debug_json.retrieval_mode}
                          </span>
                        )}
                      </div>
                    </div>

                    <div className="text-sm text-ink-primary">
                      {renderMarkdownWithCode(msg.content)}
                    </div>

                    {msg.citations_json.length > 0 && (
                      <div className="space-y-2 pt-2 border-t border-border-subtle">
                        <div className="text-[11px] font-semibold uppercase tracking-wider text-ink-muted">
                          Verified Repository Citations ({msg.citations_json.length})
                        </div>
                        <div className="space-y-2">
                          {msg.citations_json.map((cit, i) => (
                            <CitationCard
                              key={`${cit.file_path}-${cit.start_line}-${i}`}
                              repositoryId={selectedRepoId}
                              citation={cit}
                              index={i}
                            />
                          ))}
                        </div>
                      </div>
                    )}
                  </div>
                ))}

                {unavailableEvidence && (
                  <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-4 space-y-3 text-xs">
                    <div className="font-semibold text-amber-300">
                      {unavailableEvidence.message}
                    </div>
                    <div className="text-ink-secondary">
                      Retrieval ran cleanly via{" "}
                      <code className="font-mono">{unavailableEvidence.retrieval_mode ?? "bm25"}</code>{" "}
                      and found {unavailableEvidence.retrieved_chunks?.length ?? 0} matching source chunks:
                    </div>
                    <div className="space-y-2">
                      {(unavailableEvidence.retrieved_chunks ?? []).map((ch, idx) => (
                        <div
                          key={`${ch.file_path}-${ch.start_line}-${idx}`}
                          className="rounded border border-border-subtle bg-surface-1 p-2.5 space-y-1.5"
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-mono text-accent-cyan truncate">
                              {ch.file_path} (L{ch.start_line}–L{ch.end_line})
                            </span>
                            <Link
                              to={`/explorer?repo=${encodeURIComponent(
                                selectedRepoId
                              )}&file=${encodeURIComponent(ch.file_path)}&line=${ch.start_line}`}
                              className="inline-flex items-center gap-1 text-accent-cyan hover:underline shrink-0"
                            >
                              Open
                              <ExternalLink className="h-3 w-3" />
                            </Link>
                          </div>
                          <pre className="overflow-x-auto text-[11px] font-mono text-ink-secondary whitespace-pre-wrap line-clamp-4">
                            {ch.content}
                          </pre>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </>
            )}
          </div>

          <form
            onSubmit={handleAsk}
            className="border-t border-border-subtle p-3 flex items-center gap-2 bg-surface-1"
          >
            <input
              type="text"
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              disabled={!selectedRepoId || sending}
              placeholder={
                selectedRepoId
                  ? "Ask a technical question grounded in this repository..."
                  : "Import and index a repository first..."
              }
              className="flex-1 rounded-md border border-border-subtle bg-surface-0 px-3 py-2 text-xs focus:border-accent-violet focus:outline-none"
            />
            <button
              type="submit"
              disabled={!selectedRepoId || sending || question.trim().length < 2}
              className="inline-flex items-center gap-1.5 rounded-md bg-accent-violet px-4 py-2 text-xs font-medium text-white hover:bg-accent-violet/90 disabled:opacity-50 cursor-pointer"
            >
              <Send className="h-3.5 w-3.5" />
              {sending ? "Retrieving..." : "Ask"}
            </button>
          </form>
        </div>
      </div>
    </div>
  );
}
