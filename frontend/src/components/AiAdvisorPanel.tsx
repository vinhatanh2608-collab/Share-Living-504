import { useEffect, useRef, useState, type FormEvent } from "react";
import { Send, Sparkles, Trash2 } from "lucide-react";
import { groupCategoryLabels } from "./GroupBudgetInsights";
import SanitizedMessage from "./SanitizedMessage";
import ChatTranscript, { submitChatOnEnter, useChatScroll } from "./ChatTranscript";
import { api, streamAdvisor } from "../lib/api";
import { type Advice, type Category, useAction, useResource, vnd } from "../lib/living";

type Item = { amount: number; category: Category; note: string; spent_at: string };
type AgentAction = { id: string; status: "proposed" | "applied" | "undone" } & (
  { tool: "record_personal_expenses"; details: { items: Item[] } } |
  { tool: "upsert_monthly_budget"; details: { category: Category | "OVERALL"; limit_amount: number; month?: string } } |
  { tool: "create_group_expense_draft_or_record"; details: { group_id: number; description: string; amount: number; members: { id: number; name: string; amount: number }[] } }
);
type Budget = { spent: number; limit: number | null; usage_percent: number | null; previous: number; daily: number };
type Turn = Advice & { id?: string; created_at?: string; action?: AgentAction; suggestions?: string[]; visual?: {
  budget?: Budget; debts?: { group_id: number; name: string; transfer_count: number; pending_count: number }[];
} };

const starters = ["Tháng này tôi đã chi bao nhiêu?", "Tháng này nhóm đã chi bao nhiêu?", "Nhóm còn khoản nợ nào?", "Ghi ăn sáng 35k, đổ xăng 50k, mua sách 120k"];
const timeLabel = new Intl.DateTimeFormat("vi-VN", { dateStyle: "short", timeStyle: "short", timeZone: "Asia/Ho_Chi_Minh" });

function ActionCard({ value, busy, apply }: {
  value: AgentAction; busy: boolean; apply: (value: AgentAction, operation: "confirm" | "undo") => void;
}) {
  return <section className="living-card living-stack" aria-label="Thao tác tài chính">
    <strong>{value.status === "proposed" ? "Chờ bạn xác nhận" : value.status === "applied" ? "Đã lưu" : "Đã hoàn tác"}</strong>
    {value.tool === "record_personal_expenses" ? <ul>{value.details.items.map((item, i) =>
      <li key={i}>{item.note} · {groupCategoryLabels[item.category]} · {vnd(item.amount)} · {item.spent_at}</li>)}</ul> :
      value.tool === "upsert_monthly_budget" ? <p>Ngân sách {value.details.category === "OVERALL" ? "tổng chi" :
        groupCategoryLabels[value.details.category]} · {vnd(value.details.limit_amount)} · {value.details.month ?? "Tháng này"}</p> :
        <div><p>{value.details.description} · {vnd(value.details.amount)} · Chia đều cho thành viên nhóm #{value.details.group_id}</p>
          <ul>{value.details.members.map(member => <li key={member.id}>{member.name} · {vnd(member.amount)}</li>)}</ul></div>}
    {value.status !== "undone" && <div className="living-buttons">
      <button type="button" disabled={busy} className={value.status === "proposed" ? "primary" : "secondary"}
        onClick={() => apply(value, value.status === "proposed" ? "confirm" : "undo")}>
        {value.status === "proposed" ? "Xác nhận và lưu" : "Hoàn tác"}
      </button>
    </div>}
  </section>;
}

export default function AiAdvisorPanel({ groupId, revision, reload }: {
  groupId?: number; revision: number; reload: () => void;
}) {
  const history = useResource<Turn[]>("/ai-chat/history", revision);
  const action = useAction();
  const inFlight = useRef<AbortController | null>(null);
  const composer = useRef<HTMLTextAreaElement>(null);
  const scroll = useChatScroll();
  const [external, setExternal] = useState(false);
  const [draft, setDraft] = useState("");
  const [pendingPrompt, setPendingPrompt] = useState("");
  const [partial, setPartial] = useState("");
  const quota = useResource<{ remaining_quota: number; daily_limit: number }>("/ai-chat/quota", revision);
  const [notice, setNotice] = useState("");
  const [status, setStatus] = useState("");
  useEffect(() => () => inFlight.current?.abort(), []);

  function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const prompt = draft.trim();
    if (!prompt || inFlight.current || action.busy) return;
    const controller = new AbortController();
    inFlight.current = controller;
    void action.run(async () => {
      scroll.jumpToLatest();
      setNotice("");
      setPendingPrompt(prompt);
      setPartial("");
      setStatus("Đang kết nối với Trợ lý…");
      let timedOut = false;
      const timer = window.setTimeout(() => {
        timedOut = true;
        controller.abort();
      }, 40000);
      try {
        await streamAdvisor({ text: prompt, group_id: groupId, use_external: external }, controller.signal,
          (event, data) => {
            if (event === "quota") {
              const { remaining, limit } = data as { remaining: number; limit: number };
              quota.setData({ remaining_quota: remaining, daily_limit: limit });
            }
            if (event === "status") setStatus((data as { text: string }).text);
            if (event === "text") setPartial(previous => previous + (data as { text: string }).text);
            if (event === "error") throw new Error((data as { text: string }).text);
            if (event === "done") {
              const result = data as Turn & { remaining_quota?: number; daily_limit?: number };
              if (result.remaining_quota != null && result.daily_limit != null)
                quota.setData({ remaining_quota: result.remaining_quota, daily_limit: result.daily_limit });
              history.setData(previous => result.id && previous?.some(turn => turn.id === result.id)
                ? previous : [...(previous ?? []), result].slice(-50));
              setDraft(previous => previous === draft ? "" : previous);
            }
          });
      } catch (error) {
        if (timedOut) throw new Error("Trợ lý phản hồi quá lâu. Lịch sử đang được tải lại để kiểm tra kết quả.");
        throw error;
      } finally {
        window.clearTimeout(timer);
        inFlight.current = null;
        setPendingPrompt("");
        setPartial("");
        setStatus("");
        if (!controller.signal.aborted || timedOut) reload();
      }
    });
  }

  function fill(prompt: string) {
    setDraft(prompt);
    composer.current?.focus();
  }

  function apply(value: AgentAction, operation: "confirm" | "undo") {
    void action.run(async () => {
      setStatus(operation === "confirm" ? "Đang lưu thay đổi…" : "Đang hoàn tác…");
      try {
        const { data } = await api.post<AgentAction>(`/ai-chat/actions/${value.id}/${operation}`);
        history.setData(previous => previous?.map(turn => turn.action?.id === data.id ? { ...turn, action: data } : turn));
        reload();
      } finally { setStatus(""); }
    });
  }

  const latest = history.data?.at(-1);
  const suggestions = latest?.suggestions?.length ? latest.suggestions : starters;
  return <section className="chat-panel" aria-labelledby="advisor-chat-title">
    <header className="chat-heading">
      <span className="chat-heading-icon"><Sparkles aria-hidden="true" /></span>
      <div><h1 id="advisor-chat-title">Trợ lý tài chính</h1><p>Chi tiêu, ngân sách và công nợ</p></div>
      {quota.data && <span className="chat-quota" role="status">Còn {quota.data.remaining_quota}/{quota.data.daily_limit} lượt hôm nay</span>}
      <button type="button" className="secondary chat-clear" disabled={action.busy || !history.data?.length} onClick={() => {
        if (window.confirm("Xóa lịch sử hội thoại? Các khoản chi đã lưu vẫn được giữ.")) {
          void action.run(async () => {
            await api.delete("/ai-chat/history");
            history.setData([]);
            setNotice("Đã xóa hội thoại.");
            reload();
          });
        }
      }}><Trash2 size={16} aria-hidden="true" /><span>Xóa hội thoại</span></button>
    </header>
    <ChatTranscript label="Hội thoại với Trợ lý tài chính" scroll={scroll}>
      {!history.data?.length && !pendingPrompt && <div className="chat-empty" role="status">
        {history.loading ? "Đang tải hội thoại…" : history.error ? "Hội thoại chưa tải được." : "Bạn muốn biết gì về chi tiêu của mình?"}
      </div>}
      {history.data?.map((turn, i) => <div className="chat-turn" key={turn.id ?? i}>
        <article data-chat-message className="living-message chat-bubble chat-bubble-own">
          <header className="chat-message-meta"><strong>Bạn</strong>
            {turn.created_at && <time dateTime={turn.created_at}>{timeLabel.format(new Date(turn.created_at))}</time>}
          </header>
          <p>{turn.prompt}</p>
        </article>
        <article data-chat-message className="living-message chat-bubble chat-bubble-assistant">
        <strong className="chat-message-meta">Trợ lý</strong>
        <SanitizedMessage text={turn.reply} />
        {turn.quick_actions?.map(budget => <button key={budget.category} className="secondary" disabled={action.busy}
          onClick={() => void action.run(async () => {
            await api.put("/budgets", { category: budget.category, monthly_limit: budget.monthly_limit, month: budget.month });
            setNotice("Đã lưu ngân sách.");
            reload();
          })}>Áp dụng ngân sách {groupCategoryLabels[budget.category]} · {vnd(budget.monthly_limit)}</button>)}
        {turn.action && <ActionCard value={turn.action} busy={action.busy} apply={apply} />}
        {turn.visual?.budget && <div className="living-card">
          <p>Bình quân {vnd(turn.visual.budget.daily)}/ngày · Tháng trước {vnd(turn.visual.budget.previous)}</p>
          {turn.visual.budget.limit && <label>
            Đã dùng {turn.visual.budget.usage_percent}% ngân sách
            <progress className="advisor-progress" max={turn.visual.budget.limit}
              value={Math.min(turn.visual.budget.spent, turn.visual.budget.limit)} />
          </label>}
        </div>}
        {turn.visual?.debts && <ul className="group-members">{turn.visual.debts.map(group => <li key={group.group_id} className="pill">
          {group.name} · {group.transfer_count} lượt chuyển · {group.pending_count} biên lai chờ duyệt
        </li>)}</ul>}
        </article>
      </div>)}
      {pendingPrompt && <article data-chat-message className="living-message chat-bubble chat-bubble-own">
        <strong className="chat-message-meta">Bạn</strong><p>{pendingPrompt}</p>
      </article>}
      {(pendingPrompt || status) && <div className="living-message chat-bubble chat-bubble-assistant">
        <strong className="chat-message-meta">Trợ lý</strong>
        {status && <p role="status" className="chat-stream-status">{status}</p>}
        {partial && <p className="sanitized-message">{partial}</p>}
      </div>}
    </ChatTranscript>
    {notice && <p className="chat-feedback notice" role="status">{notice}</p>}
    {(action.error || history.error) && <p role="alert" className="chat-feedback error">{action.error || history.error}</p>}
    <form className="chat-compose" onSubmit={send}>
      <div className="chat-suggestions" aria-label="Câu hỏi gợi ý">
        {suggestions.map(text => <button key={text} className="secondary" type="button" disabled={action.busy}
          onClick={() => fill(text)}>{text}</button>)}
      </div>
      <label htmlFor="advisor-chat-prompt">Câu hỏi hoặc khoản chi</label>
      <div className="chat-input-row">
        <textarea id="advisor-chat-prompt" ref={composer} rows={2} maxLength={1500} required value={draft}
          placeholder="Ví dụ: Tháng này tôi đã chi bao nhiêu?" onChange={event => setDraft(event.target.value)} onKeyDown={submitChatOnEnter} />
        <button className="primary chat-send" disabled={action.busy || !draft.trim()}>
          <Send size={17} aria-hidden="true" />{pendingPrompt ? "Đang gửi…" : "Gửi"}
        </button>
      </div>
      <div className="chat-compose-footer">
        <label className="chat-external"><input type="checkbox" checked={external} onChange={event => setExternal(event.target.checked)} />
          Cho phép gửi câu hỏi và ngữ cảnh hội thoại gần đây tới Gemini</label>
        <span className="chat-keyboard">Enter để gửi · Shift + Enter để xuống dòng</span>
      </div>
    </form>
  </section>;
}
