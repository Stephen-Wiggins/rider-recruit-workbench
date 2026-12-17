export interface StaffProfile {
  user_id: string;
  username: string;
  name: string;
  employee_no: string;
  role: string;
}

export interface LoginResponse {
  access_token: string;
  token_type: "bearer";
  user: StaffProfile;
}

export interface QualificationCheck {
  item: string;
  mark: "✓" | "!";
  detail: string;
}

export interface FieldAuditOut {
  id: string;
  candidate_id: string;
  field_name: string;
  old_value: string | null;
  new_value: string | null;
  reason: string | null;
  operator_id: string;
  operator_name: string;
  created_at: string;
}

export interface BookingOut {
  id: string;
  candidate_id: string;
  candidate_name_masked: string;
  candidate_phone_masked: string;
  station_id: string;
  station_name: string;
  slot_start: string;
  status: "booked" | "cancelled" | "done" | "no_show";
  notes: string | null;
  created_by: string;
  created_at: string;
  updated_at: string;
}

export interface CandidateOut {
  id: string;
  name_token: string;
  phone_token: string;
  name_masked: string;
  phone_masked: string;
  birth_ym: string | null;
  area_text: string | null;
  job_type: "fulltime" | "parttime" | "undecided";
  has_ebike: boolean | null;
  start_text: string | null;
  experience_text: string | null;
  health_cert: "none" | "holding" | "processing" | "unknown";
  source_channel: string;
  station_id: string | null;
  station_name: string | null;
  status: "new" | "collecting" | "complete" | "booked" | "interviewed" | "hired" | "rejected" | "handoff";
  consent_version: string;
  consent_at: string | null;
  retention_until: string | null;
  created_at: string;
  updated_at: string;
  assigned_recruiter_id: string;
  assigned_recruiter_name: string;
  assignment_rule: string;
  intent_score: number;
  dialog_summary: string;
  rejected_reason: string | null;
  handoff_note: string | null;
}

export interface CandidateDetailOut extends CandidateOut {
  qualification_checks: QualificationCheck[];
  field_audits: FieldAuditOut[];
  bookings: BookingOut[];
}

export interface StationOut {
  id: string;
  name: string;
  district: string;
  address: string;
  lat: number;
  lng: number;
  open_quota: number;
  total_quota: number;
  owner_recruiter_id: string;
  available_slots: string[];
}

export interface StationRecommendationOut extends StationOut {
  distance_km: number;
}

export interface LeadImportSummary {
  rule_mode: string;
  total_rows: number;
  imported_count: number;
  duplicate_count: number;
  invalid_count: number;
  assigned_breakdown: Record<string, number>;
  imported_ids: string[];
  errors: string[];
}

export interface DetokenizeResult {
  token: string;
  value: string;
  masked: string;
  audit_id: string;
  display_once_warning: string;
}

export interface OutboxEventOut {
  id: string;
  event_type: string;
  aggregate_type: string;
  aggregate_id: string;
  idempotency_key: string;
  payload: Record<string, unknown>;
  status: string;
  attempts: number;
  max_attempts: number;
  last_error: string | null;
  delivered_at: string | null;
  created_at: string;
}

export interface WebhookDeliveryOut {
  id: string;
  event_id: string;
  subscription_id: string;
  attempt_no: number;
  idempotency_key: string;
  signature: string;
  http_status: number | null;
  response_body: string | null;
  succeeded: boolean;
  created_at: string;
}

const TOKEN_KEY = "workbench_jwt_token";
const USER_KEY = "workbench_staff_user";

export function getSavedToken(): string | null {
  return sessionStorage.getItem(TOKEN_KEY);
}

export function getSavedUser(): StaffProfile | null {
  const raw = sessionStorage.getItem(USER_KEY);
  if (!raw) return null;
  try {
    return JSON.parse(raw) as StaffProfile;
  } catch {
    return null;
  }
}

export function saveSession(resp: LoginResponse): void {
  sessionStorage.setItem(TOKEN_KEY, resp.access_token);
  sessionStorage.setItem(USER_KEY, JSON.stringify(resp.user));
}

export function clearSession(): void {
  sessionStorage.removeItem(TOKEN_KEY);
  sessionStorage.removeItem(USER_KEY);
}

export class ApiError extends Error {
  code: string;
  status: number;
  constructor(status: number, code: string, message: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

async function req<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers || {});
  const token = getSavedToken();
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  if (!(init.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const resp = await fetch(path, { ...init, headers });
  const text = await resp.text();
  const data = text ? JSON.parse(text) : null;
  if (!resp.ok) {
    const code = data?.code || `HTTP_${resp.status}`;
    const msg = data?.message || resp.statusText || "请求失败";
    throw new ApiError(resp.status, code, msg);
  }
  return data as T;
}

export const api = {
  login: (username: string, password: string) =>
    req<LoginResponse>("/api/v1/auth/login", {
      method: "POST",
      body: JSON.stringify({ username, password }),
    }),
  listCandidates: (params: Record<string, string | number | boolean | undefined>) => {
    const qs = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== "" && v !== false) qs.set(k, String(v));
    });
    return req<{ total: number; items: CandidateOut[] }>(`/api/v1/candidates?${qs.toString()}`);
  },
  getCandidate: (id: string) => req<CandidateDetailOut>(`/api/v1/candidates/${id}`),
  patchCandidate: (id: string, body: Record<string, unknown>) =>
    req<CandidateDetailOut>(`/api/v1/candidates/${id}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  changeStatus: (id: string, target_status: string, reason?: string) =>
    req<CandidateOut>(`/api/v1/candidates/${id}/status`, {
      method: "POST",
      body: JSON.stringify({ target_status, reason }),
    }),
  detokenizePhone: (token: string, reason: string) =>
    req<DetokenizeResult>("/api/v1/vault/detokenize", {
      method: "POST",
      body: JSON.stringify({ token, reason }),
    }),
  listStations: () => req<StationOut[]>("/api/v1/stations"),
  recommendStations: (lat: number, lng: number, area?: string) => {
    const qs = new URLSearchParams({ lat: String(lat), lng: String(lng), limit: "10" });
    if (area) qs.set("area", area);
    return req<StationRecommendationOut[]>(`/api/v1/stations/recommend?${qs.toString()}`);
  },
  patchStationQuota: (stationId: string, open_quota: number) =>
    req<StationOut>(`/api/v1/stations/${stationId}/quota`, {
      method: "PATCH",
      body: JSON.stringify({ open_quota }),
    }),
  listBookings: (params?: { station_id?: string; status?: string }) => {
    const qs = new URLSearchParams();
    if (params?.station_id) qs.set("station_id", params.station_id);
    if (params?.status) qs.set("status", params.status);
    return req<BookingOut[]>(`/api/v1/bookings?${qs.toString()}`);
  },
  createBooking: (candidate_id: string, station_id: string, slot_start: string, notes?: string) =>
    req<BookingOut>("/api/v1/bookings", {
      method: "POST",
      body: JSON.stringify({ candidate_id, station_id, slot_start, notes }),
    }),
  rescheduleBooking: (bookingId: string, slot_start: string, station_id?: string) =>
    req<BookingOut>(`/api/v1/bookings/${bookingId}/reschedule`, {
      method: "PATCH",
      body: JSON.stringify({ slot_start, station_id }),
    }),
  cancelBooking: (bookingId: string, reason?: string) => {
    const qs = reason ? `?reason=${encodeURIComponent(reason)}` : "";
    return req<BookingOut>(`/api/v1/bookings/${bookingId}/cancel${qs}`, { method: "POST" });
  },
  patchBookingStatus: (bookingId: string, status: "done" | "no_show") =>
    req<BookingOut>(`/api/v1/bookings/${bookingId}/status`, {
      method: "PATCH",
      body: JSON.stringify({ status }),
    }),
  importLeadsFile: (file: File, ruleMode: string) => {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("rule_mode", ruleMode);
    return req<LeadImportSummary>("/api/v1/leads/import", { method: "POST", body: fd });
  },
  importLeadsJson: (rule_mode: string, leads: Record<string, unknown>[]) =>
    req<LeadImportSummary>("/api/v1/leads/import/json", {
      method: "POST",
      body: JSON.stringify({ rule_mode, leads }),
    }),
  listOutbox: () => req<OutboxEventOut[]>("/api/v1/outbox/events?limit=50"),
  dispatchOutbox: () => req<Record<string, number>>("/api/v1/outbox/dispatch?ignore_schedule=true", { method: "POST" }),
  listDeliveries: () => req<WebhookDeliveryOut[]>("/api/v1/webhooks/deliveries?limit=50"),
};
