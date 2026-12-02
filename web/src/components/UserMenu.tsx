import { useQuery } from "@tanstack/react-query";
import { Link, useLocation } from "react-router-dom";
import { getMe, logout } from "../api/clips";
import "../clips.css";

/** Top-bar login state. Pages themselves redirect to /login on any 401 (api/clips.ts). */
export function UserMenu() {
  const loc = useLocation();
  const me = useQuery({ queryKey: ["me"], queryFn: getMe, staleTime: 60_000, retry: false });
  if (!me.data || loc.pathname.startsWith("/login")) return null;
  if (!me.data.authenticated) {
    return (
      <Link className="btn btn-sm user-menu" to={`/login?next=${encodeURIComponent(loc.pathname)}`}>
        Kirish
      </Link>
    );
  }
  return (
    <div className="user-menu">
      <a className="muted small num user-id" href={`https://steamcommunity.com/profiles/${me.data.steamid}`} target="_blank" rel="noreferrer">
        {me.data.is_admin ? "admin" : ""}
        <span className="user-steamid">
          {me.data.is_admin ? " · " : ""}
          {me.data.steamid}
        </span>
      </a>
      {!me.data.auth_disabled && (
        <button type="button" className="btn btn-sm btn-ghost" onClick={() => logout().finally(() => location.assign("/login"))}>
          Chiqish
        </button>
      )}
    </div>
  );
}
