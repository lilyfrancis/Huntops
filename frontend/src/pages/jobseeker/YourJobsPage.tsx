import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "react-router-dom";
import { ArrowRight, Check, Lock, Sparkles } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { PageSpinner } from "@/components/ui/spinner";
import { api, ApiError } from "@/lib/api-client";
import { billingApi } from "@/lib/api/billing";
import { landingApi } from "@/lib/api/landing";
import { clearWanted, wanted as readWanted, type Wanted } from "@/lib/landing-journey";
import type { Job } from "@/lib/types";
import { toast } from "sonner";

/**
 * Where somebody lands after signing up from the remote-jobs page.
 *
 * They picked specific roles before they had an account, so this shows
 * those roles — not a feed of matches, which we have nothing to match on
 * until they upload a CV and answer the preference questions. Those come
 * later, on the ordinary journey.
 *
 * Nothing here spends a credit without a tap. Every price shown comes from
 * the billing API rather than being written down, because a number typed
 * into a screen is a number that goes stale the day you change it.
 */
export default function YourJobsPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  // Read once, on mount, and clear. The journey ends when this screen
  // opens: coming back here tomorrow is an ordinary visit.
  const [picked] = useState<Wanted | null>(() => readWanted());
  useEffect(() => {
    clearWanted();
  }, []);

  const [payingFor, setPayingFor] = useState<Job[] | null>(null);

  // They chose a plan on the landing page, so open that checkout rather
  // than making them find it again. Closing it leaves them on Your jobs,
  // which is why this opens the checkout and does not replace the screen.
  const [buyOnArrival, setBuyOnArrival] = useState(picked?.buy ?? null);
  useEffect(() => {
    if (!buyOnArrival) return;
    const open = async () => {
      try {
        const r =
          buyOnArrival === "taste"
            ? await billingApi.buyCredits("taste")
            : await billingApi.checkoutSession(buyOnArrival);
        window.location.href = r.checkout_url;
      } catch (e) {
        // A checkout that will not open must not strand them: the screen
        // they came for is already behind this.
        toast.error(e instanceof ApiError ? e.message : "Could not open checkout");
        setBuyOnArrival(null);
      }
    };
    void open();
  }, [buyOnArrival]);

  const { data, isLoading } = useQuery({
    queryKey: ["landing", "jobs", picked?.jobs ?? []],
    queryFn: () => landingApi.jobs(picked?.jobs ?? []),
    enabled: !!picked?.jobs.length,
  });

  const { data: costs } = useQuery({
    queryKey: ["billing", "credit-costs"],
    queryFn: billingApi.creditCosts,
    retry: false,
  });

  const { data: me } = useQuery({
    queryKey: ["me"],
    queryFn: () => api.get<{ ai_credits: number; subscription_tier: string }>("/api/users/me"),
  });

  // Nothing matched, so there is nothing special to show them. The
  // ordinary dashboard is the right place, not an empty version of this.
  useEffect(() => {
    if (!picked || (data && data.picked.length === 0 && data.others.length === 0)) {
      navigate("/app", { replace: true });
    }
  }, [picked, data, navigate]);

  const applyCost = costs?.concierge ?? 15;
  const revealCost = costs?.unlock ?? 5;
  const credits = me?.ai_credits ?? 0;

  const applyAll = useMutation({
    mutationFn: (jobs: Job[]) => landingApi.applyAll(jobs.map((j) => j.id)),
    onSuccess: (result, jobs) => {
      queryClient.invalidateQueries({ queryKey: ["me"] });
      if (result.filed === jobs.length) {
        toast.success(
          result.filed === 1
            ? "Queued. We will email you when it has been filed."
            : `${result.filed} applications queued.`,
        );
        return;
      }
      // Some went through and some did not. Say which, and open the way to
      // pay for the rest rather than leaving a half-done job silent.
      const refused = jobs.filter((j) => result.results.find((r) => r.job_id === j.id && !r.ok));
      if (result.filed) toast.success(`${result.filed} queued.`);
      setPayingFor(refused);
    },
    onError: (e) => toast.error(e instanceof ApiError ? e.message : "Could not queue those"),
  });

  const reveal = useMutation({
    mutationFn: (job: Job) => api.post<Job>(`/api/jobs/${job.id}/unlock`, {}),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["landing", "jobs"] });
      queryClient.invalidateQueries({ queryKey: ["me"] });
      toast.success("Revealed");
    },
    onError: (e) => toast.error(e instanceof ApiError ? e.message : "Could not reveal that"),
  });

  const pickedJobs = data?.picked ?? [];
  const totalToApply = pickedJobs.length * applyCost;
  const canAffordAll = credits >= totalToApply;

  // If they came to reveal one job, that one leads and its button is ready.
  const ordered = useMemo(() => {
    if (picked?.want !== "reveal" || pickedJobs.length < 2) return pickedJobs;
    return pickedJobs;
  }, [picked?.want, pickedJobs]);

  if (!picked || isLoading) return <PageSpinner />;

  return (
    <div className="mx-auto max-w-3xl space-y-6 p-4">
      <header>
        <h1 className="text-2xl font-semibold text-ink">Your jobs</h1>
        <p className="mt-1 text-sm text-ink-muted">
          The {ordered.length === 1 ? "role" : "roles"} you picked. Nothing is spent until you tap.
        </p>
        {data?.unknown.length ? (
          <p className="mt-2 text-sm text-warning">
            {data.unknown.length === 1 ? "One role you picked has" : `${data.unknown.length} roles you picked have`}{" "}
            closed since the advert went out. The rest are below.
          </p>
        ) : null}
      </header>

      {ordered.map((job) => (
        <JobRow
          key={job.id}
          job={job}
          applyCost={applyCost}
          revealCost={revealCost}
          credits={credits}
          leadWithReveal={picked.want === "reveal"}
          onReveal={() => reveal.mutate(job)}
          onApply={() => applyAll.mutate([job])}
          onNeedCredits={() => setPayingFor([job])}
          busy={reveal.isPending || applyAll.isPending}
        />
      ))}

      {ordered.length > 1 && (
        <Card className="flex flex-wrap items-center justify-between gap-3 p-4">
          <div>
            <p className="font-medium text-ink">Apply to all {ordered.length} of my picked jobs</p>
            <p className="text-sm text-ink-muted">
              {totalToApply} credits in total. You have {credits}.
            </p>
          </div>
          <Button
            onClick={() => (canAffordAll ? applyAll.mutate(ordered) : setPayingFor(ordered))}
            disabled={applyAll.isPending}
          >
            {applyAll.isPending ? "Queueing…" : `Apply to all (${totalToApply} credits)`}
          </Button>
        </Card>
      )}

      {data?.others.length ? (
        <section className="space-y-3 pt-4">
          <h2 className="text-lg font-semibold text-ink">More from that page</h2>
          {data.others.map((job) => (
            <JobRow
              key={job.id}
              job={job}
              applyCost={applyCost}
              revealCost={revealCost}
              credits={credits}
              onReveal={() => reveal.mutate(job)}
              onApply={() => applyAll.mutate([job])}
              onNeedCredits={() => setPayingFor([job])}
              busy={reveal.isPending || applyAll.isPending}
            />
          ))}
        </section>
      ) : null}

      <Extras />

      {payingFor && (
        <TopUp
          jobs={payingFor}
          applyCost={applyCost}
          credits={credits}
          onClose={() => setPayingFor(null)}
        />
      )}
    </div>
  );
}

function JobRow({
  job,
  applyCost,
  revealCost,
  credits,
  leadWithReveal,
  onReveal,
  onApply,
  onNeedCredits,
  busy,
}: {
  job: Job;
  applyCost: number;
  revealCost: number;
  credits: number;
  leadWithReveal?: boolean;
  onReveal: () => void;
  onApply: () => void;
  onNeedCredits: () => void;
  busy: boolean;
}) {
  const locked = job.locked !== false;
  return (
    <Card className="space-y-3 p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <p className="font-medium text-ink">{job.title}</p>
          <p className="text-sm text-ink-muted">
            {locked ? (
              <span className="inline-flex items-center gap-1">
                <Lock className="h-3 w-3" /> Company hidden
              </span>
            ) : (
              job.company_name
            )}
            {job.location ? ` · ${job.location}` : ""}
          </p>
        </div>
        {job.salary_range && <Badge tone="good">{job.salary_range}</Badge>}
      </div>

      <div className="flex flex-wrap gap-2">
        {locked ? (
          <Button
            size="sm"
            variant={leadWithReveal ? "solid" : "outline"}
            disabled={busy}
            onClick={() => (credits >= revealCost ? onReveal() : onNeedCredits())}
          >
            Reveal ({revealCost} credits)
          </Button>
        ) : (
          <>
            <Badge tone="good">
              <Check className="h-3 w-3" /> Revealed
            </Badge>
            {job.apply_url || job.source_url ? (
              <Button size="sm" variant="outline" asChild>
                <a href={job.apply_url ?? job.source_url ?? "#"} target="_blank" rel="noreferrer noopener">
                  Apply on the job site <ArrowRight className="h-3.5 w-3.5" />
                </a>
              </Button>
            ) : null}
          </>
        )}
        <Button
          size="sm"
          variant={leadWithReveal ? "outline" : "solid"}
          disabled={busy}
          onClick={() => (credits >= applyCost ? onApply() : onNeedCredits())}
        >
          Apply for me ({applyCost} credits)
        </Button>
      </div>
    </Card>
  );
}

/**
 * The top-up window, over the screen rather than instead of it.
 *
 * Prices and credit amounts come from the billing API. How many of their
 * picked jobs each option covers is worked out here, because "300 credits"
 * means nothing to somebody who is deciding whether to apply to four jobs.
 */
function TopUp({
  jobs,
  applyCost,
  credits,
  onClose,
}: {
  jobs: Job[];
  applyCost: number;
  credits: number;
  onClose: () => void;
}) {
  const { data: plans } = useQuery({ queryKey: ["billing", "plans"], queryFn: billingApi.plans });
  const { data: packs } = useQuery({ queryKey: ["billing", "packs"], queryFn: billingApi.creditPacks });

  const needed = jobs.length * applyCost;
  const short = Math.max(0, needed - credits);

  const covers = (grant: number) =>
    Math.min(jobs.length, Math.floor((credits + grant) / applyCost));

  const buyPack = useMutation({
    mutationFn: (pack: string) => billingApi.buyCredits(pack),
    onSuccess: (r) => {
      window.location.href = r.checkout_url;
    },
    onError: (e) => toast.error(e instanceof ApiError ? e.message : "Could not open checkout"),
  });

  const buyPlan = useMutation({
    mutationFn: (tier: "pro" | "elite") => billingApi.checkoutSession(tier),
    onSuccess: (r) => {
      window.location.href = r.checkout_url;
    },
    onError: (e) => toast.error(e instanceof ApiError ? e.message : "Could not open checkout"),
  });

  const money = (amount: number, currency: string) =>
    new Intl.NumberFormat(undefined, {
      style: "currency",
      currency,
      maximumFractionDigits: 0,
    }).format(amount);

  // The smallest pack: cheapest way back into the journey, and the one the
  // landing page's `buy=taste` points at.
  const taste =
    packs?.find((p) => p.code === "taste") ??
    [...(packs ?? [])].sort((a, b) => a.price - b.price)[0];

  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center bg-black/50 p-4 sm:items-center">
      <Card className="w-full max-w-lg space-y-4 p-5">
        <div>
          <h2 className="text-lg font-semibold text-ink">
            {short > 0 ? `You are ${short} credits short` : "Applying on your behalf is part of a paid plan"}
          </h2>
          <p className="mt-1 text-sm text-ink-muted">
            {jobs.length === 1
              ? "This one application"
              : `These ${jobs.length} applications`}{" "}
            cost {needed} credits. You have {credits}.
          </p>
        </div>

        {taste && (
          <OptionRow
            title={`Quick top-up · ${taste.credits} credits`}
            price={money(taste.price, taste.currency)}
            covers={covers(taste.credits)}
            total={jobs.length}
            onPick={() => buyPack.mutate(taste.code)}
            busy={buyPack.isPending}
          />
        )}

        {plans
          ?.filter((p) => p.tier !== "free" && p.available)
          .map((plan) => (
            <OptionRow
              key={plan.tier}
              title={`${plan.tier === "pro" ? "Pro" : "Elite"} · ${plan.credits} credits${
                plan.renews ? " a month" : ` for ${plan.pass_days} days`
              }`}
              price={money(plan.price, plan.currency)}
              covers={covers(plan.credits)}
              total={jobs.length}
              onPick={() => buyPlan.mutate(plan.tier as "pro" | "elite")}
              busy={buyPlan.isPending}
            />
          ))}

        <Button variant="ghost" className="w-full" onClick={onClose}>
          Not now
        </Button>
      </Card>
    </div>
  );
}

function OptionRow({
  title,
  price,
  covers,
  total,
  onPick,
  busy,
}: {
  title: string;
  price: string;
  covers: number;
  total: number;
  onPick: () => void;
  busy: boolean;
}) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-border p-3">
      <div>
        <p className="font-medium text-ink">{title}</p>
        <p className="text-sm text-ink-muted">
          {price} · covers {covers} of your {total} picked {total === 1 ? "job" : "jobs"}
        </p>
      </div>
      <Button size="sm" onClick={onPick} disabled={busy}>
        {busy ? "Opening…" : "Choose"}
      </Button>
    </div>
  );
}

/** Said once, where somebody is already deciding what to spend on. */
function Extras() {
  return (
    <Card className="space-y-2 p-4">
      <p className="inline-flex items-center gap-2 font-medium text-ink">
        <Sparkles className="h-4 w-4" /> Also on Pro and Elite
      </p>
      <p className="text-sm text-ink-muted">
        <Link className="text-accent hover:underline" to="/app/interviews">
          Mock interviews
        </Link>{" "}
        for the roles you are applying to, and a{" "}
        <Link className="text-accent hover:underline" to="/app/negotiation">
          negotiation coach
        </Link>{" "}
        for when an offer arrives.
      </p>
    </Card>
  );
}
