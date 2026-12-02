import { useSearchParams } from "react-router-dom";
import "../clips.css";

const ERRORS: Record<string, string> = {
  not_allowed: "Bu Steam hisobiga ruxsat berilmagan. Administratorga SteamID'ingizni yuboring.",
  cancelled: "Kirish bekor qilindi.",
};

export default function LoginPage() {
  const [params] = useSearchParams();
  const error = params.get("error");
  const next = params.get("next") || "/";
  const steamid = params.get("steamid");
  return (
    <div className="page login-page">
      <section className="panel login-box">
        <h1 className="page-title">Kirish</h1>
        <p className="muted">csdemo — faqat do'stlar uchun. Steam hisobingiz bilan kiring.</p>
        {error && (
          <p className="error-text">
            {ERRORS[error] ?? "Kirishda xatolik"}
            {steamid ? ` (SteamID: ${steamid})` : ""}
          </p>
        )}
        <a className="btn btn-primary steam-btn" href={`/api/auth/steam?next=${encodeURIComponent(next)}`}>
          Steam orqali kirish
        </a>
      </section>
    </div>
  );
}
