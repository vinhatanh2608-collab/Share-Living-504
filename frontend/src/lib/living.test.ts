import { describe, expect, it } from "vitest";
import { localDate, mergeChatItems, realtimeUpdate, type ChatItem } from "./living";

describe("Shared Living desktop contract", () => {
  it("uses the same household day as the backend across the UTC boundary", () => {
    expect(localDate(new Date("2026-01-01T16:59:00Z"))).toBe("2026-01-01");
    expect(localDate(new Date("2026-01-01T17:00:00Z"))).toBe("2026-01-02");
  });

  it.each(["group_join_requested", "group_membership_updated", "group_debt_reminder",
    "group_proof_submitted", "PROOF_VERIFIED"])("refreshes and surfaces %s", type => {
    expect(realtimeUpdate({ type, group_id: 1 })?.notice).toEqual(expect.any(String));
  });

  it("refreshes after chat or reconnect and ignores heartbeats and malformed events", () => {
    for (const type of ["group_chat", "connected", "resync"]) expect(realtimeUpdate({ type })).toEqual({ notice: undefined });
    for (const event of [null, {}, { type: "heartbeat" }, { type: "constructor" }]) expect(realtimeUpdate(event)).toBeUndefined();
  });

  it("keeps older messages and updates existing cards without duplicating them", () => {
    const proof: ChatItem = { id: "proof:1", kind: "PAYMENT_PROOF", created_at: "2026-01-01T02:00:00Z",
      sender_id: 1, creditor_id: 2, proof_id: 1, status: "PENDING" };
    const earlier: ChatItem = { id: "message:1", kind: "TEXT", created_at: "2026-01-01T08:00:00+07:00",
      sender_id: 1, sender_name: "An", text: "Xin chào" };
    const updated = { ...proof, status: "PAID" };
    expect(mergeChatItems([proof, earlier], [updated])).toEqual([earlier, updated]);
  });
});
