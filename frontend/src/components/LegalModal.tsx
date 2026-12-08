import Modal from "./Modal";

export default function LegalModal({ close }: { close: () => void }) {
  return <Modal title="Quyền riêng tư và điều khoản" close={close}>
    <div className="form living-stack">
      <section>
        <h2>Chính sách bảo mật</h2>
        <p>Shared Living dùng dữ liệu tài khoản để xác thực, lưu chi tiêu và giúp thành viên chia tiền. Email đã xác minh được dùng để khôi phục mật khẩu và nhận nhắc nợ.</p>
        <p>Số tài khoản và tên chủ tài khoản dùng cho VietQR có thể hiển thị cho thành viên đã được duyệt trong nhóm. Chỉ nhập thông tin tài khoản bạn được phép sử dụng.</p>
        <p>Ảnh biên lai được lưu trên kho đối tượng S3 hoặc R2 do quản trị viên cấu hình. Ứng dụng kiểm tra quyền trước khi cấp liên kết có thời hạn. Hãy che thông tin không cần thiết trước khi tải ảnh lên.</p>
        <p>Sổ cá nhân dành cho bạn. Các khoản chi nhóm và thông tin chia tiền được chia sẻ với thành viên của nhóm theo quyền truy cập. Khi bật Gemini, câu hỏi và ngữ cảnh hội thoại gần đây có thể được gửi tới dịch vụ này.</p>
      </section>
      <section>
        <h2>Điều khoản sử dụng</h2>
        <p>Chỉ ghi thông tin chính xác và chia sẻ ảnh, mã mời hoặc dữ liệu của người khác khi được phép. Chủ nhóm có thể thu hồi mã mời bằng cách tạo mã mới.</p>
        <p>Ứng dụng giúp tính khoản cần trả. Bạn tự kiểm tra số tiền và người nhận trong ứng dụng ngân hàng trước khi chuyển tiền.</p>
        <p>Liên hệ quản trị viên của bản cài đặt này để yêu cầu hỗ trợ, sửa hoặc xóa dữ liệu tài khoản.</p>
      </section>
    </div>
  </Modal>;
}

export function LegalLink({ open }: { open: () => void }) {
  return <button className="secondary" type="button" onClick={open}>Chính sách bảo mật và Điều khoản sử dụng</button>;
}
