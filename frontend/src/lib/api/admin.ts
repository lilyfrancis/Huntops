import { api } from "../api-client";
import type {
  AdminUser,
  Application,
  ApplicationStatus,
  ConciergeQueueItem,
  ConciergeStatus,
  FilingChannel,
  PurchaseReport,
  AdminAnalytics,
  AlertMailbox,
  AlertSender,
  IntegrationStatus,
  EmailSyncRun,
  IngestionRun,
  Job,
  JobLane,
  MailboxSyncResult,
  MailboxTestResult,
  JobImportResult,
  SupplyBreakdown,
  User,
} from "../types";

export interface MailboxUpsertPayload {
  email_address: string;
  market: string;
  imap_host: string;
  imap_port?: number;
  imap_username?: string;
  /* Omit on edit to keep the stored one — the API never returns it, so a form
     cannot round-trip it. */
  imap_password?: string;
  imap_use_ssl?: boolean;
  imap_folder?: string;
  label?: string;
  lanes?: JobLane[];
}

export interface MailboxUpdatePayload {
  label?: string;
  market?: string;
  lanes?: JobLane[];
  is_active?: boolean;
}

export interface AdminUserQuery {
  skip?: number;
  limit?: number;
  plan?: string;
  role?: string;
  paid?: boolean;
  q?: string;
  sort?: "newest" | "oldest" | "spend" | "credits" | "name";
  days?: number;
  /** Which date the period means. They are different questions. */
  dated_by?: "joined" | "bought";
}

export const adminApi = {
  conciergeQueue: (status: ConciergeStatus | "all" = "queued") =>
    api.get<ConciergeQueueItem[]>(
      `/api/admin/concierge${status === "all" ? "?status=" : `?status=${status}`}`
    ),
  claimConcierge: (id: string) =>
    api.post<Application>(`/api/admin/concierge/${id}/claim`, {}),
  releaseConcierge: (id: string) =>
    api.post<Application>(`/api/admin/concierge/${id}/release`, {}),
  markConcierge: (
    id: string,
    payload: {
      concierge_status: ConciergeStatus;
      note?: string;
      concierge_email?: string;
      filed_via?: FilingChannel;
    }
  ) => api.patch<Application>(`/api/admin/concierge/${id}`, payload),
  setConciergeEmployerStatus: (id: string, payload: { status: ApplicationStatus; note?: string }) =>
    api.patch<Application>(`/api/admin/concierge/${id}/status`, payload),

  users: (params: AdminUserQuery = {}) => {
    const q = new URLSearchParams({
      skip: String(params.skip ?? 0),
      limit: String(params.limit ?? 50),
      sort: params.sort ?? "newest",
    });
    /* Only sent when set: `paid` is a tri-state — paid, never paid, and
       "do not filter" — and false is a real choice, so a plain truthiness
       check would drop it. */
    if (params.plan) q.set("plan", params.plan);
    if (params.role) q.set("role", params.role);
    if (params.q) q.set("q", params.q);
    if (params.paid !== undefined) q.set("paid", String(params.paid));
    if (params.days) {
      q.set("days", String(params.days));
      q.set("dated_by", params.dated_by ?? "joined");
    }
    return api.get<AdminUser[]>(`/api/admin/users?${q.toString()}`);
  },
  /* days omitted means every sale ever; the server counts back inclusive
     of today, in the reporting timezone, so a range here spans the same
     days as the signup tiles. */
  /* Put right a payment that never reached us. The Paystack reference is
     required: the grant is keyed on it, so a webhook still being retried
     finds this and stops rather than paying out twice. */
  grantPlan: (
    userId: string,
    body: { tier: string; reference: string; days?: number; amount?: number; currency?: string },
  ) => api.post<User>(`/api/admin/users/${userId}/grant`, body),
  purchases: (days?: number) =>
    api.get<PurchaseReport>(`/api/admin/purchases${days ? `?days=${days}` : ""}`),
  approveUser: (userId: string) => api.put<User>(`/api/admin/users/${userId}/approve`),
  suspendUser: (userId: string) => api.put<User>(`/api/admin/users/${userId}/suspend`),
  /* Mark an account as ours, so the signup counts skip it. The email
     patterns catch the obvious ones; this is for a test account made from
     an ordinary address, which no pattern can tell from a customer. */
  setTestAccount: (userId: string, isTest: boolean) =>
    api.put<User>(`/api/admin/users/${userId}/test-account?is_test=${isTest}`),

  pendingJobs: () => api.get<Job[]>("/api/admin/jobs/pending"),
  approveJob: (jobId: string) => api.put<Job>(`/api/admin/jobs/${jobId}/approve`),
  rejectJob: (jobId: string, reason: string) => api.put<Job>(`/api/admin/jobs/${jobId}/reject`, { reason }),

  triggerAggregation: () => api.post<Record<string, { fetched: number; inserted: number; status: string }>>(
    "/api/admin/jobs/aggregate"
  ),
  rescanGhosts: () =>
    api.post<{ scanned: number; clean: number; caution: number; likely_ghost: number }>(
      "/api/admin/jobs/rescan-ghosts"
    ),
  aggregationRuns: () => api.get<IngestionRun[]>("/api/admin/jobs/aggregation-runs"),
  emailSyncRuns: () => api.get<EmailSyncRun[]>("/api/admin/email-sync-runs"),
  analytics: () => api.get<AdminAnalytics>("/api/admin/analytics"),
  supply: () => api.get<SupplyBreakdown>("/api/admin/supply"),
  importJobs: (file: File, market?: string) => {
    const form = new FormData();
    form.append("file", file);
    if (market) form.append("market", market);
    return api.post<JobImportResult>("/api/admin/jobs/import", form);
  },

  mailboxes: () => api.get<AlertMailbox[]>("/api/admin/mailboxes"),
  upsertMailbox: (payload: MailboxUpsertPayload) => api.put<AlertMailbox>("/api/admin/mailboxes", payload),
  testMailbox: (id: string) => api.post<MailboxTestResult>(`/api/admin/mailboxes/${id}/test`),
  updateMailbox: (id: string, payload: MailboxUpdatePayload) =>
    api.patch<AlertMailbox>(`/api/admin/mailboxes/${id}`, payload),
  deleteMailbox: (id: string) => api.delete<void>(`/api/admin/mailboxes/${id}`),
  syncMailbox: (id: string) => api.post<MailboxSyncResult>(`/api/admin/mailboxes/${id}/sync`),
  syncAllMailboxes: () => api.post<MailboxSyncResult[]>("/api/admin/mailboxes/sync"),

  integrations: () => api.get<IntegrationStatus[]>("/api/admin/integrations"),
  testIntegration: (name: string) => api.post<IntegrationStatus>(`/api/admin/integrations/${name}/test`),

  alertSenders: () => api.get<AlertSender[]>("/api/admin/alert-senders"),
  addAlertSender: (domain: string, note?: string) =>
    api.post<AlertSender>("/api/admin/alert-senders", { domain, note }),
  deleteAlertSender: (id: string) => api.delete<void>(`/api/admin/alert-senders/${id}`),
};
