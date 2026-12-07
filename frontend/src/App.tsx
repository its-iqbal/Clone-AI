import { Navigate, Route, Routes } from "react-router-dom";
import { AppShell } from "./components/layout/AppShell";
import { NAV_ITEMS } from "./data/navigation";
import { useSystemHealth } from "./hooks/useSystemHealth";
import { ChatPage } from "./pages/ChatPage";
import { OverviewPage } from "./pages/OverviewPage";
import { PlaceholderPage } from "./pages/PlaceholderPage";

export function App() {
  const { health, isRefreshing, refresh } = useSystemHealth();

  const placeholderItems = NAV_ITEMS.filter(
    (item) => item.id !== "overview" && item.id !== "chat"
  );

  return (
    <AppShell
      health={health}
      isRefreshing={isRefreshing}
      onRefreshHealth={() => void refresh()}
    >
      <Routes>
        <Route
          path="/"
          element={
            <OverviewPage
              health={health}
              isRefreshing={isRefreshing}
              onRefreshHealth={() => void refresh()}
            />
          }
        />
        <Route path="/chat" element={<ChatPage health={health} />} />
        {placeholderItems.map((item) => (
          <Route
            key={item.id}
            path={item.path}
            element={<PlaceholderPage item={item} />}
          />
        ))}
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </AppShell>
  );
}

export default App;
