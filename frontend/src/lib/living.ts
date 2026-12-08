import { useEffect, useState } from "react";
import { api, explain } from "./api";
import {
  eventResources,
  resourceKey,
  useResourceInvalidation,
} from "../store/useResourceInvalidation";

export const MAX_VND = 10 ** 12;
export const categories = [
  "FOOD",
  "TRANSPORT",
  "HOUSING",
  "STUDY",
  "ENTERTAINMENT",
  "OTHER",
] as const;
export type Category = (typeof categories)[number];
export type Group = {
  id: number;
  name: string;
  code: string | null;
  role: "OWNER" | "MEMBER";
  status: "PENDING" | "APPROVED" | "REJECTED";
  qr_ready: boolean;
  auto_monthly_reminder?: boolean | null;
  reminder_hour?: number | null;
  last_reminded_period?: string | null;
};
export type Bank = {
  bank_bin: string;
  bank_account_no: string;
  bank_account_name: string;
};
export type Member = {
  id: number;
  name: string;
  status: Group["status"];
  qr: Bank | null;
};
export type Debt = {
  id: number;
  title: string;
  amount: number;
  status: "UNPAID" | "PENDING" | "PAID";
  debtor_id: number;
  creditor_id: number;
  proof_id: number | null;
  overdue: boolean;
};
export type ChatItem = { id: string; created_at: string; sender_id: number } & (
  | {
      kind: "expense_draft";
      draft_id: string;
      status: "pending" | "confirmed" | "cancelled";
      preview: {
        title: string;
        total_amount: number;
        participants: {
          user_id: number;
          name: string;
          status: "paid" | "unpaid" | "excluded";
          paid_amount: number;
        }[];
      };
    }
  | { kind: "TEXT"; sender_name: string; text: string }
  | { kind: "DEBT_REMINDER"; sender_name: string; debtor_ids?: number[] | null }
  | {
      kind: "MONTHLY_REMINDER";
      title?: string | null;
      period?: string | null;
      total_amount?: number | null;
      transfers?:
        | {
            debtor_id: number;
            debtor_name?: string | null;
            creditor_id: number;
            creditor_name?: string | null;
            amount: number;
          }[]
        | null;
    }
  | {
      kind: "PAYMENT_PROOF";
      proof_id: number;
      creditor_id: number;
      status: string;
    }
);
export type GroupChatEvent = { type: "group_chat"; group_id: number } & (
  | { message: ChatItem }
  | { draft_id: string; status: "confirmed" | "cancelled" }
);

export function mergeChatItems(
  previous: ChatItem[] | undefined,
  updates: ChatItem[],
) {
  const byId = new Map(previous?.map((item) => [item.id, item]));
  for (const item of updates) byId.set(item.id, item);
  return [...byId.values()].sort(
    (a, b) =>
      Date.parse(a.created_at) - Date.parse(b.created_at) ||
      a.id.localeCompare(b.id),
  );
}
export type Budget = {
  category: Category;
  monthly_limit: number;
  spent: number;
};
export type BudgetAction = Omit<Budget, "spent"> & {
  type: "apply_budget";
  month: string;
};
export type Summary = {
  personal: number;
  group: number;
  income: number;
  owed: number;
  owing: number;
  overdue: number;
  month: string;
  budgets: Budget[];
  categories: { category: Category; amount: number; percentage: number }[];
  trend: { date: string; spending: number; budget: number }[];
};
export type Advice = {
  prompt: string;
  reply: string;
  source: "local" | "provider";
  quick_actions: BudgetAction[];
  metrics: { personal: number; group: number; overdue: number };
};

export const vnd = (amount: number) =>
  new Intl.NumberFormat("vi-VN", { style: "currency", currency: "VND" }).format(
    amount,
  );
const dateFormat = new Intl.DateTimeFormat("en-CA", {
  timeZone: "Asia/Ho_Chi_Minh",
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
});
export function localDate(date = new Date()) {
  const parts = Object.fromEntries(
    dateFormat.formatToParts(date).map((part) => [part.type, part.value]),
  );
  return `${parts.year}-${parts.month}-${parts.day}`;
}

const eventNotices: ReadonlyMap<string, string> = new Map([
  ["group_join_requested", "Có yêu cầu tham gia nhóm mới"],
  ["group_membership_updated", "Đã cập nhật thành viên nhóm"],
  ["group_debt_reminder", "Bạn nhận được lời nhắc thanh toán"],
  ["group_proof_submitted", "Có biên lai mới chờ duyệt"],
  ["PROOF_VERIFIED", "Chủ nợ đã xử lý biên lai của bạn"],
]);
export function realtimeUpdate(event: unknown) {
  if (
    typeof event !== "object" ||
    event === null ||
    !("type" in event) ||
    typeof event.type !== "string"
  )
    return;
  const notice = eventNotices.get(event.type);
  const message = "message" in event ? event.message : undefined;
  const expense =
    event.type === "group_expense_updated" ||
    (event.type === "group_chat" &&
      "draft_id" in event &&
      "status" in event &&
      event.status === "confirmed");
  const proof =
    event.type === "group_chat" &&
    typeof message === "object" &&
    message !== null &&
    "kind" in message &&
    message.kind === "PAYMENT_PROOF";
  const resources = eventResources(
    event.type,
    "group_id" in event ? event.group_id : undefined,
    expense
      ? "funded_by_pool" in event && event.funded_by_pool === true
        ? "funded"
        : "expense"
      : proof
        ? "proof"
        : undefined,
  );
  if (notice || resources.length) return { notice, resources };
}

export function useResource<T>(
  path: string | null,
  revision = 0,
  merge?: (previous: T | undefined, incoming: T) => T,
) {
  const key = resourceKey(path);
  const epoch = useResourceInvalidation((state) => state.epoch);
  const version = useResourceInvalidation((state) =>
    key ? (state.versions[key] ?? 0) : 0,
  );
  const [data, setData] = useState<T>();
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(Boolean(path));
  useEffect(() => {
    if (!path) {
      setData(undefined);
      setError("");
      setLoading(false);
      return;
    }
    const controller = new AbortController();
    setLoading(true);
    setError("");
    api
      .get<T>(path, { signal: controller.signal })
      .then((response) => {
        if (!controller.signal.aborted)
          setData((previous) =>
            merge ? merge(previous, response.data) : response.data,
          );
      })
      .catch((error) => {
        if (!controller.signal.aborted) setError(explain(error));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [path, revision, merge, epoch, version]);
  return { data, error, loading, setData };
}

export function useAction(onSuccess?: () => void) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function run(action: () => Promise<unknown>) {
    if (busy) return false;
    setBusy(true);
    setError("");
    try {
      await action();
      onSuccess?.();
      return true;
    } catch (error) {
      setError(explain(error));
      return false;
    } finally {
      setBusy(false);
    }
  }
  return { busy, error, run };
}
