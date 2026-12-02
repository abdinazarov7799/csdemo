import { Link } from "react-router-dom";
import { ApiError } from "../api/client";

export function Loading({ label = "Yuklanmoqda…" }: { label?: string }) {
  return (
    <div className="state" role="status" aria-live="polite">
      <span className="spinner" aria-hidden />
      <span>{label}</span>
    </div>
  );
}

export function ErrorState({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const msg = error instanceof Error ? error.message : String(error);
  return (
    <div className="state state-error" role="alert">
      <strong>Xatolik yuz berdi</strong>
      <span className="muted">{msg}</span>
      {onRetry && (
        <button type="button" className="btn" onClick={onRetry}>
          Qayta urinish
        </button>
      )}
    </div>
  );
}

export function NotFound({ what = "Sahifa" }: { what?: string }) {
  return (
    <div className="state state-404">
      <div className="big-404">404</div>
      <strong>{what} topilmadi</strong>
      <Link className="btn" to="/">
        O'yinlar ro'yxatiga qaytish
      </Link>
    </div>
  );
}

export const isNotFound = (e: unknown) => e instanceof ApiError && e.status === 404;
