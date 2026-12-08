import { create } from "zustand";

const membership = ["groups", "members", "analytics"];
const finance = ["expenses", "debts", "insights", "analytics"];
const eventSlices = new Map<string, string[]>([
  ["group_join_requested", ["groups", "members"]],
  ["group_membership_updated", membership],
]);

export function eventResources(
  type: string,
  groupId: unknown,
  detail?: "expense" | "funded" | "proof",
): string[] {
  if (type === "resync") return ["*"];
  if (
    typeof groupId !== "number" ||
    !Number.isSafeInteger(groupId) ||
    groupId <= 0
  )
    return [];
  const slices =
    detail === "funded"
      ? [...finance, "fund"]
      : detail === "expense"
        ? finance
        : detail === "proof"
          ? ["debts", "proofs", "insights"]
          : (eventSlices.get(type) ?? []);
  return slices.map((slice) =>
    slice === "groups" || slice === "analytics" ? slice : `${slice}:${groupId}`,
  );
}

export function resourceKey(path: string | null) {
  if (!path) return;
  if (path === "/groups") return "groups";
  if (path.startsWith("/analytics/summary?")) {
    return new URLSearchParams(path.split("?")[1]).get("scope") === "personal"
      ? undefined
      : "analytics";
  }
  const match =
    /^\/groups\/(\d+)\/(members|expenses|debts|proofs|fund|advisor\/insights)(?:[/?]|$)/.exec(
      path,
    );
  if (match)
    return `${match[2] === "advisor/insights" ? "insights" : match[2]}:${match[1]}`;
}

export const useResourceInvalidation = create<{
  epoch: number;
  versions: Record<string, number>;
}>(() => ({
  epoch: 0,
  versions: {},
}));

export function invalidateResources(keys: string[]) {
  if (!keys.length) return;
  useResourceInvalidation.setState(({ epoch, versions }) => {
    if (keys.includes("*")) return { epoch: epoch + 1, versions: {} };
    const next = { ...versions };
    for (const key of keys) next[key] = (next[key] ?? 0) + 1;
    return { versions: next };
  });
}
