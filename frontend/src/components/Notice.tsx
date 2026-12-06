import type { ReactNode } from "react";
import { ApiError } from "../api/client";

export function Loading({ label }: { label: string }) {
  return (
    <div className="card notice" role="status" aria-live="polite">
      <span className="spinner" aria-hidden="true" />
      {label}
    </div>
  );
}

/** An API failure with a readable message and, where it makes sense, a retry action. */
export function ErrorNotice({
  title,
  error,
  onRetry,
  children,
}: {
  title: string;
  error: Error;
  onRetry?: () => void;
  children?: ReactNode;
}) {
  const notFound = error instanceof ApiError && error.status === 404;
  return (
    <div className="card notice notice--error" role="alert">
      <p className="notice__title">{title}</p>
      <p>{notFound ? "This match is not available for replay." : error.message}</p>
      {onRetry && !notFound && (
        <button type="button" className="button" onClick={onRetry}>
          Try again
        </button>
      )}
      {children}
    </div>
  );
}
