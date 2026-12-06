import { useEffect, useState } from "react";
import { ShieldCheck } from "lucide-react";
import { apiClient } from "../services/api";
import type { PublicSettings } from "../types/api";
import { useTheme } from "../hooks/useTheme";

function formatProviderLabel(rawProvider: string | undefined, modelName: string): string {
  const provider = (rawProvider ?? "").trim().toLowerCase();
  const model = modelName.trim().toLowerCase();
  if (provider === "gemini" || model.startsWith("gemini")) {
    return "Gemini";
  }
  if (provider === "openai" || provider === "openai-compatible") {
    return "OpenAI";
  }
  return rawProvider ? rawProvider : "Unknown";
}

export function SettingsPage() {
  const { theme, setTheme } = useTheme();
  const [settings, setSettings] = useState<PublicSettings | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    apiClient
      .getSettings()
      .then(setSettings)
      .catch((err) =>
        setError(err instanceof Error ? err.message : "Failed to load backend settings.")
      );
  }, []);

  const chatProvider = settings
    ? formatProviderLabel(settings.llm_provider, settings.openai_chat_model)
    : "";
  const embeddingProvider = settings
    ? formatProviderLabel(
        settings.embedding_provider ?? settings.llm_provider,
        settings.embedding_model ?? settings.openai_embedding_model
      )
    : "";
  const activeEmbeddingModel = settings
    ? settings.embedding_model || settings.openai_embedding_model
    : "";
  const embeddingReady = settings
    ? Boolean(settings.embedding_configured ?? settings.openai_configured)
    : false;

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Settings</h1>
        <p className="text-sm text-ink-secondary mt-1">
          Non-secret runtime limits, model configuration, and interface appearance.
        </p>
      </div>

      <div className="rounded-lg border border-border-subtle bg-surface-1 p-5 space-y-3">
        <div className="text-sm font-semibold">Appearance</div>
        <div className="flex items-center gap-3">
          {(["dark", "light"] as const).map((mode) => (
            <button
              key={mode}
              type="button"
              onClick={() => setTheme(mode)}
              className={`rounded-md border px-3 py-1.5 text-xs font-medium capitalize cursor-pointer ${
                theme === mode
                  ? "border-accent-violet bg-accent-violet/15 text-accent-violet"
                  : "border-border-subtle bg-surface-0 text-ink-secondary"
              }`}
            >
              {mode} theme
            </button>
          ))}
        </div>
      </div>

      <div className="rounded-lg border border-border-subtle bg-surface-1 p-5 space-y-4">
        <div className="flex items-center gap-2 text-sm font-semibold">
          <ShieldCheck className="h-4 w-4 text-accent-emerald" />
          Backend Configuration (Sanitized)
        </div>

        {error && <div className="text-xs text-rose-400">{error}</div>}

        {settings && (
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 text-xs">
            <div className="rounded-md border border-border-subtle bg-surface-0 p-3">
              <div className="text-ink-muted">Allowed GitHub Hosts</div>
              <div className="mt-1 font-mono">{settings.allowed_github_hosts.join(", ")}</div>
            </div>
            <div className="rounded-md border border-border-subtle bg-surface-0 p-3">
              <div className="text-ink-muted">Limits</div>
              <div className="mt-1 font-mono">
                Max File: {Math.round(settings.max_file_size_bytes / 1024)} KB · Max Repo:{" "}
                {settings.max_repo_size_mb} MB
              </div>
            </div>
            <div className="rounded-md border border-border-subtle bg-surface-0 p-3">
              <div className="text-ink-muted">Active Providers & Models</div>
              <div className="mt-1 space-y-0.5 font-mono">
                <div>
                  Chat: {chatProvider} · {settings.openai_chat_model}
                </div>
                <div>
                  Embeddings: {embeddingProvider} · {activeEmbeddingModel} (
                  {settings.embedding_dimensions}d)
                </div>
              </div>
            </div>
            <div className="rounded-md border border-border-subtle bg-surface-0 p-3">
              <div className="text-ink-muted">Credential Readiness</div>
              <div className="mt-1 space-y-0.5 font-mono">
                <div>
                  Chat ({chatProvider}): {settings.llm_configured ? "Configured" : "Not configured"}
                </div>
                <div>
                  Embeddings ({embeddingProvider}): {embeddingReady ? "Configured" : "Not configured"}
                </div>
                <div>GitHub PAT: {settings.github_token_configured ? "Configured" : "Not configured"}</div>
                <div>Webhook Secret: {settings.webhook_secret_configured ? "Configured" : "Not configured"}</div>
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
