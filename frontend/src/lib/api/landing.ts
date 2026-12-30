import { api } from "@/lib/api-client";
import type { Job } from "@/lib/types";

export type LandingJobs = {
  picked: Job[];
  others: Job[];
  /** Slugs that matched nothing, so the screen can say one has closed. */
  unknown: string[];
};

export type BatchApplyResult = {
  job_id: string;
  ok: boolean;
  reason: string | null;
};

export type BatchApply = {
  results: BatchApplyResult[];
  filed: number;
  credits_left: number;
};

export const landingApi = {
  /** Readable signed out: signup shows what they picked before asking. */
  jobs: (slugs: string[]) =>
    api.get<LandingJobs>(`/api/landing/jobs?slugs=${encodeURIComponent(slugs.join(","))}`, {
      skipAuth: true,
    }),
  applyAll: (jobIds: string[]) =>
    api.post<BatchApply>("/api/landing/apply-all", { job_ids: jobIds }),
};
