import { describe, expect, it } from "vitest";
import {
  localDate,
  mergeChatItems,
  realtimeUpdate,
  type ChatItem,
} from "./living";
import {
  invalidateResources,
  resourceKey,
  useResourceInvalidation,
} from "../store/useResourceInvalidation";

describe("Shared Living desktop contract", () => {
  it("uses the same household day as the backend across the UTC boundary", () => {
    expect(localDate(new Date("2026-01-01T16:59:00Z"))).toBe("2026-01-01");
    expect(localDate(new Date("2026-01-01T17:00:00Z"))).toBe("2026-01-02");
  });

  it.each([
    "group_join_requested",
    "group_membership_updated",
    "group_debt_reminder",
    "group_proof_submitted",
    "PROOF_VERIFIED",
  ])("refreshes and surfaces %s", (type) => {
    expect(realtimeUpdate({ type, group_id: 1 })?.notice).toEqual(
      expect.any(String),
    );
  });

  it("resyncs after a missed event and ignores chat that is merged directly", () => {
    expect(realtimeUpdate({ type: "resync" })?.resources).toEqual(["*"]);
    for (const event of [
      null,
      {},
      { type: "group_chat", group_id: 1 },
      { type: "connected" },
      { type: "heartbeat" },
      { type: "constructor" },
    ])
      expect(realtimeUpdate(event)).toBeUndefined();
  });

  it("invalidates only the affected group resources", () => {
    const keys = realtimeUpdate({
      type: "group_chat",
      group_id: 7,
      message: { kind: "PAYMENT_PROOF" },
    })!.resources;
    expect(keys).toEqual(["debts:7", "proofs:7", "insights:7"]);
    useResourceInvalidation.setState({ versions: {}, epoch: 0 });
    invalidateResources(keys);
    const { versions } = useResourceInvalidation.getState();
    expect(versions[resourceKey("/groups/7/debts/simplified")!]).toBe(1);
    expect(versions[resourceKey("/groups/8/debts")!]).toBeUndefined();
    expect(versions[resourceKey("/groups/7/members")!]).toBeUndefined();
    expect(resourceKey("/analytics/summary?scope=personal")).toBeUndefined();
    expect(
      realtimeUpdate({ type: "group_debt_reminder", group_id: 7 })?.resources,
    ).toEqual([]);
    expect(
      realtimeUpdate({
        type: "group_chat",
        group_id: 7,
        draft_id: "x",
        status: "confirmed",
      })?.resources,
    ).toEqual(["expenses:7", "debts:7", "insights:7", "analytics"]);
    expect(
      realtimeUpdate({
        type: "group_expense_updated",
        group_id: 7,
        funded_by_pool: true,
      })?.resources,
    ).toContain("fund:7");
  });

  it("keeps older messages and updates existing cards without duplicating them", () => {
    const proof: ChatItem = {
      id: "proof:1",
      kind: "PAYMENT_PROOF",
      created_at: "2026-01-01T02:00:00Z",
      sender_id: 1,
      creditor_id: 2,
      proof_id: 1,
      status: "PENDING",
    };
    const earlier: ChatItem = {
      id: "message:1",
      kind: "TEXT",
      created_at: "2026-01-01T08:00:00+07:00",
      sender_id: 1,
      sender_name: "An",
      text: "Xin chào",
    };
    const updated = { ...proof, status: "PAID" };
    expect(mergeChatItems([proof, earlier], [updated])).toEqual([
      earlier,
      updated,
    ]);
  });
});
