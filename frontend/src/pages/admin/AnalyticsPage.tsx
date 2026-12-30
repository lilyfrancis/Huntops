import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Briefcase, DollarSign, Eye, Inbox, Send, UserPlus, Users } from "lucide-react";
import { PageHeader } from "@/components/layout/page-header";
import { StatTile } from "@/components/admin/stat-tile";
import { PageSpinner } from "@/components/ui/spinner";
import { adminApi } from "@/lib/api";
import type { SourceBreakdown } from "@/lib/types";

function pct(value: number | null): string {
  return value == null ? "—" : `${Math.round(value * 100)}%`;
}

/* Reads as one ad, the way it is bought: "meta · cpc · lagos-devs · video-a".
   Shown as a single cell because the four parts only mean anything
   together — "video-a" names nothing on its own. */
function adLabel(row: SourceBreakdown): string {
  const parts = [row.source, row.medium, row.campaign, row.content].filter(Boolean);
  return parts.length ? parts.join(" · ") : "Direct / no campaign";
}

/* Of the signups from one ad, how many went on to do the thing. Shown next
   to the count because twenty signups and two paying is a different ad from
   two signups and two paying, and the raw numbers alone do not say which
   you are looking at. */
function rate(part: number, whole: number): string {
  if (whole === 0) return "—";
  return `${Math.round((part / whole) * 100)}%`;
}

/** "pack:starter" and "pro_pass" are storage keys, not something to show. */
function packLabel(item: string): string {
  if (item === "unrecorded") return "Before this was recorded";
  const cleaned = item.replace(/^pack:/, "").replace(/_/g, " ");
  return cleaned.charAt(0).toUpperCase() + cleaned.slice(1);
}

export function AnalyticsPage() {
  const { data, isLoading } = useQuery({ queryKey: ["admin", "analytics"], queryFn: adminApi.analytics });
  /* A separate call rather than a field on the analytics payload: this one
     reads the whole ledger, and the funnel above it should not wait on a
     table that grows with every credit spent. */
  const [salesDays, setSalesDays] = useState<number | undefined>(undefined);
  const { data: purchases } = useQuery({
    queryKey: ["admin", "purchases", salesDays ?? "all"],
    queryFn: () => adminApi.purchases(salesDays),
  });

  if (isLoading || !data) return <PageSpinner />;

  return (
    <div>
      <PageHeader eyebrow="Ops" title="Analytics" description="Business and pipeline health, in one place." />

      <div className="mb-8 grid grid-cols-2 gap-3 sm:grid-cols-3">
        <StatTile icon={Users} label="Users" value={data.users.total} sub={`${data.users.job_seekers} seekers, ${data.users.employers} employers`} />
        <StatTile icon={Briefcase} label="Active jobs" value={data.jobs.active} sub={`${data.jobs.aggregated} aggregated, ${data.jobs.featured} featured`} />
        <StatTile icon={Inbox} label="Applications" value={data.applications.total} />
        <StatTile
          icon={Send}
          label="Outreach sent"
          value={data.outreach.sent}
          sub={`${pct(data.outreach.success_rate)} of ${data.outreach.total} attempts`}
          tone={data.outreach.success_rate != null && data.outreach.success_rate > 0.7 ? "good" : "default"}
        />
        <StatTile
          icon={DollarSign}
          label="MRR estimate"
          /* The currency comes from the server: billing in naira reported
                 under a dollar sign is a number nobody can act on. */
          value={`${data.revenue.monthly_recurring_estimate.toLocaleString()} ${data.revenue.currency}`}
          sub={`${data.revenue.pro_subs} Pro, ${data.revenue.elite_subs} Elite`}
        />
        <StatTile
          icon={Briefcase}
          label="Ingestion health"
          value={pct(data.ingestion_health.success_rate)}
          sub={`last ${data.ingestion_health.recent_runs_checked} runs`}
          tone={
            data.ingestion_health.success_rate != null && data.ingestion_health.success_rate < 0.8 ? "danger" : "good"
          }
        />
      </div>

      <section>
        <h2 className="mb-1 text-lg font-semibold">Signups</h2>
        <p className="mb-4 text-sm text-muted-foreground">
          Job seekers only. Test accounts are left out. Days start at midnight in{" "}
          {data.growth.timezone.replace("_", " ")}. Visits are counted here rather than by the
          ad platform, so a browser that blocks scripts is missing from them — treat them as
          good for comparing ads with each other, not as an audited figure.
        </p>

        <div className="mb-3 grid grid-cols-3 gap-3">
          <StatTile icon={UserPlus} label="Signups today" value={data.growth.signups.today} />
          <StatTile
            icon={UserPlus}
            label={`Signups, last ${data.growth.window_days} days`}
            value={data.growth.signups.last_7_days}
            sub="including today"
          />
          <StatTile icon={Users} label="Signups all time" value={data.growth.signups.total} />
        </div>

        <div className="mb-6 grid grid-cols-3 gap-3">
          <StatTile icon={Eye} label="Visits today" value={data.growth.visits.today} />
          <StatTile
            icon={Eye}
            label={`Visits, last ${data.growth.window_days} days`}
            value={data.growth.visits.last_7_days}
            sub={`${rate(data.growth.signups.last_7_days, data.growth.visits.last_7_days)} signed up`}
          />
          <StatTile
            icon={Eye}
            label="Visits all time"
            value={data.growth.visits.total}
            sub={`${data.growth.visitors.toLocaleString()} distinct browsers`}
          />
        </div>

        <div className="mb-3 flex flex-wrap items-center gap-3">
          <h3 className="text-sm font-semibold uppercase tracking-wide text-muted-foreground">
            What people bought
          </h3>
          <div className="flex items-center gap-1">
            {([
              [1, "Today"],
              [7, "7 days"],
              [30, "30 days"],
              [undefined, "All time"],
            ] as const).map(([value, label]) => (
              <button
                key={label}
                type="button"
                onClick={() => setSalesDays(value)}
                className={`rounded-md px-2 py-1 text-xs ${
                  salesDays === value
                    ? "bg-foreground text-background"
                    : "text-muted-foreground hover:bg-muted"
                }`}
              >
                {label}
              </button>
            ))}
          </div>
          {purchases?.days && (
            /* Said out loud because the server is an hour behind Lagos, and
               "today" meaning two different things on one page is the kind
               of thing that gets read as the figures being wrong. */
            <span className="text-xs text-muted-foreground">
              days counted in {purchases.timezone}
            </span>
          )}
        </div>

        {!purchases || purchases.items.length === 0 ? (
          <p className="mb-8 rounded-lg border border-dashed p-6 text-center text-sm text-muted-foreground">
            {salesDays ? "No sales in this period." : "No sales yet."}
          </p>
        ) : (
          <div className="mb-8 overflow-x-auto rounded-lg border">
            <table className="w-full text-sm">
              <thead className="bg-muted/50 text-left text-xs uppercase tracking-wide text-muted-foreground">
                <tr>
                  <th className="px-4 py-3 font-medium">Package</th>
                  <th className="px-4 py-3 text-right font-medium">Buyers</th>
                  <th className="px-4 py-3 text-right font-medium">Purchases</th>
                  <th className="px-4 py-3 text-right font-medium">Credits given</th>
                  <th className="px-4 py-3 text-right font-medium">Revenue</th>
                </tr>
              </thead>
              <tbody className="divide-y">
                {purchases.items.map((row) => (
                  <tr
                    key={`${row.item}|${row.currency}`}
                    className={row.item === "unrecorded" ? "text-muted-foreground" : undefined}
                  >
                    <td className="px-4 py-3">{packLabel(row.item)}</td>
                    <td className="px-4 py-3 text-right tabular-nums">{row.buyers}</td>
                    <td className="px-4 py-3 text-right tabular-nums">{row.purchases}</td>
                    <td className="px-4 py-3 text-right tabular-nums">
                      {row.credits_granted.toLocaleString()}
                    </td>
                    <td className="px-4 py-3 text-right tabular-nums">
                      {/* Null for sales made before the amount was stored.
                          A dash, not a zero: we do not know what they paid,
                          and a zero would read as "nothing". */}
                      {row.revenue ?? "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
              {purchases.totals.length > 0 && (
                <tfoot className="border-t bg-muted/30 text-sm font-medium">
                  {purchases.totals.map((total) => (
                    <tr key={total.currency}>
                      <td className="px-4 py-3" colSpan={4}>
                        Total · {purchases.paying_users} paying{" "}
                        {purchases.paying_users === 1 ? "account" : "accounts"}
                      </td>
                      <td className="px-4 py-3 text-right tabular-nums">{total.revenue}</td>
                    </tr>
                  ))}
                </tfoot>
              )}
            </table>
            {purchases.unpriced_purchases > 0 && (
              <p className="border-t px-4 py-3 text-xs text-muted-foreground">
                {purchases.unpriced_purchases} sale
                {purchases.unpriced_purchases === 1 ? "" : "s"} predate this record and carry no
                amount, so the total above is lower than what actually came in.
              </p>
            )}
          </div>
        )}

        <h3 className="mb-3 text-sm font-semibold uppercase tracking-wide text-muted-foreground">
          By source and ad
        </h3>

        {data.growth.by_source.length === 0 ? (
          <p className="rounded-lg border border-dashed p-6 text-center text-sm text-muted-foreground">
            Nothing yet. Rows appear here as people arrive — tag your ad links with{" "}
            <code className="rounded bg-muted px-1 py-0.5 text-xs">utm_source</code>,{" "}
            <code className="rounded bg-muted px-1 py-0.5 text-xs">utm_medium</code>,{" "}
            <code className="rounded bg-muted px-1 py-0.5 text-xs">utm_campaign</code> and{" "}
            <code className="rounded bg-muted px-1 py-0.5 text-xs">utm_content</code> so they
            arrive under the ad that paid for them.
          </p>
        ) : (
          <div className="overflow-x-auto rounded-lg border">
            <table className="w-full text-sm">
              <thead className="bg-muted/50 text-left text-xs uppercase tracking-wide text-muted-foreground">
                <tr>
                  <th className="px-4 py-3 font-medium">Source and ad</th>
                  <th className="px-4 py-3 text-right font-medium">Visits</th>
                  <th className="px-4 py-3 text-right font-medium">Signups</th>
                  <th className="px-4 py-3 text-right font-medium">First applications</th>
                  <th className="px-4 py-3 text-right font-medium">Paid upgrades</th>
                </tr>
              </thead>
              <tbody className="divide-y">
                {data.growth.by_source.map((row) => (
                  <tr
                    key={`${row.source}|${row.medium}|${row.campaign}|${row.content}`}
                    className={row.source === null ? "text-muted-foreground" : undefined}
                  >
                    <td className="px-4 py-3">{adLabel(row)}</td>
                    <td className="px-4 py-3 text-right tabular-nums">
                      {row.visits}
                      {row.visitors !== row.visits && (
                        <span className="text-xs text-muted-foreground"> / {row.visitors} people</span>
                      )}
                    </td>
                    <td className="px-4 py-3 text-right tabular-nums">
                      {row.signups}{" "}
                      {/* Against visits, not against itself: this is the
                          number that says whether an ad is worth its
                          money. */}
                      <span className="text-xs text-muted-foreground">{rate(row.signups, row.visits)}</span>
                    </td>
                    <td className="px-4 py-3 text-right tabular-nums">
                      {row.first_applications}{" "}
                      <span className="text-xs text-muted-foreground">
                        {rate(row.first_applications, row.signups)}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-right tabular-nums">
                      {row.paid_upgrades}{" "}
                      <span className="text-xs text-muted-foreground">
                        {rate(row.paid_upgrades, row.signups)}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
