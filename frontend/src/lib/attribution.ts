/* Where a visitor came from, kept from their first page until they register.
 *
 * Signup is rarely the first page view, so the campaign that paid for the
 * visit is gone from the URL by the time there is an account to attach it
 * to. This holds it in the meantime. */

const KEY = "jobquick:attribution";

/* Matches the columns behind these. Trimmed here as well as on the server,
 * so a mangled link does not ship a kilobyte of query string on every
 * registration. */
const MAX_LENGTH = 100;

export interface Attribution {
  source: string | null;
  medium: string | null;
  campaign: string | null;
  content: string | null;
}

const EMPTY: Attribution = { source: null, medium: null, campaign: null, content: null };

function clean(value: string | null): string | null {
  if (value === null) return null;
  const trimmed = value.trim().slice(0, MAX_LENGTH);
  return trimmed === "" ? null : trimmed;
}

function read(search: string): Attribution {
  const params = new URLSearchParams(search);
  return {
    source: clean(params.get("utm_source")),
    medium: clean(params.get("utm_medium")),
    campaign: clean(params.get("utm_campaign")),
    content: clean(params.get("utm_content")),
  };
}

function isEmpty(a: Attribution): boolean {
  return !a.source && !a.medium && !a.campaign && !a.content;
}

/* Record the campaign in this URL, if it carries one.
 *
 * First touch wins. Somebody who arrives on an ad, leaves, and comes back a
 * week later on a second ad is still a signup the first one produced, and
 * overwriting would credit the ad that happened to be last. Return visits
 * with no campaign cannot overwrite anything in either case — there is
 * nothing in the URL to overwrite it with.
 *
 * Stored rather than kept in memory because signup is usually a later visit,
 * not a later page.
 *
 * Every storage call is guarded. Private browsing and blocked cookies make
 * localStorage throw on read as well as write, and an analytics nicety must
 * never be the reason a landing page does not render. */
export function captureAttribution(search: string = window.location.search): void {
  const incoming = read(search);
  if (isEmpty(incoming)) return;

  try {
    if (window.localStorage.getItem(KEY)) return;
    window.localStorage.setItem(KEY, JSON.stringify(incoming));
  } catch {
    // No storage available. The campaign is lost unless they register in
    // this page view, which readAttribution still covers.
  }
}

/* What to send with a registration.
 *
 * Falls back to the current URL so a visitor who lands straight on the
 * signup page with a campaign on it is still attributed when storage is
 * unavailable. */
export function readAttribution(): Attribution {
  try {
    const raw = window.localStorage.getItem(KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<Attribution>;
      const stored: Attribution = {
        source: clean(parsed.source ?? null),
        medium: clean(parsed.medium ?? null),
        campaign: clean(parsed.campaign ?? null),
        content: clean(parsed.content ?? null),
      };
      if (!isEmpty(stored)) return stored;
    }
  } catch {
    // Unreadable or not valid JSON — someone else's key, or a half-written
    // value. Fall through to the URL rather than throwing on a form submit.
  }
  return read(window.location.search);
}

/* Done with it: the account carries the answer now, and leaving it behind
 * would attribute a second account on this browser to the same ad. */
export function clearAttribution(): void {
  try {
    window.localStorage.removeItem(KEY);
  } catch {
    // Nothing stored to clear.
  }
}

export const EMPTY_ATTRIBUTION = EMPTY;
