import { Link, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import {
  ArrowRight,
  Check,
  Clock,
  FileText,
  Lock,
  MapPin,
  Mic,
  Search,
  Send,
  X,
} from "lucide-react";
import { showcaseApi } from "@/lib/api/showcase";
import type { Job } from "@/lib/types";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Reveal } from "@/components/landing/reveal";
import { LandingNav } from "@/components/landing/landing-nav";
import { LandingFooter } from "@/components/landing/landing-footer";
import { PageSpinner } from "@/components/ui/spinner";

/* The page an advert lands on.
 *
 * Every job on it is read from the live table on each request rather than
 * written into the page, because the expensive failure here is not a bug:
 * it is paying to bring somebody to a listing that closed last week. A page
 * built this way cannot advertise a job that no longer exists.
 *
 * Nothing claimed below is written loosely. "20 applications" is Pro's
 * credits divided by what one application costs, sent by the server. The
 * job counts are counted. And what the product does for an external listing
 * is that a person files it for you — not that a robot does, which the
 * autopilot code is explicit is impossible for jobs living behind someone
 * else's form.
 */

function signupLink(job: Job | null, search: string) {
  // Carry the campaign through the signup, and come back to this job after.
  const params = new URLSearchParams(search);
  if (job) params.set("job", job.id);
  return `/register?${params.toString()}`;
}

function JobCard({ job, to }: { job: Job; to: string }) {
  return (
    <Link
      to={to}
      className="group flex flex-col rounded-2xl border border-line bg-surface p-5 transition hover:-translate-y-0.5 hover:border-accent/40 hover:shadow-lg"
    >
      <div className="mb-3 flex items-start justify-between gap-3">
        <p className="text-base font-semibold leading-snug text-ink">{job.title}</p>
        {job.is_remote && <Badge tone="accent">Remote</Badge>}
      </div>

      {/* The company is the one thing withheld. Title and salary are the
          hook; title plus company is what makes a listing findable without
          us, which is the whole reason an account exists. */}
      <div className="mb-4 flex items-center gap-2 text-sm text-ink-muted">
        <Lock className="h-3.5 w-3.5 shrink-0" />
        <span className="select-none rounded bg-surface-2 px-2 py-0.5 font-mono text-xs tracking-widest">
          ••••••••••
        </span>
      </div>

      <div className="mt-auto space-y-1.5 text-sm">
        {job.salary_range && (
          <p className="font-semibold text-accent">{job.salary_range}</p>
        )}
        <p className="flex items-center gap-1.5 text-ink-muted">
          <MapPin className="h-3.5 w-3.5 shrink-0" />
          {job.location}
        </p>
      </div>

      <span className="mt-4 inline-flex items-center gap-1 text-sm font-medium text-accent">
        Reveal the company
        <ArrowRight className="h-3.5 w-3.5 transition group-hover:translate-x-0.5" />
      </span>
    </Link>
  );
}

export function OpportunitiesPage() {
  const [params] = useSearchParams();
  const jobId = params.get("job");
  const market = params.get("market");

  const { data, isLoading } = useQuery({
    queryKey: ["showcase", jobId ?? "none", market ?? "any"],
    queryFn: () => showcaseApi.landing(jobId, market),
  });

  if (isLoading) return <PageSpinner />;
  if (!data) return null;

  const { featured, featured_expired, jobs, counts, applications_per_plan, free_reveals } = data;
  const register = signupLink(featured, params.toString());

  return (
    <div className="min-h-screen bg-surface-2">
      <LandingNav />

      {/* ---------- the role they clicked ---------- */}
      <section className="border-b border-line bg-surface px-4 py-14 sm:py-20">
        <div className="mx-auto max-w-4xl">
          {featured_expired && (
            <Reveal className="mb-8 rounded-2xl border border-warning/30 bg-warning/5 p-5">
              <p className="font-semibold text-ink">That role has closed.</p>
              <p className="mt-1 text-sm text-ink-muted">
                It was filled or taken down since the advert went out. We would rather
                tell you than quietly show you a different job — here is what is open
                right now instead.
              </p>
            </Reveal>
          )}

          {featured && (
            <Reveal className="mb-10">
              <Badge tone="accent">The role you clicked</Badge>
              <h1 className="mt-4 text-3xl font-bold leading-tight text-ink sm:text-5xl">
                {featured.title}
              </h1>
              <div className="mt-4 flex flex-wrap items-center gap-x-5 gap-y-2 text-ink-muted">
                <span className="flex items-center gap-1.5">
                  <MapPin className="h-4 w-4" />
                  {featured.location}
                </span>
                {featured.is_remote && <Badge tone="accent">Remote</Badge>}
                {featured.salary_range && (
                  <span className="text-lg font-semibold text-accent">
                    {featured.salary_range}
                  </span>
                )}
              </div>

              <div className="mt-8 flex flex-col gap-3 sm:flex-row">
                <Button size="lg" asChild>
                  <Link to={register}>
                    Apply for this role <ArrowRight className="h-4 w-4" />
                  </Link>
                </Button>
                <Button size="lg" variant="outline" asChild>
                  <Link to={register}>Have us apply for you</Link>
                </Button>
              </div>
              <p className="mt-3 text-sm text-ink-faint">
                Free account. {free_reveals} companies revealed, no card.
              </p>
            </Reveal>
          )}

          {!featured && !featured_expired && (
            <Reveal>
              <h1 className="text-3xl font-bold leading-tight text-ink sm:text-5xl">
                {counts.you_can_apply_to.toLocaleString()} roles you can actually apply to
                from Nigeria.
              </h1>
              <p className="mt-4 max-w-2xl text-lg text-ink-muted">
                Remote and international jobs that accept Nigerian applicants — not a
                feed of roles that quietly require a US work permit.
              </p>
              <Button size="lg" className="mt-8" asChild>
                <Link to={register}>
                  See them <ArrowRight className="h-4 w-4" />
                </Link>
              </Button>
            </Reveal>
          )}
        </div>
      </section>

      {/* ---------- why this is hard on your own ---------- */}
      <section className="px-4 py-16 sm:py-20">
        <div className="mx-auto max-w-4xl">
          <Reveal>
            <h2 className="text-center text-2xl font-bold text-ink sm:text-3xl">
              One application takes about forty minutes.
            </h2>
            <p className="mx-auto mt-3 max-w-2xl text-center text-ink-muted">
              Finding the listing, checking it is real, rewriting your CV for it,
              writing a cover letter, making an account on their portal, filling the
              form. Twenty of those is a working week you do not have.
            </p>
          </Reveal>

          <div className="mt-10 grid gap-4 sm:grid-cols-2">
            <Reveal className="rounded-2xl border border-line bg-surface p-6">
              <p className="mb-4 font-semibold text-ink-muted">On your own</p>
              <ul className="space-y-3 text-sm">
                {[
                  "Search four boards every morning",
                  "Guess whether the role is still open",
                  "Rewrite your CV for each one",
                  "Make an account on every portal",
                  "Lose track of what you sent where",
                  "Hear nothing, and not know why",
                ].map((line) => (
                  <li key={line} className="flex items-start gap-2.5 text-ink-muted">
                    <X className="mt-0.5 h-4 w-4 shrink-0 text-danger" />
                    {line}
                  </li>
                ))}
              </ul>
            </Reveal>

            <Reveal
              delay={1}
              className="rounded-2xl border border-accent/30 bg-accent/5 p-6 ring-1 ring-accent/10"
            >
              <p className="mb-4 font-semibold text-ink">With JobQuick AI</p>
              <ul className="space-y-3 text-sm">
                {[
                  `${counts.open_jobs.toLocaleString()} live roles, already gathered`,
                  "Each one scored against your actual CV",
                  "Suspicious and stale listings flagged",
                  "A CV and cover letter written per role",
                  `You pick them; we file up to ${applications_per_plan} a month for you`,
                  "Mock interviews before the real one",
                ].map((line) => (
                  <li key={line} className="flex items-start gap-2.5 text-ink">
                    <Check className="mt-0.5 h-4 w-4 shrink-0 text-accent" />
                    {line}
                  </li>
                ))}
              </ul>
            </Reveal>
          </div>
        </div>
      </section>

      {/* ---------- the locked board ---------- */}
      {jobs.length > 0 && (
        <section className="border-y border-line bg-surface px-4 py-16 sm:py-20">
          <div className="mx-auto max-w-6xl">
            <Reveal className="mb-10 text-center">
              <h2 className="text-2xl font-bold text-ink sm:text-3xl">
                Also open right now
              </h2>
              <p className="mt-3 text-ink-muted">
                Company names are hidden until you make a free account. Your first{" "}
                {free_reveals} are free.
              </p>
            </Reveal>

            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
              {jobs.map((job, i) => (
                <Reveal key={job.id} delay={(i % 3) as 0 | 1 | 2}>
                  <JobCard job={job} to={signupLink(job, params.toString())} />
                </Reveal>
              ))}
            </div>

            <Reveal className="mt-10 text-center">
              <Button size="lg" asChild>
                <Link to={register}>
                  Unlock {free_reveals} free <ArrowRight className="h-4 w-4" />
                </Link>
              </Button>
            </Reveal>
          </div>
        </section>
      )}

      {/* ---------- what you actually get ---------- */}
      <section className="px-4 py-16 sm:py-20">
        <div className="mx-auto max-w-5xl">
          <Reveal className="mb-10 text-center">
            <h2 className="text-2xl font-bold text-ink sm:text-3xl">
              What the paid plan does
            </h2>
          </Reveal>

          <div className="grid gap-5 sm:grid-cols-2 lg:grid-cols-4">
            {[
              {
                icon: Search,
                title: "Matched to your CV",
                body: "Every role read against your actual experience and scored, so you are not reading a feed.",
              },
              {
                icon: FileText,
                title: "Written for the role",
                body: "A cover letter and CV bullets rewritten for each job you decide to go for.",
              },
              {
                icon: Send,
                title: "We file it for you",
                body: `A person on our side fills the form and applies under your name. Pro covers ${applications_per_plan} a month.`,
              },
              {
                icon: Mic,
                title: "Mock interviews",
                body: "Practise the questions for that specific role, with feedback, before you sit the real one.",
              },
            ].map(({ icon: Icon, title, body }, i) => (
              <Reveal
                key={title}
                delay={(i % 4) as 0 | 1 | 2 | 3}
                className="rounded-2xl border border-line bg-surface p-6"
              >
                <Icon className="mb-3 h-6 w-6 text-accent" />
                <p className="mb-2 font-semibold text-ink">{title}</p>
                <p className="text-sm text-ink-muted">{body}</p>
              </Reveal>
            ))}
          </div>

          <Reveal className="mx-auto mt-8 flex max-w-2xl items-start gap-3 rounded-xl border border-line bg-surface-2 p-4 text-sm text-ink-muted">
            <Clock className="mt-0.5 h-4 w-4 shrink-0" />
            {/* Said plainly because the alternative is a customer who thinks
                a robot is applying within seconds and feels misled by lunchtime. */}
            <p>
              Applications are filed by a real person on our team, usually the same
              working day. You will get an email as each one goes in — and if a listing
              has closed, we tell you that too and your credits stay unspent.
            </p>
          </Reveal>
        </div>
      </section>

      {/* ---------- last word ---------- */}
      <section className="border-t border-line bg-surface px-4 py-16 sm:py-20">
        <div className="mx-auto max-w-2xl text-center">
          <Reveal>
            <h2 className="text-2xl font-bold text-ink sm:text-3xl">
              Start with {free_reveals} free reveals.
            </h2>
            <p className="mt-3 text-ink-muted">
              No card. See the companies, go after them yourself, and upgrade only if
              you would rather we did the filing.
            </p>
            <Button size="lg" className="mt-8" asChild>
              <Link to={register}>
                Create a free account <ArrowRight className="h-4 w-4" />
              </Link>
            </Button>
          </Reveal>
        </div>
      </section>

      <LandingFooter />
    </div>
  );
}

export default OpportunitiesPage;
