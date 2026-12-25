import { tokenStorage } from "./token-storage";
import type { ApiErrorBody, ApiValidationItem } from "./types";

const API_BASE = ""; // same-origin in dev via the Vite proxy, and in prod behind one domain

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
    this.name = "ApiError";
  }
}

/** A sentence a person can act on, whichever shape the server used.
 *
 * Validation failures arrive as an array of {loc, msg} rather than a string,
 * and an array passed to Error() stringifies to "[object Object]" — so every
 * 422 in the app said nothing at all. The field name is worth keeping: with
 * several inputs on screen, "is not a valid email address" does not say
 * which one.
 */
/** What to say when the response carried no usable `detail`.
 *
 * `res.statusText` used to be the fallback, which is empty on HTTP/2 — and
 * HTTP/2 is what Caddy serves in production. So every such error reached the
 * user as the literal words "Request failed", which told them nothing and
 * told us nothing either. The status code is always included, because it is
 * the one thing that makes a report actionable.
 */
function describeStatus(status: number): string {
  const known: Record<number, string> = {
    400: "That request was not accepted.",
    402: "You do not have enough credits for that.",
    403: "Your account cannot do that.",
    404: "That is not there.",
    409: "That has already been done.",
    413: "That file is too large.",
    429: "You have done that too many times — try again a little later.",
    500: "Something broke on our side.",
    502: "We could not reach a service we depend on.",
    503: "That feature is not switched on.",
    504: "That took too long and was given up on.",
  };
  return `${known[status] ?? "Something went wrong."} (error ${status})`;
}

function readDetail(detail: ApiErrorBody["detail"], fallback: string): string {
  if (typeof detail === "string" && detail.trim()) return detail;

  if (Array.isArray(detail)) {
    const parts = detail
      .map((item: ApiValidationItem) => {
        // "body" and "query" name where the value came from, not which field
        // it was, and mean nothing to the person reading.
        const field = (item.loc ?? [])
          .filter((p) => p !== "body" && p !== "query" && typeof p === "string")
          .join(" ");
        // Pydantic prefixes messages raised by a validator with "Value error, ".
        const msg = (item.msg ?? "").replace(/^Value error,\s*/i, "");
        if (!msg) return "";
        return field ? `${field}: ${msg}` : msg;
      })
      .filter(Boolean);

    if (parts.length) return parts.join("; ");
  }

  return fallback;
}

// Concurrent 401s share one refresh call instead of each firing their own.
let refreshPromise: Promise<string | null> | null = null;

async function refreshAccessToken(): Promise<string | null> {
  const refreshToken = tokenStorage.getRefresh();
  if (!refreshToken) return null;

  if (!refreshPromise) {
    refreshPromise = fetch(`${API_BASE}/api/auth/refresh`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ refresh_token: refreshToken }),
    })
      .then(async (res) => {
        if (!res.ok) return null;
        const body = (await res.json()) as { access_token: string };
        tokenStorage.setAccess(body.access_token);
        return body.access_token;
      })
      .catch(() => null)
      .finally(() => {
        refreshPromise = null;
      });
  }
  return refreshPromise;
}

interface RequestOptions extends Omit<RequestInit, "body"> {
  body?: unknown;
  isForm?: boolean;
  skipAuth?: boolean;
  skipRetry?: boolean;
}

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { body, isForm, skipAuth, skipRetry, headers, ...rest } = options;

  /* Detected, not declared. `isForm` had to be passed by hand, and a caller
     that forgot it got its FormData run through JSON.stringify into "{}"
     with a JSON content type — so the upload arrived with no file and the
     server answered "file: Field required", which reads as the form being
     broken rather than as the request never carrying the file. It is still
     honoured for callers that pass it. */
  const sendingForm = isForm || body instanceof FormData;

  const finalHeaders = new Headers(headers);
  if (!sendingForm && body !== undefined) {
    // Never set by hand for a form: the browser has to add its own multipart
    // boundary, and overwriting it loses every part of the body.
    finalHeaders.set("Content-Type", "application/json");
  }
  if (!skipAuth) {
    const token = tokenStorage.getAccess();
    if (token) finalHeaders.set("Authorization", `Bearer ${token}`);
  }

  const res = await fetch(`${API_BASE}${path}`, {
    ...rest,
    headers: finalHeaders,
    body: body === undefined ? undefined : sendingForm ? (body as FormData) : JSON.stringify(body),
  });

  if (res.status === 401 && !skipAuth && !skipRetry) {
    const newToken = await refreshAccessToken();
    if (newToken) {
      return request<T>(path, { ...options, skipRetry: true });
    }
    tokenStorage.clear();
    window.dispatchEvent(new CustomEvent("huntops:unauthorized"));
    throw new ApiError(401, "Session expired — please sign in again");
  }

  if (res.status === 204) return undefined as T;

  let json: unknown = null;
  try {
    json = await res.json();
  } catch {
    // no body — fine for some 2xx responses
  }

  if (!res.ok) {
    const detail = (json as ApiErrorBody | null)?.detail;
    throw new ApiError(res.status, readDetail(detail, describeStatus(res.status)));
  }

  return json as T;
}

export const api = {
  get: <T>(path: string, options?: RequestOptions) => request<T>(path, { ...options, method: "GET" }),
  post: <T>(path: string, body?: unknown, options?: RequestOptions) =>
    request<T>(path, { ...options, method: "POST", body }),
  put: <T>(path: string, body?: unknown, options?: RequestOptions) =>
    request<T>(path, { ...options, method: "PUT", body }),
  patch: <T>(path: string, body?: unknown, options?: RequestOptions) =>
    request<T>(path, { ...options, method: "PATCH", body }),
  delete: <T>(path: string, options?: RequestOptions) => request<T>(path, { ...options, method: "DELETE" }),
};
