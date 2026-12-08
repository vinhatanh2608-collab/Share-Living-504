import { lazy, Suspense, useRef, useState, type FormEvent } from "react";
import { api } from "../lib/api";
import {
  categories,
  localDate,
  type Group,
  type Member,
  type Summary,
  useAction,
  useResource,
  vnd,
} from "../lib/living";

const CategoryChart = lazy(() => import("../components/charts/CategoryChart"));
const BudgetChart = lazy(() => import("../components/charts/BudgetChart"));
const ShareChart = lazy(() => import("../components/charts/ShareChart"));
const chartLabels = {
  category: "Spending by category",
  budget: "Spending and budget",
  shares: "Personal spending and group share",
};
type Chart = keyof typeof chartLabels;

function ChartSkeleton() {
  return (
    <div role="status" aria-label="Loading chart">
      <svg width="100%" height="240" viewBox="0 0 420 240" aria-hidden="true">
        <g fill="currentColor" opacity=".12">
          <rect x="45" y="110" width="60" height="100" rx="6" />
          <rect x="135" y="55" width="60" height="155" rx="6" />
          <rect x="225" y="80" width="60" height="130" rx="6" />
          <rect x="315" y="30" width="60" height="180" rx="6" />
        </g>
      </svg>
    </div>
  );
}
type Entry = {
  id: number;
  category: string;
  note: string;
  type: "EXPENSE" | "INCOME";
  amount: number;
  spent_at: string;
};
type Shared = { id: number; title: string; category: string; amount: number };

function CategorySelect() {
  return (
    <label>
      Category
      <select name="category">
        {categories.map((category) => (
          <option key={category}>{category}</option>
        ))}
      </select>
    </label>
  );
}

export default function OverviewAnalyticsPage({
  group,
  revision,
  reload,
  configure,
  userId,
}: {
  group?: Group;
  revision: number;
  reload: () => void;
  configure: () => void;
  userId: number;
}) {
  const [period, setPeriod] = useState("month");
  const [scope, setScope] = useState("combined");
  const [chart, setChart] = useState<Chart>("category");
  const activeChart =
    chart === "shares" && scope !== "combined" ? "category" : chart;
  const [custom, setCustom] = useState(false);
  const [selected, setSelected] = useState<number[]>([]);
  const [editing, setEditing] = useState<Entry>();
  const pending = useRef<{ body: string; id: string }>();
  const pendingPersonal = useRef<{ body: string; id: string }>();
  const report = useResource<Summary>(
    `/analytics/summary?period=${period}&scope=${scope}`,
    revision,
  );
  const personal = useResource<Entry[]>("/personal-expenses", revision);
  const directory = useResource<Member[]>(
    group ? `/groups/${group.id}/members` : null,
    revision,
  );
  const shared = useResource<Shared[]>(
    group ? `/groups/${group.id}/expenses` : null,
    revision,
  );
  const action = useAction(reload);
  const summary = report.data;
  const eligible =
    directory.data?.filter(
      (member) => member.status === "APPROVED" && member.qr,
    ) ?? [];

  function personalSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = Object.fromEntries(new FormData(form));
    const payload = { ...data, amount: Number(data.amount) };
    void action.run(async () => {
      if (editing) await api.put(`/personal-expenses/${editing.id}`, payload);
      else {
        const body = JSON.stringify(payload);
        if (pendingPersonal.current?.body !== body)
          pendingPersonal.current = { body, id: crypto.randomUUID() };
        await api.post("/personal-expenses", payload, {
          headers: { "Idempotency-Key": pendingPersonal.current.id },
        });
        pendingPersonal.current = undefined;
      }
      setEditing(undefined);
      form.reset();
    });
  }

  function groupSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!group || !selected.length) return;
    const form = event.currentTarget;
    const fields = new FormData(form);
    const payload = {
      title: fields.get("title"),
      category: fields.get("category"),
      amount: Number(fields.get("amount")),
      participants: selected,
      custom_shares: custom
        ? Object.fromEntries(
            selected.map((id) => [id, Number(fields.get(`share-${id}`))]),
          )
        : null,
    };
    const body = JSON.stringify(payload);
    if (pending.current?.body !== body)
      pending.current = { body, id: crypto.randomUUID() };
    const request_id = pending.current.id;
    void action.run(async () => {
      await api.post(`/groups/${group.id}/expenses`, {
        ...payload,
        request_id,
      });
      pending.current = undefined;
      setSelected([]);
      form.reset();
    });
  }

  function budgetSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    void action.run(async () => {
      await api.put("/budgets", {
        category: data.get("category"),
        monthly_limit: Number(data.get("monthly_limit")),
        month: `${data.get("month")}-01`,
      });
      form.reset();
    });
  }

  return (
    <section className="living-stack">
      <header className="living-heading">
        <h1>Spending overview</h1>
        <div className="living-buttons">
          <label>
            Range{" "}
            <select value={period} onChange={(e) => setPeriod(e.target.value)}>
              <option value="week">Last 7 days</option>
              <option value="month">This month</option>
              <option value="year">This year</option>
            </select>
          </label>
          <label>
            Scope{" "}
            <select value={scope} onChange={(e) => setScope(e.target.value)}>
              <option value="combined">Combined</option>
              <option value="personal">Personal</option>
              <option value="group">Group shares</option>
            </select>
          </label>
        </div>
      </header>
      {[
        report.error,
        action.error,
        personal.error,
        directory.error,
        shared.error,
      ]
        .filter(Boolean)
        .map((error, i) => (
          <p key={i} role="alert" className="error">
            {error}
          </p>
        ))}
      {report.loading && !summary && (
        <p role="status">Loading spending overview…</p>
      )}
      {summary && (
        <>
          <div className="living-metrics">
            {(
              [
                ["Personal spending", summary.personal],
                ["Group share", summary.group],
                ["Income", summary.income],
                ["I owe", summary.owing],
                ["Owed to me", summary.owed],
              ] as const
            ).map(([label, value]) => (
              <div className="living-card" key={label}>
                <p>{label}</p>
                <strong>{vnd(value)}</strong>
              </div>
            ))}
          </div>
          <section className="living-card">
            <label>
              Chart{" "}
              <select
                value={activeChart}
                onChange={(event) => setChart(event.target.value as Chart)}
              >
                <option value="category">{chartLabels.category}</option>
                <option value="budget">{chartLabels.budget}</option>
                {scope === "combined" && (
                  <option value="shares">{chartLabels.shares}</option>
                )}
              </select>
            </label>
            <h2>{chartLabels[activeChart]}</h2>
            <Suspense fallback={<ChartSkeleton />}>
              {activeChart === "category" &&
                (summary.categories.length ? (
                  <CategoryChart categories={summary.categories} />
                ) : (
                  <p>No spending in this range.</p>
                ))}
              {activeChart === "budget" && (
                <BudgetChart trend={summary.trend} />
              )}
              {activeChart === "shares" && (
                <ShareChart personal={summary.personal} group={summary.group} />
              )}
            </Suspense>
          </section>
          {!!summary.budgets.length && (
            <div className="living-card">
              <h2>Monthly limits</h2>
              {summary.budgets.map((row) => (
                <div className="living-budget" key={row.category}>
                  <label>
                    {row.category} · {vnd(row.spent)} of{" "}
                    {vnd(row.monthly_limit)}
                    <progress
                      value={Math.min(row.spent, row.monthly_limit)}
                      max={row.monthly_limit}
                    />
                  </label>
                </div>
              ))}
            </div>
          )}
        </>
      )}
      <div className="living-grid">
        <form
          className="living-card form"
          key={editing?.id ?? "new"}
          onSubmit={personalSubmit}
        >
          <h2>
            {editing ? "Edit personal transaction" : "Personal transaction"}
          </h2>
          <label>
            Type
            <select name="type" defaultValue={editing?.type}>
              <option>EXPENSE</option>
              <option>INCOME</option>
            </select>
          </label>
          <label>
            Category
            <select name="category" defaultValue={editing?.category}>
              {categories.map((category) => (
                <option key={category}>{category}</option>
              ))}
            </select>
          </label>
          <label>
            Amount (VND)
            <input
              name="amount"
              type="number"
              required
              min={1}
              max={10 ** 12}
              defaultValue={editing?.amount}
            />
          </label>
          <label>
            Date
            <input
              name="spent_at"
              type="date"
              required
              defaultValue={editing?.spent_at ?? localDate()}
            />
          </label>
          <label>
            Note
            <input name="note" maxLength={250} defaultValue={editing?.note} />
          </label>
          <button className="primary" disabled={action.busy}>
            Save transaction
          </button>
          {editing && (
            <button
              type="button"
              className="secondary"
              onClick={() => setEditing(undefined)}
            >
              Cancel
            </button>
          )}
        </form>
        <form className="living-card form" onSubmit={budgetSubmit}>
          <h2>Set a monthly limit</h2>
          <CategorySelect />
          <label>
            Limit (VND)
            <input
              name="monthly_limit"
              type="number"
              required
              min={1}
              max={10 ** 12}
            />
          </label>
          <label>
            Month
            <input
              name="month"
              type="month"
              required
              defaultValue={localDate().slice(0, 7)}
            />
          </label>
          <button className="primary" disabled={action.busy}>
            Save limit
          </button>
        </form>
      </div>
      <div className="living-card">
        <h2>Recent personal transactions</h2>
        {personal.data?.map((entry) => (
          <div className="living-row" key={entry.id}>
            <span>
              {entry.note || entry.category} · {entry.spent_at} ·{" "}
              {entry.type === "INCOME" ? "+" : "−"}
              {vnd(entry.amount)}
            </span>
            <div className="living-buttons">
              <button className="secondary" onClick={() => setEditing(entry)}>
                Edit
              </button>
              <button
                className="secondary"
                disabled={action.busy}
                onClick={() => {
                  if (window.confirm("Delete this transaction?"))
                    void action.run(() =>
                      api.delete(`/personal-expenses/${entry.id}`),
                    );
                }}
              >
                Delete
              </button>
            </div>
          </div>
        ))}
        {personal.data?.length === 0 && <p>No personal transactions yet.</p>}
      </div>
      <div className="living-grid">
        <div className="living-card">
          <h2>Shared expense {group && `· ${group.name}`}</h2>
          {!group && <p>Select an approved group to log shared expenses.</p>}
          {group && !group.qr_ready && (
            <>
              <p role="status">
                Configure your group VietQR to log a shared expense.
              </p>
              <button className="secondary" onClick={configure}>
                Set up VietQR
              </button>
            </>
          )}
          {group?.qr_ready && (
            <form className="form" onSubmit={groupSubmit}>
              <label>
                Title
                <input name="title" required maxLength={200} />
              </label>
              <CategorySelect />
              <label>
                Amount (VND)
                <input
                  name="amount"
                  type="number"
                  required
                  min={1}
                  max={10 ** 12}
                />
              </label>
              <label>
                Split method
                <select
                  value={custom ? "custom" : "equal"}
                  onChange={(event) =>
                    setCustom(event.target.value === "custom")
                  }
                >
                  <option value="equal">Equal</option>
                  <option value="custom">Custom amounts</option>
                </select>
              </label>
              <fieldset>
                <legend>Participants with VietQR</legend>
                {eligible.map((member) => (
                  <div className="living-check" key={member.id}>
                    <label>
                      <input
                        type="checkbox"
                        checked={selected.includes(member.id)}
                        onChange={(event) =>
                          setSelected((ids) =>
                            event.target.checked
                              ? [...ids, member.id]
                              : ids.filter((id) => id !== member.id),
                          )
                        }
                      />
                      {member.name}
                      {member.id === userId ? " (you)" : ""}
                    </label>
                    {custom && selected.includes(member.id) && (
                      <input
                        aria-label={`Share for ${member.name}`}
                        name={`share-${member.id}`}
                        type="number"
                        required
                        min={1}
                        max={10 ** 12}
                      />
                    )}
                  </div>
                ))}
              </fieldset>
              <button
                className="primary"
                disabled={action.busy || !selected.length}
              >
                Save shared expense
              </button>
            </form>
          )}
        </div>
        {group && (
          <div className="living-card">
            <h2>Recent group expenses</h2>
            {shared.data?.map((entry) => (
              <div className="living-row" key={entry.id}>
                <span>{entry.title}</span>
                <strong>{vnd(entry.amount)}</strong>
              </div>
            ))}
            {shared.data?.length === 0 && <p>No group expenses yet.</p>}
          </div>
        )}
      </div>
    </section>
  );
}
