import { Navigate, Route, Routes } from "react-router-dom";
import { ProtectedRoute } from "./components/auth/ProtectedRoute";
import { AppShell } from "./components/layout/AppShell";
import { NAV_ITEMS } from "./data/navigation";
import { useAuth } from "./hooks/useAuth";
import { useSystemHealth } from "./hooks/useSystemHealth";
import { AuditLogsPage } from "./pages/AuditLogsPage";
import { ChatPage } from "./pages/ChatPage";
import { KnowledgeBasePage } from "./pages/KnowledgeBasePage";
import { LoginPage } from "./pages/LoginPage";
import { OverviewPage } from "./pages/OverviewPage";
import { PersonalityPage } from "./pages/PersonalityPage";
import { PlaceholderPage } from "./pages/PlaceholderPage";
import { UsersPage } from "./pages/UsersPage";

export function App() {
  const { health, isRefreshing, refresh } = useSystemHealth();
  const { user, logout } = useAuth();

  const placeholderItems = NAV_ITEMS.filter(
    (item) =>
      item.id !== "overview" &&
      item.id !== "chat" &&
      item.id !== "personality" &&
      item.id !== "knowledge" &&
      item.id !== "users" &&
      item.id !== "audit"
  );

  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route
        path="/*"
        element={
          <ProtectedRoute>
            <AppShell
              health={health}
              isRefreshing={isRefreshing}
              onRefreshHealth={() => void refresh()}
              user={user}
              onLogout={() => void logout()}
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
                <Route
                  path="/personality"
                  element={
                    <ProtectedRoute allowedRoles={["OWNER", "TRUSTED"]}>
                      <PersonalityPage />
                    </ProtectedRoute>
                  }
                />
                <Route
                  path="/knowledge"
                  element={
                    <ProtectedRoute allowedRoles={["OWNER"]}>
                      <KnowledgeBasePage />
                    </ProtectedRoute>
                  }
                />
                <Route
                  path="/users"
                  element={
                    <ProtectedRoute allowedRoles={["OWNER"]}>
                      <UsersPage />
                    </ProtectedRoute>
                  }
                />
                <Route
                  path="/audit"
                  element={
                    <ProtectedRoute allowedRoles={["OWNER", "REVIEWER"]}>
                      <AuditLogsPage />
                    </ProtectedRoute>
                  }
                />
                {placeholderItems.map((item) => (
                  <Route
                    key={item.id}
                    path={item.path}
                    element={
                      <ProtectedRoute allowedRoles={item.allowedRoles}>
                        <PlaceholderPage item={item} />
                      </ProtectedRoute>
                    }
                  />
                ))}
                <Route path="*" element={<Navigate to="/" replace />} />
              </Routes>
            </AppShell>
          </ProtectedRoute>
        }
      />
    </Routes>
  );
}

export default App;
