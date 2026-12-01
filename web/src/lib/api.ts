import type {
  AnalyticsKPIs,
  AuditLogPage,
  BenchmarkResultRow,
  EngineerFeedbackPayload,
  EngineerFeedbackRecord,
  HealthResponse,
  IncidentDetailResponse,
  IncidentQueueItem,
  InvestigationRunDetail,
  RemediationApprovalRecord,
  RemediationDecisionPayload,
  SSEEventType,
  SSETraceEvent,
  StartInvestigationRequest,
  StartInvestigationResponse,
} from "./types";

export const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_BASE_URL?.replace(/\/+$/, "") || "http://127.0.0.1:8000";

export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const url = `${API_BASE_URL}${path}`;
  const response = await fetch(url, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
    cache: "no-store",
  });

  if (!response.ok) {
    let detail = `Request failed with HTTP ${response.status}`;
    try {
      const errBody = (await response.json()) as { detail?: unknown };
      if (typeof errBody.detail === "string") {
        detail = errBody.detail;
      } else if (Array.isArray(errBody.detail) && errBody.detail.length > 0) {
        detail = errBody.detail
          .map((item) =>
            typeof item === "object" && item !== null && "msg" in item
              ? String((item as { msg: unknown }).msg)
              : JSON.stringify(item),
          )
          .join("; ");
      }
    } catch {
      // Fall back to default message if response is non-JSON.
    }
    throw new ApiError(response.status, detail);
  }

  return (await response.json()) as T;
}

export async function getHealth(signal?: AbortSignal): Promise<HealthResponse> {
  return apiFetch<HealthResponse>("/api/health", { signal });
}

export interface IncidentListFilters {
  status?: string;
  severity?: string;
  layer?: string;
}

export async function getIncidents(
  filters?: IncidentListFilters,
  signal?: AbortSignal,
): Promise<IncidentQueueItem[]> {
  const params = new URLSearchParams();
  if (filters?.status) params.set("status", filters.status);
  if (filters?.severity) params.set("severity", filters.severity);
  if (filters?.layer) params.set("layer", filters.layer);
  const qs = params.toString();
  return apiFetch<IncidentQueueItem[]>(`/api/incidents${qs ? `?${qs}` : ""}`, { signal });
}

export async function getIncidentDetail(
  incidentId: string,
  signal?: AbortSignal,
): Promise<IncidentDetailResponse> {
  return apiFetch<IncidentDetailResponse>(
    `/api/incidents/${encodeURIComponent(incidentId)}`,
    { signal },
  );
}

export async function startInvestigation(
  incidentId: string,
  payload?: StartInvestigationRequest,
): Promise<StartInvestigationResponse> {
  return apiFetch<StartInvestigationResponse>(
    `/api/incidents/${encodeURIComponent(incidentId)}/investigate`,
    {
      method: "POST",
      body: JSON.stringify(payload ?? {}),
    },
  );
}

export async function getInvestigationRun(
  runId: string,
  signal?: AbortSignal,
): Promise<InvestigationRunDetail> {
  return apiFetch<InvestigationRunDetail>(
    `/api/investigations/${encodeURIComponent(runId)}`,
    { signal },
  );
}

export async function submitEngineerFeedback(
  runId: string,
  payload: EngineerFeedbackPayload,
): Promise<EngineerFeedbackRecord> {
  return apiFetch<EngineerFeedbackRecord>(
    `/api/investigations/${encodeURIComponent(runId)}/feedback`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
  );
}

export async function decideRemediationAction(
  runId: string,
  actionId: string,
  payload: RemediationDecisionPayload,
): Promise<RemediationApprovalRecord> {
  return apiFetch<RemediationApprovalRecord>(
    `/api/investigations/${encodeURIComponent(runId)}/actions/${encodeURIComponent(actionId)}/decision`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
  );
}

export async function getAnalyticsKpis(signal?: AbortSignal): Promise<AnalyticsKPIs> {
  return apiFetch<AnalyticsKPIs>("/api/analytics/kpis", { signal });
}

export interface AuditLogQuery {
  incident_id?: string;
  status?: string;
  model_name?: string;
  verdict?: string;
  search?: string;
  page?: number;
  page_size?: number;
}

export async function getAuditLog(
  query?: AuditLogQuery,
  signal?: AbortSignal,
): Promise<AuditLogPage> {
  const params = new URLSearchParams();
  if (query?.incident_id) params.set("incident_id", query.incident_id);
  if (query?.status) params.set("status", query.status);
  if (query?.model_name) params.set("model_name", query.model_name);
  if (query?.verdict) params.set("verdict", query.verdict);
  if (query?.search) params.set("search", query.search);
  if (query?.page) params.set("page", String(query.page));
  if (query?.page_size) params.set("page_size", String(query.page_size));
  const qs = params.toString();
  return apiFetch<AuditLogPage>(`/api/analytics/audit${qs ? `?${qs}` : ""}`, { signal });
}

export async function getBenchmarks(signal?: AbortSignal): Promise<BenchmarkResultRow[]> {
  return apiFetch<BenchmarkResultRow[]>("/api/analytics/benchmarks", { signal });
}

const SSE_EVENT_TYPES: readonly SSEEventType[] = [
  "investigation_started",
  "tool_called",
  "tool_returned",
  "verification_checked",
  "verification_failed_retrying",
  "investigation_completed",
  "investigation_failed",
];

const TERMINAL_SSE_EVENTS: ReadonlySet<SSEEventType> = new Set([
  "investigation_completed",
  "investigation_failed",
]);

export interface InvestigationStreamHandlers {
  onEvent: (event: SSETraceEvent) => void;
  onTerminal?: (event: SSETraceEvent) => void;
  onError?: (error: Event) => void;
}

/**
 * Subscribe to `/api/investigations/{run_id}/stream` using W3C EventSource.
 * Automatically closes the connection when a terminal event arrives to prevent
 * browser auto-reconnect loops.
 */
export function subscribeToInvestigationStream(
  runId: string,
  handlers: InvestigationStreamHandlers,
): () => void {
  const url = `${API_BASE_URL}/api/investigations/${encodeURIComponent(runId)}/stream`;
  const source = new EventSource(url);
  let closed = false;

  const closeStream = () => {
    if (!closed) {
      closed = true;
      source.close();
    }
  };

  for (const eventType of SSE_EVENT_TYPES) {
    source.addEventListener(eventType, (rawEvent) => {
      if (closed) return;
      const messageEvent = rawEvent as MessageEvent<string>;
      try {
        const parsed = JSON.parse(messageEvent.data) as SSETraceEvent;
        const normalized: SSETraceEvent = {
          ...parsed,
          event_type: parsed.event_type || eventType,
        };
        handlers.onEvent(normalized);
        if (TERMINAL_SSE_EVENTS.has(normalized.event_type)) {
          closeStream();
          handlers.onTerminal?.(normalized);
        }
      } catch {
        // Ignore malformed payloads while keeping the stream healthy.
      }
    });
  }

  source.onerror = (err) => {
    if (closed) return;
    handlers.onError?.(err);
  };

  return closeStream;
}
