import { AxiosError, AxiosHeaders } from "axios";
import { afterEach, describe, expect, it, vi } from "vitest";
import { explain, streamAdvisor } from "./api";

function failure(status: number, retryAfter?: string) {
  const config = { headers: new AxiosHeaders() };
  return new AxiosError("Request failed", undefined, config, undefined, {
    config, status, statusText: "", headers: retryAfter ? new AxiosHeaders({ "Retry-After": retryAfter }) : new AxiosHeaders(),
    data: { detail: "Technical server message" },
  });
}

describe("service errors", () => {
  it("explains an oversized upload in Vietnamese", () => {
    expect(explain(failure(413))).toContain("Tệp tải lên quá lớn");
  });

  it("uses Retry-After when available and gives generic guidance otherwise", () => {
    expect(explain(failure(429, "12"))).toContain("đợi 12 giây");
    expect(explain(failure(429))).toContain("đợi một lúc");
  });

  it("explains temporary service overload in Vietnamese", () => {
    expect(explain(failure(503))).toContain("Dịch vụ đang bận");
  });
});

describe("advisor stream", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("delivers text and finalizes when the done event arrives before transport close", async () => {
    const cancel = vi.fn();
    const encoder = new TextEncoder();
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(encoder.encode('event: text\ndata: {"text":"Xin '));
        controller.enqueue(encoder.encode('chào"}\n\nevent: done\ndata: {"id":"1"}\n\n'));
      },
      cancel,
    });
    vi.stubGlobal("fetch", vi.fn(async () => new Response(body, { headers: { "Content-Type": "text/event-stream" } })));
    const receive = vi.fn();
    await streamAdvisor({ text: "Chào" }, new AbortController().signal, receive);
    expect(receive.mock.calls).toEqual([["text", { text: "Xin chào" }], ["done", { id: "1" }]]);
    expect(cancel).toHaveBeenCalledOnce();
  });
});
