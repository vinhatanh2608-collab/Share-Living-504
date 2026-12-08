import axios, { AxiosHeaders } from "axios";
import { isTauri } from "@tauri-apps/api/core";
import { fetch as nativeFetch } from "@tauri-apps/plugin-http";
import { openUrl } from "@tauri-apps/plugin-opener";
import type { Ticket } from "../types/api";
import { safeDisplayUrl } from "./safeUrl";

const webOrigin =
  typeof window !== "undefined" && /^https?:$/.test(window.location.protocol)
    ? window.location.origin
    : "http://127.0.0.1:8000";
const loopback = ["localhost", "127.0.0.1", "[::1]"];
const remoteHttps =
  webOrigin.startsWith("https:") &&
  !loopback.includes(new URL(webOrigin).hostname);
function configuredEndpoint(value?: string) {
  const endpoint = value?.trim();
  if (!endpoint || import.meta.env.VITE_PUBLIC_PROXY === "1") return undefined;
  if (remoteHttps && loopback.includes(new URL(endpoint).hostname))
    return undefined;
  return endpoint;
}
export const baseUrl = (
  configuredEndpoint(import.meta.env.VITE_API_URL) ||
  `${isTauri() ? "http://127.0.0.1:8000" : webOrigin}/api/v1`
).replace(/\/+$/, "");
export function realtimeUrl() {
  const override = configuredEndpoint(import.meta.env.VITE_WS_URL);
  if (override) return override;
  const url = new URL("/ws", remoteHttps ? webOrigin : baseUrl);
  url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
  return url.href;
}
let access: string | null = null;
let unauthorized = () => {};
export function setAccess(token: string | null) {
  access = token;
}
export function onUnauthorized(fn: () => void) {
  unauthorized = fn;
}
const desktopFetch: typeof fetch = (input, init) =>
  nativeFetch(input, {
    ...init,
    headers:
      init?.headers ?? (input instanceof Request ? input.headers : undefined),
    signal:
      init?.signal ?? (input instanceof Request ? input.signal : undefined),
    maxRedirections: 0,
    connectTimeout: 8000,
  });
export const api = axios.create({
  baseURL: baseUrl,
  timeout: 12000,
  allowAbsoluteUrls: false,
  ...(isTauri() ? { adapter: "fetch", env: { fetch: desktopFetch } } : {}),
});
function validateApiUrl() {
  const url = new URL(baseUrl);
  if (
    url.username ||
    url.password ||
    url.search ||
    url.hash ||
    !(
      url.protocol === "https:" ||
      (url.protocol === "http:" &&
        ["localhost", "127.0.0.1"].includes(url.hostname))
    )
  ) {
    throw new Error("Use an HTTPS API URL for a remote server.");
  }
}
api.interceptors.request.use((c) => {
  validateApiUrl();
  if (access && c.url !== "/auth/login" && c.url !== "/auth/register")
    c.headers.Authorization = `Bearer ${access}`;
  return c;
});
api.interceptors.response.use(
  (r) => r,
  (error) => {
    if (
      error.response?.status === 401 &&
      access &&
      error.config?.headers?.get("Authorization") === `Bearer ${access}`
    )
      unauthorized();
    return Promise.reject(error);
  },
);
function serviceError(status?: number, retryAfter?: unknown) {
  if (status === 403) return "Bạn không có quyền thực hiện thao tác này.";
  if (status === 413)
    return "Tệp tải lên quá lớn. Hãy chọn ảnh nhỏ hơn hoặc nén ảnh rồi thử lại.";
  if (status === 429) {
    let seconds = 0;
    if (typeof retryAfter === "string" && retryAfter.trim()) {
      seconds = /^\d+$/.test(retryAfter.trim())
        ? Number(retryAfter)
        : Math.ceil((Date.parse(retryAfter) - Date.now()) / 1000);
    }
    return Number.isFinite(seconds) && seconds > 0
      ? `Bạn thao tác quá nhanh. Vui lòng đợi ${seconds} giây rồi thử lại.`
      : "Bạn thao tác quá nhanh. Vui lòng đợi một lúc rồi thử lại.";
  }
  if (status === 503) return "Dịch vụ đang bận. Vui lòng thử lại sau ít phút.";
}
export function explain(error: unknown) {
  if (axios.isAxiosError(error)) {
    const headers = error.response?.headers;
    const retryAfter =
      headers instanceof AxiosHeaders
        ? headers.get("Retry-After")
        : Object.entries(headers ?? {}).find(
            ([name]) => name.toLowerCase() === "retry-after",
          )?.[1];
    const message = serviceError(error.response?.status, retryAfter);
    if (message) return message;
    const detail: unknown = error.response?.data?.detail;
    const path = error.config?.url ?? "";
    if (path.startsWith("/groups") || path === "/users/me/bank-info") {
      if (detail === "Group fund balance cannot exceed 1,000,000,000,000 VND.")
        return "Số dư quỹ không được vượt quá 1.000.000.000.000 đồng.";
      if (detail === "Group fund balance cannot be negative.")
        return "Số dư quỹ không được âm.";
      if (
        detail ===
        "Payment total cannot exceed 1,000,000,000,000 VND. Select fewer debts."
      )
        return "Mỗi lần thanh toán tối đa 1.000.000.000.000 đồng. Hãy chọn ít khoản nợ hơn.";
      if (detail === "Group code not found")
        return "Không tìm thấy nhóm có mã mời này.";
      if (detail === "The creditor has not configured VietQR")
        return "Chủ nợ chưa thiết lập VietQR. Bạn vẫn có thể nộp ảnh xác minh.";
      if (detail === "Invalid receipt image")
        return "Ảnh biên lai không hợp lệ. Hãy chọn ảnh JPEG, PNG hoặc WebP khác.";
      switch (error.response?.status) {
        case 401:
          return "Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.";
        case 404:
          return "Không tìm thấy mục này hoặc bạn không còn quyền truy cập nhóm.";
        case 409:
          return "Dữ liệu đã thay đổi. Hãy tải lại thông tin nhóm rồi thử lại.";
        case 400:
        case 422:
          return "Thông tin chưa hợp lệ. Vui lòng kiểm tra lại dữ liệu đã nhập.";
        default:
          return "Không thể hoàn tất yêu cầu. Hãy kiểm tra kết nối và thử lại.";
      }
    }
    if (typeof detail === "string") return detail;
    if (error.response?.status === 422)
      return "Check the form values and try again.";
    if (!error.response)
      return "Could not reach the API. Check the connection and server URL.";
    return `Request failed (${error.response.status}).`;
  }
  return error instanceof Error ? error.message : "Something went wrong.";
}

export async function streamAdvisor(
  payload: object,
  signal: AbortSignal,
  receive: (event: string, data: unknown) => void,
) {
  validateApiUrl();
  const token = access;
  const response = await (isTauri() ? desktopFetch : fetch)(
    `${baseUrl}/ai-chat/stream`,
    {
      method: "POST",
      signal,
      credentials: "omit",
      redirect: "error",
      headers: {
        Accept: "text/event-stream",
        "Content-Type": "application/json",
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      body: JSON.stringify(payload),
    },
  );
  if (response.status === 401 && token && token === access) unauthorized();
  const remaining = response.headers.get("X-AI-Remaining-Quota");
  const limit = response.headers.get("X-AI-Daily-Limit");
  if (remaining !== null && limit !== null)
    receive("quota", { remaining: Number(remaining), limit: Number(limit) });
  if (response.status === 429 && remaining === "0")
    throw new Error(
      "Bạn đã dùng hết lượt hỏi Trợ lý hôm nay. Hãy thử lại vào ngày mai.",
    );
  if (!response.ok)
    throw new Error(
      serviceError(response.status, response.headers.get("Retry-After")) ??
        "Không thể mở cuộc trò chuyện. Vui lòng thử lại.",
    );
  if (
    !response.body ||
    !response.headers.get("content-type")?.startsWith("text/event-stream")
  )
    throw new Error("Phản hồi của Trợ lý không hợp lệ.");

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let pending = "";
  try {
    while (true) {
      const { value, done } = await reader.read();
      pending += decoder.decode(value, { stream: !done });
      const parts = pending.split(/\r?\n\r?\n/);
      pending = parts.pop() ?? "";
      for (const part of parts) {
        const name = /^event: (.+)$/m.exec(part)?.[1];
        const data = /^data: (.+)$/m.exec(part)?.[1];
        if (!name || !data) continue;
        receive(name, JSON.parse(data));
        if (name === "done") return;
      }
      if (done) break;
    }
    throw new Error(
      "Kết nối bị gián đoạn. Lịch sử đang được tải lại để kiểm tra kết quả.",
    );
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}

function safeObjectUrl(value: string) {
  const url = safeDisplayUrl(value);
  const storage = new URL(
    import.meta.env.VITE_STORAGE_URL?.trim() || "http://127.0.0.1:9000",
  );
  if (
    !url ||
    url.origin !== storage.origin ||
    !url.pathname.startsWith(storage.pathname.replace(/\/+$/, "") + "/")
  )
    throw new Error("Untrusted file URL.");
  if (
    import.meta.env.VITE_PUBLIC_PROXY === "1" &&
    url.origin === "http://127.0.0.1:9000"
  ) {
    const capability = /^#proxy=(\d+\.[a-f0-9]{64})$/.exec(url.hash)?.[1];
    if (!capability)
      throw new Error("H?y m? l?i bi?n lai ?? l?y li?n k?t m?i.");
    return `${webOrigin}/__receipt_storage/${capability}${url.pathname}${url.search}`;
  }
  return url.href;
}
export async function upload(ticket: Ticket, file: Blob) {
  const headers = new Headers(ticket.headers);
  headers.delete("Content-Length"); // Both transports derive Content-Length from the Blob bytes.
  const fetcher = isTauri() ? desktopFetch : fetch;
  const result = await fetcher(safeObjectUrl(ticket.url), {
    method: "PUT",
    body: file,
    headers,
    credentials: "omit",
    redirect: "error",
    signal: AbortSignal.timeout(45000),
  });
  if (!result.ok)
    throw new Error(
      serviceError(result.status, result.headers.get("Retry-After")) ??
        "Không thể tải ảnh lên. Vui lòng thử lại.",
    );
}
export async function getObject(url: string) {
  const result = await (isTauri() ? desktopFetch : fetch)(safeObjectUrl(url), {
    credentials: "omit",
    redirect: "error",
    signal: AbortSignal.timeout(20000),
  });
  if (!result.ok)
    throw new Error(
      serviceError(result.status, result.headers.get("Retry-After")) ??
        "Không thể tải ảnh biên nhận. Hãy mở lại để lấy liên kết mới.",
    );
  return result.blob();
}
export async function openDownload(url: string) {
  const target = safeObjectUrl(url);
  if (isTauri()) await openUrl(target);
  else window.open(target, "_blank", "noopener,noreferrer");
}
