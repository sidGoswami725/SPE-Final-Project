import type { BackendStatus } from "../hooks/useBackendStatus";

const LABELS = {
  checking: "Connecting…",
  connected: "Connected",
  reconnecting: "Reconnecting…",
  offline: "Offline",
} as const;

function describe({ connection, health }: BackendStatus) {
  const notReady = connection === "connected" && health?.status !== "ok";
  const tone = notReady ? "warn" : connection === "connected" ? "ok" : connection === "checking" ? "idle" : "bad";
  const details = [
    notReady && health?.model_error ? "model unavailable" : null,
    notReady && health?.data_error ? "match data unavailable" : null,
  ].filter(Boolean);
  return { tone, text: notReady ? "Backend not ready" : LABELS[connection], details };
}

/** Header: backend connection and readiness (from GET /health, polled every 10 s). */
export function ConnectionStatus({ status }: { status: BackendStatus }) {
  const { tone, text, details } = describe(status);
  return (
    <p className={`connection connection--${tone}`} role="status" title={details.join(", ") || undefined}>
      <span className="connection__dot" aria-hidden="true" />
      <span className="connection__text">{text}</span>
      {details.length > 0 && <span className="sr-only"> — {details.join(", ")}</span>}
    </p>
  );
}

/** Footer: data source and the model being served. */
export function StatusBar({ status }: { status: BackendStatus }) {
  const { version } = status;
  return (
    <footer className="site-footer" role="contentinfo">
      <div className="site-footer__inner">
        <span>Data: Cricsheet ball-by-ball records (historical)</span>
        {version && (
          <span className="site-footer__meta">
            Model {version.model_version ?? "not loaded"} · features v{version.feature_version}
            {version.git_commit ? ` · build ${version.git_commit.slice(0, 7)}` : ""}
          </span>
        )}
      </div>
    </footer>
  );
}
