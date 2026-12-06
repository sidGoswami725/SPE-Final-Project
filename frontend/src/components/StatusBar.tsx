import type { BackendStatus } from "../hooks/useBackendStatus";

const LABELS = {
  checking: "Connecting…",
  connected: "Connected",
  reconnecting: "Reconnecting…",
  offline: "Offline",
} as const;

/** Footer: backend connection, readiness and the model being served. */
export function StatusBar({ status }: { status: BackendStatus }) {
  const { connection, health, version } = status;
  const notReady = connection === "connected" && health?.status !== "ok";
  const tone = notReady ? "warn" : connection === "connected" ? "ok" : connection === "checking" ? "idle" : "bad";
  return (
    <footer className="status-bar" role="contentinfo">
      <span className={`status-dot status-dot--${tone}`} aria-hidden="true" />
      <span>
        {notReady ? "Backend not ready" : LABELS[connection]}
        {notReady && health?.model_error ? ` — model unavailable` : ""}
        {notReady && health?.data_error ? ` — match data unavailable` : ""}
      </span>
      {version && (
        <span className="status-bar__meta">
          Model {version.model_version ?? "not loaded"} · features v{version.feature_version}
          {version.git_commit ? ` · build ${version.git_commit.slice(0, 7)}` : ""}
        </span>
      )}
      <span className="status-bar__meta">Data: Cricsheet (historical)</span>
    </footer>
  );
}
