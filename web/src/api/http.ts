/**
 * HTTP 客户端：统一附加 Bearer token、处理统一响应封装与 401 刷新。
 *
 * 规则（04.API接口设计.md §3）：
 * - access token 仅存内存，由 auth store 通过 registerAuthBridge 注入；
 * - 401 时单飞（single-flight）refresh 一次并重试原请求一次；
 * - refresh 失败触发 onAuthFailure（清空凭据并跳登录）；
 * - 业务失败按 code !== 200 抛 ApiRequestError，message 展示给用户。
 */
import type { ApiEnvelope, ApiFieldError } from "api-types";

export class ApiRequestError extends Error {
  readonly code: number;
  readonly errors?: ApiFieldError[];
  readonly context?: Record<string, unknown> | null;

  constructor(
    code: number,
    message: string,
    errors?: ApiFieldError[],
    context?: Record<string, unknown> | null,
  ) {
    super(message);
    this.name = "ApiRequestError";
    this.code = code;
    this.errors = errors;
    this.context = context;
  }
}

interface AuthBridge {
  getAccessToken: () => string | null;
  setAccessToken: (token: string) => void;
  onAuthFailure: () => void;
}

let bridge: AuthBridge = {
  getAccessToken: () => null,
  setAccessToken: () => undefined,
  onAuthFailure: () => undefined,
};

/** auth store 初始化时注册 token 桥接，避免循环依赖。 */
export function registerAuthBridge(next: AuthBridge): void {
  bridge = next;
}

let refreshPromise: Promise<boolean> | null = null;

async function doRefresh(): Promise<boolean> {
  try {
    const response = await fetch("/api/v1/auth/refresh", {
      method: "POST",
      credentials: "include",
    });
    if (!response.ok) {
      return false;
    }
    const body = (await response.json()) as ApiEnvelope<{ access_token: string }>;
    if (body.code !== 200 || !body.data?.access_token) {
      return false;
    }
    bridge.setAccessToken(body.data.access_token);
    return true;
  } catch {
    return false;
  }
}

/**
 * 单飞刷新：同一时刻并发的多个 401 只触发一次 refresh 请求。
 * 返回 true 表示拿到了新的 access token。
 */
export function refreshAccessToken(): Promise<boolean> {
  if (!refreshPromise) {
    refreshPromise = doRefresh().finally(() => {
      refreshPromise = null;
    });
  }
  return refreshPromise;
}

async function parseEnvelope(response: Response): Promise<ApiEnvelope> {
  try {
    return (await response.json()) as ApiEnvelope;
  } catch {
    return { code: response.status, message: "服务响应格式异常" };
  }
}

const AUTH_PATH_PATTERN = /^\/api\/v1\/auth\/(login|refresh|logout)/;

export interface RequestOptions extends RequestInit {
  /** 内部重试标记；业务代码不需要传入。 */
  __retried?: boolean;
}

export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const headers = new Headers(options.headers);
  if (options.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const token = bridge.getAccessToken();
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }

  const response = await fetch(path, {
    ...options,
    headers,
    credentials: options.credentials ?? "same-origin",
  });

  // 401 → 单飞 refresh 一次并重试原请求一次；认证接口自身不做重试。
  if (
    response.status === 401 &&
    !options.__retried &&
    !AUTH_PATH_PATTERN.test(path)
  ) {
    const refreshed = await refreshAccessToken();
    if (refreshed) {
      return request<T>(path, { ...options, __retried: true });
    }
    bridge.onAuthFailure();
    throw new ApiRequestError(401, "登录已失效，请重新登录");
  }

  const body = await parseEnvelope(response);
  const code = typeof body.code === "number" ? body.code : response.status;
  if (response.ok && code === 200) {
    return body.data as T;
  }
  throw new ApiRequestError(code, body.message || "请求失败", body.errors, body.context);
}

export function get<T>(path: string): Promise<T> {
  return request<T>(path, { method: "GET" });
}

export function post<T>(
  path: string,
  body?: unknown,
  extraHeaders: Record<string, string> = {},
): Promise<T> {
  return request<T>(path, {
    method: "POST",
    body: body === undefined ? undefined : JSON.stringify(body),
    headers: extraHeaders,
  });
}
