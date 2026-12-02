import { Link, Route, Routes } from "react-router-dom";
import { USE_MOCKS } from "./api/client";
import { UserMenu } from "./components/UserMenu";
import ClipsPage from "./pages/ClipsPage";
import FeedPage from "./pages/FeedPage";
import MontagePage from "./pages/MontagePage";
import { useBasket } from "./lib/basket";
import "./components/montage/montage.css";
import LoginPage from "./pages/LoginPage";
import MatchesPage from "./pages/MatchesPage";
import MatchPage from "./pages/MatchPage";
import ImportPage from "./pages/ImportPage";
import AdminPage, { AdminLink } from "./pages/AdminPage";
import NotFoundPage from "./pages/NotFoundPage";
import PlayerPage from "./pages/PlayerPage";
import PlayersPage from "./pages/PlayersPage";

function MontageLink() {
  const n = useBasket().length;
  return (
    <Link to="/montage">
      Montaj{n > 0 && <span className="nav-badge" data-testid="basket-count">{n}</span>}
    </Link>
  );
}

export default function App() {
  return (
    <div className="app">
      <header className="topbar">
        <Link to="/" className="brand">
          <img src="/favicon.svg" alt="" width={22} height={22} />
          <span>csdemo</span>
        </Link>
        <nav>
          <Link to="/">O'yinlar</Link>
          <Link to="/clips">Kliplar</Link>
          <MontageLink />
          <Link to="/feed">Do'stlar</Link>
          <Link to="/import">Import</Link>
          <Link to="/players">O'yinchilar</Link>
          <AdminLink />
        </nav>
        {USE_MOCKS && <span className="mock-badge" title="VITE_USE_MOCKS=1">MOCK</span>}
        <UserMenu />
      </header>
      <main className="main">
        <Routes>
          <Route path="/" element={<MatchesPage />} />
          <Route path="/matches/:id" element={<MatchPage />} />
          <Route path="/clips" element={<ClipsPage />} />
          <Route path="/montage" element={<MontagePage />} />
          <Route path="/feed" element={<FeedPage />} />
          <Route path="/login" element={<LoginPage />} />
          <Route path="/import" element={<ImportPage />} />
          <Route path="/players" element={<PlayersPage />} />
          <Route path="/players/:steamid" element={<PlayerPage />} />
          <Route path="/admin" element={<AdminPage />} />
          <Route path="*" element={<NotFoundPage />} />
        </Routes>
      </main>
    </div>
  );
}
