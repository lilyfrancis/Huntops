// Mirrors backend/app/schemas/*.py and app/models/enums.py exactly.
// Keep these in sync by hand — there's no shared schema generation yet.

export type UserRole = "job_seeker" | "employer" | "admin";
export type SubscriptionTier = "free" | "pro" | "elite";
export type JobStatus = "pending" | "active" | "rejected" | "closed";
export type JobType = "full_time" | "part_time" | "contract" | "internship";
export type ExperienceLevel = "entry" | "mid" | "senior" | "lead" | "executive";
export type ApplicationStatus = "pending" | "reviewed" | "interviewing" | "offered" | "rejected" | "withdrawn";
/** How far JobQuick AI has got filing it. Separate from ApplicationStatus,
 *  which is what the employer has done. */
export type ConciergeStatus = "queued" | "submitted" | "blocked";
export type OutreachStatus = "sent" | "draft_no_contact" | "failed";
export type JobLane =
  | "engineering"
  | "product"
  | "design"
  | "gtm"
  | "revops"
  | "marketing"
  | "sales"
  | "automation"
  | "operations"
  | "leadership"
  | "customer_success"
  | "finance"
  | "hr"
  | "other";

export interface User {
  id: string;
  email: string;
  full_name: string;
  role: UserRole;
  company_name: string | null;
  home_market: string | null;
  positioning_statement: string | null;
  whatsapp_number: string | null;
  subscription_tier: SubscriptionTier;
  ai_credits: number;
  /** When these credits stop being usable. Null on a balance that does not
   *  expire: accounts credited before expiry existed. */
  credits_expire_at?: string | null;
  /** Exempt from charging: the wallet says "Unlimited" rather than showing a
      number that never moves. */
  unlimited_credits?: boolean;
  is_approved: boolean;
  /** True when this account is excluded from the signup counts. */
  is_test?: boolean;
  created_at: string;
}

export interface TokenPair {
  access_token: string;
  refresh_token: string;
  token_type: string;
  user: User;
}

export interface Job {
  id: string;
  employer_id: string | null;
  employer_name: string | null;
  company_name: string | null;
  title: string;
  description: string;
  requirements: string[];
  location: string;
  salary_range: string | null;
  job_type: JobType;
  experience_level: ExperienceLevel;
  status: JobStatus;
  rejection_reason: string | null;
  is_featured: boolean;
  application_count: number;
  source: string;
  source_url: string | null;
  /** Where to apply, when we have found it. */
  apply_url?: string | null;
  lane: JobLane | null;
  is_remote: boolean;
  restricted_to: string | null;
  market: string | null;
  ghost_score: number | null;
  ghost_flags: string[];
  /** Redacted for this viewer. The hiding already happened server-side —
   *  this only tells the UI to offer the way out. */
  locked: boolean;
  ghost_band: GhostBand;
  created_at: string;
}

export type GhostBand = "unchecked" | "clean" | "caution" | "likely_ghost";

export interface Application {
  id: string;
  job_id: string;
  candidate_id: string;
  candidate_name: string;
  candidate_email: string;
  cover_letter: string | null;
  tailored_bullets: string[];
  status: ApplicationStatus;
  is_concierge: boolean;
  concierge_status: ConciergeStatus | null;
  concierge_note: string | null;
  filed_via: FilingChannel | null;
  submitted_at: string | null;
  ai_match_score: number | null;
  created_at: string;
}

export interface JobMatch {
  job: Job;
  fit_score: number;
  skills_score: number;
  experience_score: number;
  geo_score: number;
  geo_boost_applied: boolean;
  reason: string | null;
}

export interface Resume {
  id: string;
  /** What the owner calls it — "Engineering", "Sales". */
  label: string;
  /** The job families this CV is used for, as JobLane values. A job whose
      lane is listed here is scored, tailored and pitched from this CV. */
  lanes: string[];
  /** The fallback, for a job whose family no CV claims. Exactly one per user. */
  is_primary: boolean;
  file_name: string | null;
  parsed_skills: string[];
  experience_years: number | null;
  education: string | null;
  summary: string | null;
  achievements: string[];
  created_at: string;
  updated_at: string;
  /** \"parsed\" | \"pending\" | \"failed\" — whether the model has read it yet. */
  parse_status: string;
}

export interface Outreach {
  id: string;
  job_id: string;
  email_subject: string | null;
  email_body: string | null;
  linkedin_msg: string | null;
  cv_bullets: string[];
  status: OutreachStatus;
  /** Where it will go. null when Apollo found nobody — the user supplies one. */
  recipient_email: string | null;
  /** The address it actually went to, once sent. */
  sent_to_email: string | null;
  sent_at: string | null;
  created_at: string;
}

export interface GmailStatus {
  /* Whether the feature is offered at all. Separate from `connected` so the UI
     can explain an absent feature rather than render a button that 404s. */
  available: boolean;
  connected: boolean;
  connected_at: string | null;
}

/* One job as it appears in a user's own feed: the listing, how it scored for
   them, and whether they already acted on it — all in one payload, so an
   Apply button can never reappear on a job that was just applied to. */
export interface FeedItem {
  job: Job;
  fit_score: number | null;
  fit_reason: string | null;
  applied: boolean;
  /** How far we have got with filing it, for the ones a person files by hand.
      Null for an internal listing, which really is submitted on apply. */
  concierge_status?: ConciergeStatus | null;
  outreach_sent: boolean;
  can_apply_directly: boolean;
}

export type JobSource = "alerts" | "boards";

export type WorkMode = "remote" | "hybrid" | "onsite";

export interface Preferences {
  target_markets: string[];
  locations: string[];
  lanes: JobLane[];
  job_types: JobType[];
  remote_only: boolean;
  digest_channel: "email" | "whatsapp" | "both" | "none";
  /* Where this person may apply from — not where the listing came from.
     Picking Nigeria admits a remote role anywhere that hasn't shut Nigerians
     out, and rejects a US-only one however remote it is. `target_markets`
     above is the other question: which alert mailbox a job arrived through. */
  eligibility: string[];
  work_modes: WorkMode[];
  /* entry | mid | senior | lead | executive. Its own filter rather than
     something to read off a title keyword: "engineer" matches both "Engineer"
     and "Senior Engineer", which are the same role at two levels. */
  experience_levels: ExperienceLevel[];
  /* "alerts" | "boards". Which supply pipeline to draw from. The global
     boards are remote-first and hire mostly out of the US and Europe; the
     alert mailboxes carry one country's Indeed, LinkedIn and Jobberman mail.
     Empty means both. */
  sources: JobSource[];
  /* The exact role in the user's own words. Lanes are broad on purpose —
     `engineering` covers QA and SRE — so this is how somebody says "React
     developer" and means it. */
  title_keywords: string[];
  /* Both or neither: a number without a currency can't be compared to a
     listing, and guessing would be worse than not filtering. */
  salary_min_annual: number | null;
  salary_currency: string | null;
  posted_within_days: number | null;
  autopilot_apply_enabled: boolean;
  autopilot_apply_threshold: number;
  autopilot_outreach_enabled: boolean;
  autopilot_outreach_threshold: number;
  autopilot_daily_cap: number;
  onboarded_at: string | null;
}

export type PreferencesUpdate = Partial<Omit<Preferences, "onboarded_at">>;

/* Markets come from the mailboxes that actually exist, so the picker can
   never offer a country with no supply behind it. */
export interface PreferenceOptions {
  markets: string[];
  lanes: JobLane[];
  job_types: JobType[];
  /* Eligibility is a fact about the person, not about our stock, so this is a
     curated list rather than a query against supply. */
  eligibility: string[];
  work_modes: WorkMode[];
  experience_levels: ExperienceLevel[];
  sources: JobSource[];
  recency_choices: number[];
}

export type AutopilotActionKind = "apply" | "outreach";
export type AutopilotActionStatus = "done" | "skipped" | "failed";

export interface AutopilotAction {
  id: string;
  job_id: string;
  action: AutopilotActionKind;
  status: AutopilotActionStatus;
  detail: string | null;
  fit_score: number | null;
  created_at: string;
}

export interface AutopilotRunSummary {
  applied: number;
  outreach: number;
  skipped: number;
  failed: number;
  capped: boolean;
}

export interface AlertMailbox {
  id: string;
  email_address: string;
  label: string;
  market: string;
  lanes: JobLane[];
  imap_host: string;
  imap_port: number;
  imap_username: string;
  imap_use_ssl: boolean;
  imap_folder: string;
  is_active: boolean;
  created_at: string;
  last_synced_at: string | null;
  last_error: string | null;
  /* Derived server-side from the sync-run history, never stored. */
  jobs_ingested: number;
  last_run_fetched: number;
  last_run_inserted: number;
  last_run_status: "success" | "error" | null;
  /* No password field, deliberately — the API has no read path for it. */
}

export interface IntegrationStatus {
  name: string;
  configured: boolean;
  /** null when nothing is configured — untested, not failing. */
  ok: boolean | null;
  detail: string;
}

export interface AlertSender {
  id: string;
  domain: string;
  note: string | null;
  created_at: string;
}

export interface MailboxTestResult {
  ok: boolean;
  detail: string;
}

export interface MailboxSyncResult {
  mailbox: string;
  market: string;
  status: string;
  fetched: number;
  extracted: number;
  inserted: number;
  error: string | null;
}

export interface DigestEntry {
  job_id: string;
  title: string;
  company_name: string | null;
  location: string;
  fit_score: number;
  geo_boost_applied: boolean;
  source_url: string | null;
}

export interface DigestPreview {
  subject: string;
  body: string;
  entries: DigestEntry[];
}

export interface IngestionRun {
  id: string;
  source: string;
  status: string;
  fetched_count: number;
  inserted_count: number;
  error: string | null;
  started_at: string;
  finished_at: string | null;
}

export interface EmailSyncRun {
  id: string;
  mailbox_id: string | null;
  mailbox: string | null;
  user_id: string | null;
  status: string;
  fetched_count: number;
  extracted_count: number;
  inserted_count: number;
  error: string | null;
  started_at: string;
  finished_at: string | null;
}

export interface AdminAnalytics {
  users: { total: number; job_seekers: number; employers: number; pro: number; elite: number };
  jobs: { total: number; active: number; featured: number; aggregated: number };
  applications: { total: number };
  outreach: { total: number; sent: number; success_rate: number | null };
  ingestion_health: { recent_runs_checked: number; success_rate: number | null };
  revenue: { monthly_recurring_estimate: number; currency: string; pro_subs: number; elite_subs: number };
  growth: SignupGrowth;
}

/** Signups and the ads that produced them. Job seekers only, with accounts
    flagged as tests or matching a test email pattern left out. */
export interface SignupGrowth {
  signups: { today: number; last_7_days: number; total: number };
  /** Landings, counted first-party — one per browser session, so this is
      visits rather than page views. */
  visits: { today: number; last_7_days: number; total: number };
  /** Distinct browsers across all time: forty visits from one person is an
      ad that found nobody, and the visit count alone cannot say which. */
  visitors: number;
  /** How many days "last_7_days" covers, including today. */
  window_days: number;
  /** The zone whose midnight starts "today" — a Lagos business reading a UTC
      day boundary sees an overnight campaign's signups land on the wrong
      side of it. */
  timezone: string;
  by_source: SourceBreakdown[];
}

export interface SourceBreakdown {
  /* Null across all four means the visitor arrived with no campaign in the
     URL: typed in, a bookmark, or a link that dropped the parameters. */
  source: string | null;
  medium: string | null;
  campaign: string | null;
  content: string | null;
  visits: number;
  visitors: number;
  signups: number;
  /** Signups from this ad who have since sent at least one application. */
  first_applications: number;
  /** Signups from this ad who have since paid for a plan. */
  paid_upgrades: number;
}

export interface Plan {
  tier: SubscriptionTier;
  price: number;
  currency: string;
  /* False when no Paystack plan code is configured for the tier — buying it
     would only ever return a 400, so don't offer the button. */
  available: boolean;
  credits: number;
  /** False when buying this grants a fixed stretch of days that then runs
   *  out, rather than a subscription that renews by itself. */
  renews: boolean;
  pass_days: number;
}

/** The state of a user's WhatsApp, which has four cases the UI must tell
    apart: not set up by the operator, no number saved, a number saved but
    never opted in (nothing will arrive, silently), and working. */
export interface WhatsAppConnection {
  configured: boolean;
  business_number: string | null;
  opt_in_url: string | null;
  number_on_file: string | null;
  opted_in: boolean;
  opted_in_at: string | null;
}

/** What one of each chargeable action costs, served so the pricing page's
    arithmetic cannot drift from what the backend actually charges. */
export interface CreditCosts {
  unlock: number;
  tailor: number;
  concierge: number;
  /** How long a credit stays usable, in days. Zero means they do not
   *  expire. */
  validity_days: number;
  /** The longer window, for the larger packs. */
  validity_days_large: number;
}

export interface SubscriptionStatus {
  tier: SubscriptionTier;
  /* False for a free user, and also for a paid one who cancelled but whose
     paid period hasn't ended — there is nothing left to manage in that state. */
  has_subscription: boolean;
  currency: string;
  /** When a one-off pass runs out. Null on a free account and on a real
   *  subscription, neither of which ends on a date known in advance. */
  tier_expires_at: string | null;
  plans: Plan[];
}

/** FastAPI answers with a plain string for errors we raise ourselves, and
 *  an array of per-field objects for request validation (422). Typing it as
 *  only the string meant the array reached `new Error(...)` and every
 *  validation failure in the app read "[object Object]". */
export interface CreditPack {
  code: string;
  credits: number;
  price: number;
  currency: string;
  /** This pack's own window, in days. Zero means it does not expire. */
  validity_days: number;
}

export interface ConciergeAllowance {
  /** null = unlimited (Elite). */
  remaining: number | null;
  allowance: number;
  credit_cost: number;
  unlock_credit_cost: number;
  credits: number;
}

/** How a concierge application was actually submitted. Recorded so the
 *  question "is this worth automating" has an answer drawn from the real
 *  queue rather than a guess. */
export type FilingChannel =
  | "email"
  | "ats_form"
  | "portal_login"
  | "job_board"
  | "direct_outreach"
  | "other";

export interface ConciergeQueueItem {
  id: string;
  created_at: string;
  concierge_status: ConciergeStatus | null;
  concierge_note: string | null;
  submitted_at: string | null;
  filed_via: FilingChannel | null;
  /** Who is holding this row, if anyone — a name, because the point of
   *  showing it is that a colleague reads it and moves to another row. */
  claimed_by: string | null;
  claimed_by_me: boolean;
  /** The CV, which the queue did not hand over at all. */
  /** The employer's application, when it has been found. */
  apply_url: string | null;
  cv_file_name: string | null;
  has_cv_file: boolean;
  cv_text: string | null;
  candidate_id: string;
  candidate_name: string;
  candidate_email: string;
  concierge_email: string | null;
  suggested_concierge_email: string;
  job_id: string;
  job_title: string;
  company_name: string | null;
  job_location: string;
  source: string;
  source_url: string | null;
  cover_letter: string | null;
  tailored_bullets: string[];
}

export interface ApplicationDraft {
  id: string;
  job_id: string;
  cover_letter: string;
  bullets: string[];
  /** Whether the user has changed it. Regenerating over their own writing
   *  is refused, so the UI has to know. */
  edited: boolean;
  created_at: string;
  updated_at: string;
}

export interface MatchRun {
  matches: JobMatch[];
  /** Jobs that passed the user's filters and were sent for scoring. */
  candidates_scored: number;
  /** The score they had to clear. */
  threshold: number;
  /** Every stored match above the bar, not just this page of them. */
  total: number;
  /** Jobs matching the user's filters that have never been scored. */
  unscored_remaining: number;
  /** Scored, and did not clear the bar. */
  below_threshold: number;
  /** Why nothing new was scored, when that is the reason. Null when it ran. */
  scoring_error: string | null;
  /** These scores came from keyword overlap, not the model. */
  scored_locally: boolean;
}

export interface ApiValidationItem {
  loc?: (string | number)[];
  msg?: string;
}

export interface ApiErrorBody {
  detail?: string | ApiValidationItem[];
}

export type InterviewStatus = "in_progress" | "completed";

export interface InterviewTurn {
  id: string;
  position: number;
  question: string;
  answer: string | null;
  score: number | null;
  strengths: string[];
  improvements: string[];
  model_answer: string | null;
  answered_at: string | null;
}

export interface InterviewSession {
  id: string;
  job_id: string | null;
  role_title: string;
  company_name: string | null;
  status: InterviewStatus;
  average_score: number | null;
  summary: string | null;
  next_steps: string[];
  created_at: string;
  completed_at: string | null;
  turns: InterviewTurn[];
}

export interface InterviewSessionSummary {
  id: string;
  role_title: string;
  company_name: string | null;
  status: InterviewStatus;
  average_score: number | null;
  created_at: string;
  completed_at: string | null;
}

export interface FunnelStage {
  stage: string;
  label: string;
  count: number;
}

export interface HuntStats {
  funnel: FunnelStage[];
  totals: {
    matches_scored: number;
    applications: number;
    outreach_sent: number;
    interviews_completed: number;
  };
  streak: {
    current_days: number;
    longest_days: number;
    active_days_in_window: number;
    window_days: number;
  };
  conversion: {
    applied_to_interviewing: number | null;
    applied_to_offered: number | null;
  };
  activity: { date: string; active: boolean }[];
}

export interface SalaryBenchmark {
  currency: string;
  sample_size: number;
  lookback_days: number;
  p25: number;
  median: number;
  p75: number;
  lane: string | null;
  experience_level: string | null;
  cohort: string;
}

export interface NegotiationReview {
  id: string;
  role_title: string;
  company_name: string | null;
  location: string;
  currency: string;
  base_salary: number;
  equity: string | null;
  other_terms: string | null;
  has_competing_offer: boolean;
  verdict: string;
  confidence: "high" | "medium" | "low";
  levers: { lever: string; rationale: string }[];
  counter_script: string;
  if_they_say_no: string;
  watch_outs: string[];
  /** Null means no benchmark existed — the advice is tactics-only. */
  benchmark: SalaryBenchmark | null;
  created_at: string;
}

export interface CurrencyCoverage {
  currency: string;
  listings: number;
}

/* Where the live pool actually came from.
   "It is not pulling from my alerts" is not answerable from the sync runs
   alone: a run reports what it read, not what survived into the pool, and a
   mailbox that reads forty messages and recognises none of them still
   reports success. */
export interface SupplyCount {
  name: string;
  active: number;
}

export interface SupplyBreakdown {
  by_source: SupplyCount[];
  by_market: SupplyCount[];
  totals: { active: number; from_alert_mailboxes: number; from_job_boards: number };
  eligibility: { restricted: number; remote_unrestricted: number; no_geography: number };
  mailboxes: { configured: number; active: number };
}

/* A batch load from a spreadsheet. Rejected rows carry their line number:
   "imported 340 of 500" with no detail leaves somebody diffing two
   spreadsheets by hand. */
export interface JobImportResult {
  created: number;
  duplicates: number;
  rejected: number;
  rejected_rows: { row: number; reason: string }[];
}


/** A user as the admin list serves them: the account plus what they bought. */
export interface AdminUser extends User {
  purchases: number;
  /** Formatted for reading. Null when nothing they bought was priced. */
  spend: string | null;
  /** Minor units, for sorting — "NGN 1,000.00" sorts before "NGN 900.00". */
  spend_minor: number;
  last_item: string | null;
  last_purchase_at: string | null;
}

export interface PurchaseLine {
  item: string;
  currency: string | null;
  purchases: number;
  buyers: number;
  revenue_minor: number;
  revenue: string | null;
  credits_granted: number;
}

export interface PurchaseReport {
  items: PurchaseLine[];
  paying_users: number;
  totals: { currency: string; revenue_minor: number; revenue: string }[];
  /** Sales made before the item and amount were recorded. */
  unpriced_purchases: number;
  /** The range these figures cover. Null days means every sale ever. */
  days: number | null;
  since: string | null;
  timezone: string;
}
