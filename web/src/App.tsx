import { Link, Route, Routes } from "react-router-dom";
import { USE_MOCKS } from "./api/client";
import { UserMenu } from "./components/UserMenu";
import ClipsPage from "./pages/ClipsPage";
import LoginPage from "./pages/LoginPage";
import MatchesPage from "./pages/MatchesPage";
import MatchPage from "./pages/MatchPage";
import NotFoundPage from "./pages/NotFoundPage";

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
        </nav>
        {USE_MOCKS && <span className="mock-badge" title="VITE_USE_MOCKS=1">MOCK</span>}
        <UserMenu />
      </header>
      <main className="main">
        <Routes>
          <Route path="/" element={<MatchesPage />} />
          <Route path="/matches/:id" element={<MatchPage />} />
          <Route path="/clips" element={<ClipsPage />} />
          <Route path="/login" element={<LoginPage />} />
          <Route path="*" element={<NotFoundPage />} />
        </Routes>
      </main>
    </div>
  );
}
