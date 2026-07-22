import type {ApiEnvelope} from "./types";

const BASE = process.env.NEXT_PUBLIC_API_BASE_URL || "/api/v1";
const REQUEST_TIMEOUT_MS = 30_000;

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public body?: unknown,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

let csrfToken = "";
let csrfRequest: Promise<string> | null = null;

async function fetchCsrf(): Promise<string> {
  const response = await fetch(`${BASE}/auth/csrf`, {
    credentials: "include",
    cache: "no-store",
  });
  const body = await response.json().catch(() => null);
  const token = body?.data?.csrf_token;
  if (!response.ok || !token) {
    throw new ApiError(
      response.status,
      "CSRF_FETCH_FAILED",
      "Güvenlik oturumu oluşturulamadı.",
      body,
    );
  }
  csrfToken = token;
  return token;
}

function refreshCsrf(): Promise<string> {
  if (!csrfRequest) {
    csrfRequest = fetchCsrf().finally(() => {
      csrfRequest = null;
    });
  }
  return csrfRequest;
}

function debug(method: string, path: string, status: number, body: unknown) {
  if (process.env.NODE_ENV !== "production") {
    console.debug(`[api] ${method} ${path} -> ${status}`, body);
  }
}

async function request<T>(
  path: string,
  init: RequestInit = {},
  retried = false,
): Promise<T> {
  const method = (init.method || "GET").toUpperCase();
  const headers = new Headers(init.headers);
  if (init.body && !(init.body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
  }
  if (!["GET", "HEAD"].includes(method)) {
    headers.set("X-CSRF-Token", csrfToken || (await refreshCsrf()));
  }

  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
  try {
    const response = await fetch(`${BASE}${path}`, {
      ...init,
      headers,
      credentials: "include",
      cache: "no-store",
      signal: controller.signal,
    });
    if (response.status === 204) {
      debug(method, path, 204, null);
      return undefined as T;
    }

    const body = await response.json().catch(() => null);
    debug(method, path, response.status, body);
    if (response.status === 403 && body?.error?.code === "CSRF_FAILED" && !retried) {
      csrfToken = "";
      await refreshCsrf();
      return request<T>(path, init, true);
    }
    if (!response.ok) {
      throw new ApiError(
        response.status,
        body?.error?.code || "REQUEST_FAILED",
        body?.error?.message || "İstek tamamlanamadı.",
        body,
      );
    }
    if (!body?.success) {
      throw new ApiError(
        response.status,
        "INVALID_RESPONSE",
        "API geçersiz yanıt döndürdü.",
        body,
      );
    }
    return (body as ApiEnvelope<T>).data;
  } catch (error) {
    if (error instanceof ApiError) throw error;
    if (error instanceof DOMException && error.name === "AbortError") {
      throw new ApiError(408, "REQUEST_TIMEOUT", "İstek zaman aşımına uğradı.");
    }
    throw new ApiError(0, "NETWORK_ERROR", "Sunucuya ulaşılamadı.");
  } finally {
    clearTimeout(timeout);
  }
}

export const api = {
  get: <T>(path: string) => request<T>(path),
  post: <T>(path: string, body?: unknown) =>
    request<T>(path, {
      method: "POST",
      body: body === undefined ? undefined : JSON.stringify(body),
    }),
  put: <T>(path: string, body: unknown) =>
    request<T>(path, {method: "PUT", body: JSON.stringify(body)}),
  patch: <T>(path: string, body: unknown) =>
    request<T>(path, {method: "PATCH", body: JSON.stringify(body)}),
  delete: <T>(path: string) => request<T>(path, {method: "DELETE"}),
  upload: <T>(file: File) => {
    const form = new FormData();
    form.append("pdf_file", file);
    return request<T>("/document-jobs", {method: "POST", body: form});
  },
  resetSession: () => {
    csrfToken = "";
    csrfRequest = null;
  },
};
