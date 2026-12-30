/**
 * The separate journey for people who arrived from the remote-jobs page.
 *
 * Everything here is behind one check. Someone who arrived any other way
 * must see exactly what they saw before this existed: the same signup, the
 * same questions, the same dashboard, the same job and payment screens.
 * That is not a nicety — the ordinary journey is the one that works today,
 * and a landing experiment that quietly changes it for everybody is an
 * experiment with no control group.
 */

const KEY = "jobquick:wanted";

/** How long a visit still counts as having come from the landing page. */
const LASTS_MS = 24 * 60 * 60 * 1000;

/** Set VITE_LANDING_JOURNEY=off to put everyone back on the normal path. */
const ENABLED = import.meta.env.VITE_LANDING_JOURNEY !== "off";

export type Wanted = {
  jobs: string[];
  want: "apply" | "reveal";
  buy?: "taste" | "pro" | "elite";
  at: number;
};

function readStored(): Wanted | null {
  try {
    const raw = window.localStorage.getItem(KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<Wanted>;
    if (!Array.isArray(parsed.jobs) || parsed.jobs.length === 0) return null;
    if (typeof parsed.at !== "number") return null;
    // Older than a day is somebody who came back for their own reasons,
    // not somebody still on the journey the advert started.
    if (Date.now() - parsed.at > LASTS_MS) return null;
    return {
      jobs: parsed.jobs.filter((j) => typeof j === "string").slice(0, 30),
      want: parsed.want === "reveal" ? "reveal" : "apply",
      buy: parsed.buy,
      at: parsed.at,
    };
  } catch {
    // A corrupt or unavailable store must not break signup. Private
    // browsing throws on localStorage, and that is a visitor, not a fault.
    return null;
  }
}

function readUrl(): Wanted | null {
  const params = new URLSearchParams(window.location.search);
  if (params.get("from") !== "remote-jobs") return null;
  const jobs = (params.get("jobs") ?? "")
    .split(",")
    .map((s) => s.trim().toLowerCase())
    .filter(Boolean)
    .slice(0, 30);
  if (jobs.length === 0) return null;
  const buy = params.get("buy");
  return {
    jobs,
    want: params.get("want") === "reveal" ? "reveal" : "apply",
    buy: buy === "taste" || buy === "pro" || buy === "elite" ? buy : undefined,
    at: Date.now(),
  };
}

/**
 * What this visitor picked, or nothing at all.
 *
 * The URL wins over the store: someone who clicks a second advert means the
 * second one, and the jobs they ticked this time are the jobs they want.
 */
export function wanted(): Wanted | null {
  if (!ENABLED) return null;
  const fromUrl = readUrl();
  if (fromUrl) {
    try {
      window.localStorage.setItem(KEY, JSON.stringify(fromUrl));
    } catch {
      /* the journey still works from the URL alone */
    }
    return fromUrl;
  }
  return readStored();
}

export function isLandingVisitor(): boolean {
  return wanted() !== null;
}

/** Called once the Your jobs screen has opened, so it opens only once. */
export function clearWanted(): void {
  try {
    window.localStorage.removeItem(KEY);
  } catch {
    /* nothing to clear */
  }
}
