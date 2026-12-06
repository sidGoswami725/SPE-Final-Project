import { useEffect, useState } from "react";
import { getHealth, getVersion } from "../api/client";
import type { Health, Version } from "../api/types";

export const HEALTH_POLL_MS = 10_000;
const OFFLINE_AFTER_FAILURES = 3;

export type Connection = "checking" | "connected" | "reconnecting" | "offline";

export interface BackendStatus {
  connection: Connection;
  health: Health | null; // last health report received
  version: Version | null;
}

/** Polls GET /health every 10 s (contract section 4) and loads GET /version once it is reachable. */
export function useBackendStatus(): BackendStatus {
  const [health, setHealth] = useState<Health | null>(null);
  const [version, setVersion] = useState<Version | null>(null);
  const [failures, setFailures] = useState(0);
  const [checked, setChecked] = useState(false);

  useEffect(() => {
    let controller = new AbortController();
    let versionLoaded = false;
    const check = async () => {
      controller = new AbortController();
      try {
        const report = await getHealth(controller.signal);
        setHealth(report);
        setFailures(0);
        if (!versionLoaded) {
          versionLoaded = true;
          getVersion(controller.signal).then(setVersion, () => (versionLoaded = false));
        }
      } catch (err) {
        if ((err as Error).name !== "AbortError") setFailures((n) => n + 1);
      } finally {
        setChecked(true);
      }
    };
    void check();
    const timer = window.setInterval(check, HEALTH_POLL_MS);
    return () => {
      window.clearInterval(timer);
      controller.abort();
    };
  }, []);

  const connection: Connection = !checked
    ? "checking"
    : failures === 0
      ? "connected"
      : failures < OFFLINE_AFTER_FAILURES
        ? "reconnecting"
        : "offline";
  return { connection, health, version };
}
