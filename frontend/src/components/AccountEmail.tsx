import { useEffect, useState } from "react";
import { api } from "../lib/api";
import { useAction, useResource } from "../lib/living";
import Modal from "./Modal";

export function ResetPassword({ close }: { close: () => void }) {
  const [identifier, setIdentifier] = useState("");
  const [sent, setSent] = useState(false);
  const [done, setDone] = useState(false);
  const [resendAt, setResendAt] = useState(0);
  const [seconds, setSeconds] = useState(0);
  const action = useAction();
  useEffect(() => {
    if (!resendAt || done) return;
    const tick = () => {
      const remaining = Math.max(0, Math.ceil((resendAt - Date.now()) / 1000));
      setSeconds(remaining);
      if (!remaining) setResendAt(0);
    };
    const timer = window.setInterval(tick, 1000);
    tick();
    return () => window.clearInterval(timer);
  }, [resendAt, done]);

  async function requestCode() {
    await api.post("/auth/forgot-password", { identifier: identifier.trim() });
    setResendAt(Date.now() + 60_000);
    setSeconds(60);
    setSent(true);
  }

  return <Modal title="Quên mật khẩu?" close={close} busy={action.busy}>
    {done ? <div className="form"><p role="status">Đã đổi mật khẩu. Bạn có thể đăng nhập lại.</p>
      <button className="primary" onClick={close}>Về đăng nhập</button></div> :
      <form className="form" onSubmit={event => {
        event.preventDefault();
        const form = new FormData(event.currentTarget);
        void action.run(async () => {
          if (sent) {
            await api.post("/auth/reset-password", { identifier: identifier.trim(), code: form.get("code"), password: form.get("password") });
            setDone(true);
          } else {
            await requestCode();
          }
        });
      }}>
        <label>Tên đăng nhập hoặc email<input required maxLength={255} autoComplete="username"
          value={identifier} readOnly={sent} onChange={event => setIdentifier(event.target.value)} /></label>
        {sent && <>
          <p role="status">Nếu tài khoản có email đã xác minh, mã sẽ được gửi tới địa chỉ đó và có hiệu lực 10 phút.</p>
          <p>Kiểm tra cả thư mục Thư rác nếu bạn chưa thấy email.</p>
          <label>Mã 6 chữ số<input name="code" required inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" /></label>
          <label>Mật khẩu mới<input name="password" type="password" required minLength={12} maxLength={72} autoComplete="new-password" /></label>
          <div className="living-buttons">
            <button className="secondary" type="button" disabled={action.busy || seconds > 0}
              onClick={() => void action.run(requestCode)}>{seconds ? `Gửi lại sau ${seconds} giây` : "Gửi lại mã"}</button>
            <button className="secondary" type="button" disabled={action.busy} onClick={() => setSent(false)}>Đổi tài khoản</button>
          </div>
        </>}
        {action.error && <p role="alert" className="error">{action.error}</p>}
        <button className="primary" disabled={action.busy}>{sent ? "Đổi mật khẩu" : "Gửi mã xác minh"}</button>
      </form>}
  </Modal>;
}

export function EmailSettings({ close }: { close: () => void }) {
  const profile = useResource<{ email: string | null; verified: boolean }>("/auth/email");
  const telegram = useResource<{ telegram_chat_id: string | null }>("/auth/me/telegram");
  const [notice, setNotice] = useState("");
  const [target, setTarget] = useState("");
  const [hint, setHint] = useState("");
  const action = useAction();
  return <Modal title="Email tài khoản" close={close} busy={action.busy}>
    <form className="form" onSubmit={event => {
      event.preventDefault();
      const form = new FormData(event.currentTarget);
      void action.run(async () => {
        if (!target) {
          const email = String(form.get("email")).trim();
          const { data } = await api.post<{ dev_hint?: string }>("/auth/request-email-otp", { email });
          setTarget(email);
          setHint(data.dev_hint ?? "");
        } else {
          const { data } = await api.post<{ email: string; verified: boolean }>("/auth/verify-email",
            { email: target, code: form.get("code") });
          profile.setData(data);
          setTarget("");
          setHint("");
        }
      });
    }}>
      <p role="status">{profile.data?.email ?? "Chưa có email"} · {profile.data?.verified ? "Đã xác minh" : "Chưa xác minh"}</p>
      {target ? <>
        <p>Nhập mã gửi tới {target}.</p>
        {hint && <p>Mã thử nghiệm cục bộ: {hint}</p>}
        <label>Mã xác minh<input name="code" required inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" /></label>
        <button type="button" className="secondary" onClick={() => { setTarget(""); setHint(""); }}>Đổi địa chỉ hoặc gửi lại</button>
      </> : <label>Email<input type="email" name="email" required maxLength={255} autoComplete="email"
        disabled={profile.loading} defaultValue={profile.data?.email ?? ""} /></label>}
      {(action.error || profile.error) && <p role="alert" className="error">{action.error || profile.error}</p>}
      <button className="primary" disabled={action.busy || profile.loading}>{target ? "Xác minh email" : "Gửi mã xác minh"}</button>
    </form>
    <div className="form">
      <button className="secondary" disabled={action.busy || !profile.data?.verified} onClick={() => void action.run(async () => {
        setNotice("");
        await api.post("/auth/me/test-email");
        setNotice("Đã gửi email thử.");
      })}>Gửi email thử</button>
    </div>
    <form className="form" key={telegram.data?.telegram_chat_id ?? "unlinked"} onSubmit={event => {
      event.preventDefault();
      const id = String(new FormData(event.currentTarget).get("telegram")).trim();
      void action.run(async () => {
        setNotice("");
        const { data } = await api.put<{ telegram_chat_id: string | null }>("/auth/me/telegram", { telegram_chat_id: id || null });
        telegram.setData(data);
        setNotice(id ? "Đã lưu Telegram." : "Đã bỏ liên kết Telegram.");
      });
    }}>
      <label>Mã chat Telegram của bạn<input name="telegram" inputMode="numeric" pattern="[1-9][0-9]{0,19}"
        defaultValue={telegram.data?.telegram_chat_id ?? ""} /></label>
      <p>Gửi /start cho bot trước khi thử. Để trống mã chat và lưu để bỏ liên kết.</p>
      <div className="living-buttons">
        <button className="secondary" disabled={action.busy || telegram.loading}>Lưu Telegram</button>
        <button type="button" className="secondary" disabled={action.busy || !telegram.data?.telegram_chat_id}
          onClick={() => void action.run(async () => {
            setNotice("");
            await api.post("/auth/me/telegram/test");
            setNotice("Đã gửi thông báo thử qua Telegram.");
          })}>Gửi thông báo thử</button>
      </div>
      {telegram.error && <p className="error" role="alert">{telegram.error}</p>}
      {notice && <p role="status">{notice}</p>}
    </form>
  </Modal>;
}
