import { useCallback, useEffect, useState } from "react";
import { apiClient } from "../services/apiClient";
import type { SystemHealthSnapshot } from "../types/api";

const INITIAL_SNAPSHOT: SystemHealthSnapshot = {
  backendState: "loading",
  databaseState: "loading",
  appName: null,
  appEnv: null,
  backendMessage: "Checking FastAPI service...",
  databaseMessage: "Checking MongoDB connectivity...",
  correlationId: null,
  lastCheckedAt: null,
};

export function useSystemHealth() {
  const [health, setHealth] = useState<SystemHealthSnapshot>(INITIAL_SNAPSHOT);
  const [isRefreshing, setIsRefreshing] = useState(false);

  const refresh = useCallback(async () => {
    setIsRefreshing(true);
    setHealth((prev) => ({
      ...prev,
      backendState: "loading",
      databaseState: "loading",
    }));

    const [livenessRes, dbRes] = await Promise.all([
      apiClient.getHealth(),
      apiClient.getDatabaseHealth(),
    ]);

    const backendConnected =
      livenessRes.ok && livenessRes.data?.status === "ok";
    const dbConnected =
      dbRes.ok && dbRes.data?.database === "connected";
    const dbDegraded =
      !dbRes.ok &&
      dbRes.statusCode === 503 &&
      dbRes.data?.database === "disconnected";

    setHealth({
      backendState: backendConnected ? "connected" : "offline",
      databaseState: dbConnected
        ? "connected"
        : dbDegraded
          ? "degraded"
          : "offline",
      appName: livenessRes.data?.app ?? null,
      appEnv: livenessRes.data?.env ?? null,
      backendMessage: backendConnected
        ? "FastAPI service is online and responding."
        : livenessRes.errorMessage ?? "Backend API is unreachable.",
      databaseMessage: dbConnected
        ? "MongoDB is connected and responding to ping."
        : dbDegraded
          ? "Backend is online, but MongoDB is currently disconnected (HTTP 503)."
          : dbRes.errorMessage ?? "Database status could not be determined.",
      correlationId: dbRes.correlationId ?? livenessRes.correlationId,
      lastCheckedAt: new Date().toLocaleTimeString(),
    });
    setIsRefreshing(false);
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  return { health, isRefreshing, refresh };
}
