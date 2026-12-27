/* Tell the server this visit happened, once.
 *
 * The pixel already reports a PageView, but only Meta can see it, only for
 * the visitors whose browsers allow it, and never beside our own signup
 * numbers. Without a visit count of our own, a table of signups per ad has
 * no denominator: an ad that brings a thousand people and converts five
 * looks exactly like one that brings a hundred and converts five.
 *
 * Nothing identifying is sent. The visitor key is a random value generated
 * here, stored here, and read by nobody else. */

import { readAttribution } from "./attribution";

const VISITOR_KEY = "jobquick:visitor";
const SENT_THIS_SESSION = "jobquick:visit-sent";

/* A random value per browser, so forty visits can be told from forty
 * people. Not derived from anything about the device: a fingerprint would
 * identify someone, and this only has to be different from other keys. */
function visitorKey(): string {
  try {
    const existing = window.localStorage.getItem(VISITOR_KEY);
    if (existing) return existing;
    const fresh = crypto.randomUUID();
    window.localStorage.setItem(VISITOR_KEY, fresh);
    return fresh;
  } catch {
    /* No storage: every visit from this browser looks like a new visitor.
     * Visits stay right, visitors over-count, and that is the better way
     * round — a visit nobody recorded cannot be recovered. */
    try {
      return crypto.randomUUID();
    } catch {
      return "anonymous";
    }
  }
}

/* Once per browser session rather than per page.
 *
 * What an ad is judged on is the landing, not how many pages someone then
 * read, and one row per page view would grow this table by a multiple for
 * no extra answer. sessionStorage is per tab, which is the usual reading of
 * a session and keeps a reopened tab from being counted twice. */
function alreadySent(): boolean {
  try {
    if (window.sessionStorage.getItem(SENT_THIS_SESSION)) return true;
    window.sessionStorage.setItem(SENT_THIS_SESSION, "1");
    return false;
  } catch {
    /* No session storage either. Send it: an over-count on one unusual
     * browser is better than a blind spot. */
    return false;
  }
}

export function recordVisit(): void {
  if (alreadySent()) return;

  const attribution = readAttribution();
  const body = JSON.stringify({
    visitor_key: visitorKey(),
    landing_path: window.location.pathname,
    source: attribution.source,
    medium: attribution.medium,
    campaign: attribution.campaign,
    content: attribution.content,
    /* Whole, and reduced to a host on the server before anything is stored:
     * another site's URL can carry its own users' data in the query
     * string. Empty when the visitor typed the address or came from a
     * client that sends no referrer. */
    referrer: document.referrer || null,
  });

  try {
    /* Fire and forget, with no await anywhere above it. A visitor must
     * never wait on analytics, and keepalive lets the request finish if
     * they click through immediately. */
    void fetch("/api/track/visit", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body,
      keepalive: true,
    }).catch(() => {
      /* Offline, blocked, or rate limited. There is nothing the visitor can
       * do about it and nothing the product should change because of it. */
    });
  } catch {
    // fetch itself unavailable. Same reasoning.
  }
}
