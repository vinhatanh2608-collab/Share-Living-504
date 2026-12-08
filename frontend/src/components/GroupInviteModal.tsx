import { useEffect, useRef, useState } from "react";
import { api } from "../lib/api";
import { useAction, useResource } from "../lib/living";
import Modal from "./Modal";

type Invite = { invite_code: string; auto_approve: boolean };

export default function GroupInviteModal({ groupId, close }: { groupId: number; close: () => void }) {
  const path = `/groups/${groupId}/invite`;
  const { data, error, loading, setData } = useResource<Invite>(path);
  const action = useAction();
  const canvas = useRef<HTMLCanvasElement>(null);
  const [notice, setNotice] = useState("");
  const link = data ? new URL(`/join/${data.invite_code}`, window.location.origin).href : "";
  useEffect(() => {
    const target = canvas.current;
    if (!target || !link) return;
    let cancelled = false;
    void import("qrcode").then(({ default: QRCode }) => {
      if (!cancelled) return QRCode.toCanvas(target, link, { width: 220 });
    }).catch(() => { if (!cancelled) setNotice("Không thể tạo mã QR."); });
    return () => { cancelled = true; };
  }, [link]);
  function rotate(auto_approve: boolean) {
    if (!window.confirm("Tạo mã mới sẽ vô hiệu liên kết mời hiện tại. Tiếp tục?")) return;
    void action.run(async () => {
      const { data } = await api.post<Invite>(path + "/rotate", { auto_approve });
      setData(data);
      setNotice("Đã tạo liên kết mời mới.");
    });
  }
  return <Modal title="Mời bạn cùng phòng" close={close} busy={action.busy}>
    <div className="form">
      {loading && <p role="status">Đang tải liên kết mời…</p>}
      {(error || action.error) && <p role="alert" className="error">{error || action.error}</p>}
      {notice && <p role="status">{notice}</p>}
      {data && <>
        <canvas ref={canvas} className="invite-qr" role="img" aria-label="Mã QR của liên kết mời vào nhóm" />
        <label>Liên kết mời<input value={link} readOnly onFocus={event => event.currentTarget.select()} /></label>
        <p>{data.auto_approve ? "Ai có liên kết có thể tham gia ngay." : "Chủ nhóm sẽ duyệt yêu cầu tham gia."}</p>
        <div className="living-buttons">
          <button className="primary" disabled={action.busy} onClick={() => void action.run(async () => {
            await navigator.clipboard.writeText(link);
            setNotice("Đã sao chép liên kết mời.");
          })}>Sao chép liên kết mời</button>
          <button className="secondary" disabled={action.busy} onClick={() => rotate(data.auto_approve)}>Tạo mã mới</button>
          <button className="secondary" disabled={action.busy} onClick={() => rotate(!data.auto_approve)}>
            {data.auto_approve ? "Yêu cầu chủ nhóm duyệt" : "Cho phép tham gia ngay"}
          </button>
        </div>
      </>}
    </div>
  </Modal>;
}
