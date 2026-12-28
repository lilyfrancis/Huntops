import { api } from "../api-client";
import type { Application, ApplicationDraft, ApplicationStatus, ConciergeAllowance } from "../types";

export const applicationsApi = {
  apply: (jobId: string, coverLetter?: string, bullets?: string[]) =>
    api.post<Application>("/api/applications", {
      job_id: jobId,
      cover_letter: coverLetter,
      tailored_bullets: bullets ?? [],
    }),
  /* Record that the user applied on the employer's own site. Free: nothing
     happens on our side, and without it a free account has no ending —
     it unlocks a listing, goes to the employer, applies, and the product
     never hears about it. */
  markApplied: (jobId: string) =>
    api.post<Application>("/api/applications", {
      job_id: jobId,
      tailored_bullets: [],
      is_concierge: false,
    }),
  // POST because the first call spends credits and creates a row; later
  // calls return the cached draft and cost nothing.
  draft: (jobId: string, regenerate = false) =>
    api.post<ApplicationDraft>(`/api/applications/draft/${jobId}?regenerate=${regenerate}`, {}),
  saveDraft: (jobId: string, coverLetter: string, bullets: string[]) =>
    api.put<ApplicationDraft>(`/api/applications/draft/${jobId}`, {
      cover_letter: coverLetter,
      bullets,
    }),
  mine: () => api.get<Application[]>("/api/applications/mine"),
  conciergeAllowance: () =>
    api.get<ConciergeAllowance>("/api/applications/concierge/allowance"),
  forJob: (jobId: string) => api.get<Application[]>(`/api/applications/job/${jobId}`),
  updateStatus: (applicationId: string, status: ApplicationStatus) =>
    api.put<Application>(`/api/applications/${applicationId}/status`, { status }),
};
