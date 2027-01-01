import type { ApiErrorEnvelope } from "./types";

/**
 * API クライアント。
 *
 * ここが担うのは 3 つだけである。
 *   1. CSRF トークンを状態変更リクエストへ自動で付ける
 *   2. エラー応答を `ApiError` へ変換する（表示の判断は lib/errors.ts）
 *   3. 401 を検出したら通知する（ログイン画面への遷移は呼び出し側の責務）
 *
 * fetch のラッパを 1 枚に閉じるのは、CSRF ヘッダの付与を各画面に書かせない
 * ためである。1 箇所でも忘れると 403 CSRF_FAILED になり、原因が分かりにくい。
 */

const CSRF_COOKIE = "gtfs_csrf";
const CSRF_HEADER = "X-CSRF-Token";

const SAFE_METHODS = new Set(["GET", "HEAD", "OPTIONS"]);

/** サーバが返した統一エラーを表す例外。 */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: unknown;
  readonly requestId: string | undefined;

  constructor(
    status: number,
    code: string,
    message: string,
    details?: unknown,
    requestId?: string,
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = details;
    this.requestId = requestId;
  }

  /** 型ガード。`catch` した値が API エラーかを判定する。 */
  static is(value: unknown): value is ApiError {
    return value instanceof ApiError;
  }
}

/**
 * ネットワーク到達不能。サーバが応答しなかった場合。
 *
 * `ApiError` と区別するのは、表示すべきメッセージと取るべき対処が違うためで
 * ある（再試行を促すか、入力を直させるか）。
 */
export class NetworkError extends Error {
  constructor(cause?: unknown) {
    super("サーバに接続できません。ネットワークを確認して再試行してください。");
    this.name = "NetworkError";
    this.cause = cause;
  }
}

function readCookie(name: string): string | null {
  const prefix = `${name}=`;
  for (const part of document.cookie.split(";")) {
    const trimmed = part.trim();
    if (trimmed.startsWith(prefix)) {
      return decodeURIComponent(trimmed.slice(prefix.length));
    }
  }
  return null;
}

/** 401 を観測したときに呼ばれるハンドラ。router 側で登録する。 */
type UnauthorizedHandler = () => void;
let onUnauthorized: UnauthorizedHandler | null = null;

export function setUnauthorizedHandler(
  handler: UnauthorizedHandler | null,
): void {
  onUnauthorized = handler;
}

interface RequestOptions {
  method?: string;
  body?: unknown;
  /** クエリパラメータ。undefined と null の値は送らない。 */
  query?: Record<string, string | number | boolean | null | undefined>;
  signal?: AbortSignal;
  /** 401 を検出しても通知しない（ログイン状態の確認など）。 */
  silentUnauthorized?: boolean;
}

function buildUrl(path: string, query: RequestOptions["query"]): string {
  if (!query) return path;

  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value === null || value === undefined || value === "") continue;
    params.append(key, String(value));
  }
  const serialized = params.toString();
  return serialized ? `${path}?${serialized}` : path;
}

export async function request<T>(
  path: string,
  options: RequestOptions = {},
): Promise<T> {
  const method = (options.method ?? "GET").toUpperCase();
  const headers = new Headers({ Accept: "application/json" });

  // FormData のときは Content-Type を設定しない。**境界文字列付きの
  // multipart/form-data はブラウザが組み立てる**ので、こちらで固定すると
  // サーバがボディを解釈できなくなる。
  const isFormData = options.body instanceof FormData;
  if (options.body !== undefined && !isFormData) {
    headers.set("Content-Type", "application/json");
  }

  if (!SAFE_METHODS.has(method)) {
    const csrfToken = readCookie(CSRF_COOKIE);
    if (csrfToken) {
      headers.set(CSRF_HEADER, csrfToken);
    }
    // トークンが無い場合もリクエストは送る。サーバが 403 CSRF_FAILED を返し、
    // 「再読み込みを促す」表示になる。ここで送信を止めると、原因が
    // 分からないまま操作が無反応になる。
  }

  let response: Response;
  try {
    response = await fetch(buildUrl(path, options.query), {
      method,
      headers,
      // セッション Cookie を送るために必須。
      credentials: "same-origin",
      body:
        options.body === undefined
          ? null
          : isFormData
            ? (options.body as FormData)
            : JSON.stringify(options.body),
      ...(options.signal ? { signal: options.signal } : {}),
    });
  } catch (cause) {
    if (cause instanceof DOMException && cause.name === "AbortError")
      throw cause;
    throw new NetworkError(cause);
  }

  if (response.status === 204) {
    return undefined as T;
  }

  const isJson =
    response.headers.get("content-type")?.includes("application/json") ?? false;
  const payload: unknown = isJson
    ? await response.json()
    : await response.text();

  if (!response.ok) {
    const envelope = payload as Partial<ApiErrorEnvelope>;
    const error = envelope.error;

    if (response.status === 401 && !options.silentUnauthorized) {
      onUnauthorized?.();
    }

    throw new ApiError(
      response.status,
      error?.code ?? "UNKNOWN_ERROR",
      error?.message ?? "予期しないエラーが発生しました。",
      error?.details,
      error?.request_id ?? response.headers.get("X-Request-ID") ?? undefined,
    );
  }

  return payload as T;
}

export const api = {
  get: <T>(path: string, options?: Omit<RequestOptions, "method" | "body">) =>
    request<T>(path, { ...options, method: "GET" }),

  post: <T>(
    path: string,
    body?: unknown,
    options?: Omit<RequestOptions, "method" | "body">,
  ) => request<T>(path, { ...options, method: "POST", body }),

  patch: <T>(
    path: string,
    body?: unknown,
    options?: Omit<RequestOptions, "method" | "body">,
  ) => request<T>(path, { ...options, method: "PATCH", body }),

  put: <T>(
    path: string,
    body?: unknown,
    options?: Omit<RequestOptions, "method" | "body">,
  ) => request<T>(path, { ...options, method: "PUT", body }),

  delete: <T>(
    path: string,
    options?: Omit<RequestOptions, "method" | "body">,
  ) => request<T>(path, { ...options, method: "DELETE" }),
};

/**
 * ファイルを生成系エンドポイントからダウンロードする（PDF 等）。
 *
 * **GET は `<a href>` で済む**（ブラウザがそのままダウンロードする）。これが
 * 必要なのは POST で条件を送って生成する場合（マイ時刻表など）で、`<a>` は
 * 本文を送れないため、fetch で取ってから Blob をダウンロードさせる。
 */
export async function downloadFile(
  path: string,
  options: { method?: "GET" | "POST"; body?: unknown; filename: string },
): Promise<void> {
  const method = options.method ?? "GET";
  const headers = new Headers();
  if (options.body !== undefined)
    headers.set("Content-Type", "application/json");
  if (!SAFE_METHODS.has(method)) {
    const csrfToken = readCookie(CSRF_COOKIE);
    if (csrfToken) headers.set(CSRF_HEADER, csrfToken);
  }

  const response = await fetch(path, {
    method,
    headers,
    credentials: "same-origin",
    body: options.body === undefined ? null : JSON.stringify(options.body),
  });

  if (!response.ok) {
    const isJson =
      response.headers.get("content-type")?.includes("application/json") ??
      false;
    const envelope = (
      isJson ? await response.json() : null
    ) as Partial<ApiErrorEnvelope> | null;
    const error = envelope?.error;
    throw new ApiError(
      response.status,
      error?.code ?? "UNKNOWN_ERROR",
      error?.message ?? "ダウンロードに失敗しました。",
      error?.details,
      error?.request_id ?? response.headers.get("X-Request-ID") ?? undefined,
    );
  }

  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = options.filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}
