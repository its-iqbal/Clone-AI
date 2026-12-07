export type ConnectivityState =
  | "loading"
  | "connected"
  | "degraded"
  | "offline";

export interface LivenessResponse {
  status: string;
  app: string;
  env: string;
}

export interface DatabaseHealthResponse {
  status: string;
  database: "connected" | "disconnected" | string;
}

export interface ApiResult<T> {
  ok: boolean;
  statusCode: number | null;
  data: T | null;
  correlationId: string | null;
  errorMessage: string | null;
}

export interface SystemHealthSnapshot {
  backendState: ConnectivityState;
  databaseState: ConnectivityState;
  appName: string | null;
  appEnv: string | null;
  backendMessage: string;
  databaseMessage: string;
  correlationId: string | null;
  lastCheckedAt: string | null;
}
