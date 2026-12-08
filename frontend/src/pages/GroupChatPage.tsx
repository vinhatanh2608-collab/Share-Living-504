import { Fragment, useEffect, useRef, useState, type FormEvent } from "react";
import { MessageCircle, Send, Terminal } from "lucide-react";
import { api } from "../lib/api";
import {
  localDate,
  mergeChatItems,
  type ChatItem,
  type Group,
  useAction,
  useResource,
  vnd,
} from "../lib/living";
import {
  subscribeGroupChat,
  useRealtimeStore,
} from "../store/useRealtimeStore";
import { ProofReview } from "./SmartDebtsAndQrPage";
import SanitizedMessage from "../components/SanitizedMessage";
import ChatTranscript, {
  submitChatOnEnter,
  useChatScroll,
} from "../components/ChatTranscript";

const examples = [
  "/chi 180k tiền cơm trưa, tôi trả",
  "/chi 300k tiền siêu thị, An trả, Bình không tham gia",
];
const dayLabel = new Intl.DateTimeFormat("vi-VN", {
  dateStyle: "full",
  timeZone: "Asia/Ho_Chi_Minh",
});
const timeLabel = new Intl.DateTimeFormat("vi-VN", {
  timeStyle: "short",
  timeZone: "Asia/Ho_Chi_Minh",
});

export default function GroupChatPage({
  group,
  userId,
  revision,
  reload,
}: {
  group: Group;
  userId: number;
  revision: number;
  reload: () => void;
}) {
  const path = `/groups/${group.id}/chat`;
  const messages = useResource<ChatItem[]>(path, revision, mergeChatItems);
  const { setData } = messages;
  const [more, setMore] = useState(true);
  const [draft, setDraft] = useState("");
  const [sending, setSending] = useState(false);
  const [paging, setPaging] = useState(false);
  const [proof, setProof] = useState<{ id: number; creditor: boolean }>();
  const action = useAction();
  const scroll = useChatScroll();
  const connection = useRealtimeStore((state) => state.status);
  const realtimeError = useRealtimeStore((state) => state.error);
  const composer = useRef<HTMLTextAreaElement>(null);
  const [completed, setCompleted] = useState<
    Partial<Record<string, "confirmed" | "cancelled">>
  >({});
  useEffect(
    () =>
      subscribeGroupChat((event) => {
        if (event.group_id !== group.id) return;
        if ("message" in event) {
          setData((previous) => mergeChatItems(previous, [event.message]));
        } else {
          setCompleted((previous) => ({
            ...previous,
            [event.draft_id]: event.status,
          }));
        }
      }),
    [group.id, setData],
  );

  function finish(id: string, cancel: boolean) {
    void action.run(async () => {
      await api.post(`${path}/${cancel ? "cancel" : "confirm"}-expense/${id}`);
      setCompleted((previous) => ({
        ...previous,
        [id]: cancel ? "cancelled" : "confirmed",
      }));
    });
  }
  const items = messages.data ?? [];
  const cursor = items[0]?.id;
  function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const value = draft.trim();
    if (!value || action.busy) return;
    setSending(true);
    void action
      .run(async () => {
        const { data } = await api.post<ChatItem>(
          /^\/chi(?:\s|$)/i.test(value) ? `${path}/parse-expense` : path,
          { text: value },
        );
        setDraft((previous) => (previous === draft ? "" : previous));
        scroll.jumpToLatest();
        setData((previous) => mergeChatItems(previous, [data]));
      })
      .finally(() => setSending(false));
  }
  return (
    <section className="chat-panel" aria-labelledby="group-chat-title">
      <header className="chat-heading">
        <span className="chat-heading-icon">
          <MessageCircle aria-hidden="true" />
        </span>
        <div>
          <h1 id="group-chat-title">{group.name}</h1>
          <p>Trò chuyện nhóm</p>
        </div>
        <span
          className="chat-connection"
          data-online={connection === "online"}
          role="status"
        >
          {connection === "online"
            ? "Đang cập nhật trực tiếp"
            : connection === "connecting"
              ? "Đang kết nối…"
              : "Mất kết nối trực tiếp"}
        </span>
      </header>
      {realtimeError && (
        <p className="chat-feedback notice" role="status">
          {realtimeError}
        </p>
      )}
      <ChatTranscript label="Tin nhắn nhóm" scroll={scroll}>
        {more && cursor && items.length >= 50 && (
          <button
            className="secondary chat-load"
            type="button"
            disabled={action.busy}
            onClick={() => {
              setPaging(true);
              void action
                .run(async () => {
                  const { data } = await api.get<ChatItem[]>(path, {
                    params: { before: cursor },
                  });
                  scroll.keepPosition();
                  setData((previous) => mergeChatItems(data, previous ?? []));
                  setMore(data.length === 50);
                })
                .finally(() => setPaging(false));
            }}
          >
            {paging ? "Đang tải…" : "Tải tin nhắn cũ hơn"}
          </button>
        )}
        {!items.length && (
          <p className="chat-empty" role="status">
            {messages.loading
              ? "Đang tải tin nhắn…"
              : messages.error
                ? "Tin nhắn chưa tải được."
                : "Chưa có tin nhắn. Hãy gửi lời chào cho nhóm."}
          </p>
        )}
        {items.map((item, index) => {
          const day = localDate(new Date(item.created_at));
          const own = item.kind === "TEXT" && item.sender_id === userId;
          return (
            <Fragment key={item.id}>
              {(index === 0 ||
                day !== localDate(new Date(items[index - 1].created_at))) && (
                <div className="chat-day">
                  <time dateTime={day}>
                    {dayLabel.format(new Date(item.created_at))}
                  </time>
                </div>
              )}
              <article
                data-chat-message
                className={`living-message chat-bubble${own ? " chat-bubble-own" : ""}${item.kind !== "TEXT" ? " chat-bubble-card" : ""}`}
              >
                <header className="chat-message-meta">
                  {item.kind === "TEXT" && (
                    <strong>{own ? "Bạn" : item.sender_name}</strong>
                  )}
                  <time dateTime={item.created_at}>
                    {timeLabel.format(new Date(item.created_at))}
                  </time>
                </header>
                {item.kind === "expense_draft" ? (
                  <div className="living-stack">
                    <strong>
                      {item.preview.title} · {vnd(item.preview.total_amount)}
                    </strong>
                    <ul className="group-members">
                      {item.preview.participants.map((member) => (
                        <li className="pill" key={member.user_id}>
                          {member.name} ·{" "}
                          {member.status === "paid"
                            ? `Đã góp ${vnd(member.paid_amount)}`
                            : member.status === "excluded"
                              ? "Không tham gia"
                              : "Chưa góp"}
                        </li>
                      ))}
                    </ul>
                    {(completed[item.draft_id] ?? item.status) === "pending" ? (
                      <div className="living-buttons">
                        <button
                          className="primary"
                          disabled={action.busy}
                          onClick={() => finish(item.draft_id, false)}
                        >
                          Xác nhận tạo khoản chi
                        </button>
                        {item.sender_id === userId && (
                          <button
                            className="secondary"
                            disabled={action.busy}
                            onClick={() => finish(item.draft_id, true)}
                          >
                            Hủy
                          </button>
                        )}
                      </div>
                    ) : (
                      <p role="status">
                        {(completed[item.draft_id] ?? item.status) ===
                        "confirmed"
                          ? "Đã tạo khoản chi"
                          : "Đã hủy bản nháp"}
                      </p>
                    )}
                  </div>
                ) : item.kind === "TEXT" ? (
                  <SanitizedMessage text={item.text} />
                ) : item.kind === "MONTHLY_REMINDER" ? (
                  <>
                    <strong>
                      {item.title ?? "Tổng kết và nhắc nợ cuối tháng"}
                    </strong>
                    <p>
                      {item.transfers?.length ?? 0} lần chuyển khoản · Tổng{" "}
                      {vnd(
                        item.total_amount ??
                          item.transfers?.reduce(
                            (sum, edge) => sum + edge.amount,
                            0,
                          ) ??
                          0,
                      )}
                    </p>
                    <ul>
                      {item.transfers?.map((edge) => (
                        <li key={`${edge.debtor_id}-${edge.creditor_id}`}>
                          {edge.debtor_name ?? `Thành viên #${edge.debtor_id}`}{" "}
                          chuyển cho{" "}
                          {edge.creditor_name ??
                            `thành viên #${edge.creditor_id}`}{" "}
                          · {vnd(edge.amount)}
                        </li>
                      ))}
                    </ul>
                  </>
                ) : item.kind === "DEBT_REMINDER" ? (
                  <>
                    <strong>Nhắc thanh toán</strong>
                    <p>
                      {item.sender_name} đã nhắc{" "}
                      {item.debtor_ids?.includes(userId)
                        ? "bạn"
                        : "thành viên trong nhóm"}{" "}
                      thanh toán khoản còn nợ.
                    </p>
                  </>
                ) : item.kind === "PAYMENT_PROOF" ? (
                  <>
                    <strong>Biên lai #{item.proof_id}</strong>
                    <p>
                      {item.status === "PAID"
                        ? "Đã xác nhận"
                        : item.status === "REJECTED"
                          ? "Đã từ chối"
                          : "Chờ chủ nợ duyệt"}
                    </p>
                    {(item.creditor_id === userId ||
                      item.sender_id === userId) && (
                      <button
                        className="secondary"
                        onClick={() =>
                          setProof({
                            id: item.proof_id,
                            creditor: item.creditor_id === userId,
                          })
                        }
                      >
                        Xem biên lai
                      </button>
                    )}
                  </>
                ) : (
                  <p>Định dạng tin nhắn chưa được hỗ trợ.</p>
                )}
              </article>
            </Fragment>
          );
        })}
      </ChatTranscript>
      {(messages.error || action.error) && (
        <p role="alert" className="chat-feedback error">
          {action.error || messages.error}
        </p>
      )}
      <form className="chat-compose" onSubmit={send}>
        <label htmlFor="group-chat-message">Tin nhắn</label>
        <div className="chat-input-row">
          <textarea
            id="group-chat-message"
            ref={composer}
            rows={2}
            required
            maxLength={2000}
            value={draft}
            placeholder="Nhập tin nhắn hoặc lệnh /chi…"
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={submitChatOnEnter}
          />
          <button
            className="primary chat-send"
            disabled={action.busy || !draft.trim()}
          >
            <Send size={17} aria-hidden="true" />
            {sending ? "Đang gửi…" : "Gửi"}
          </button>
        </div>
        <div className="chat-compose-footer">
          <details className="chat-examples">
            <summary>
              <Terminal size={16} aria-hidden="true" /> Mẫu lệnh /chi
            </summary>
            <div className="chat-suggestions">
              {examples.map((example) => (
                <button
                  key={example}
                  className="secondary"
                  type="button"
                  onClick={() => {
                    setDraft(example);
                    composer.current?.focus();
                  }}
                >
                  {example}
                </button>
              ))}
            </div>
          </details>
          <span className="chat-keyboard">
            Enter để gửi · Shift + Enter để xuống dòng
          </span>
        </div>
      </form>
      {proof && (
        <ProofReview
          groupId={group.id}
          proofId={proof.id}
          creditor={proof.creditor}
          close={() => setProof(undefined)}
          reload={reload}
        />
      )}
    </section>
  );
}
