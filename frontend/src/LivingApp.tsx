import { api } from "./lib/api";
import { EmailSettings } from "./components/AccountEmail";
import LegalModal, { LegalLink } from "./components/LegalModal";
import {
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useRef,
  useState,
} from "react";
import {
  Menu,
  X,
  BarChart3,
  Bell,
  Building2,
  Landmark,
  LogOut,
  MessageCircle,
  Sparkles,
  Users,
} from "lucide-react";
import {
  type Group,
  realtimeUpdate,
  useAction,
  useResource,
} from "./lib/living";
import { enableAlerts, notify } from "./lib/notify";
import GroupBudgetInsights from "./components/GroupBudgetInsights";
import UserGuideModal from "./components/UserGuideModal";
import AiAdvisorPage from "./pages/AiAdvisorPage";
import GroupChatPage from "./pages/GroupChatPage";
import GroupHubPage from "./pages/GroupHubPage";
import LoginRegisterPage from "./pages/LoginRegisterPage";
import SmartDebtsAndQrPage from "./pages/SmartDebtsAndQrPage";
import { useAuthStore } from "./store/useAuthStore";
import { connectRealtime, useRealtimeStore } from "./store/useRealtimeStore";
import { invalidateResources } from "./store/useResourceInvalidation";
import { useIdleSession } from "./lib/useIdleSession";
import type { User } from "./types/api";

const OverviewAnalyticsPage = lazy(
  () => import("./pages/OverviewAnalyticsPage"),
);

const pages = [
  ["overview", "Tổng quan", BarChart3],
  ["groups", "Nhóm", Users],
  ["debts", "Công nợ & VietQR", Landmark],
  ["chat", "Trò chuyện nhóm", MessageCircle],
  ["advisor", "Trợ lý", Sparkles],
] as const;
type Page = (typeof pages)[number][0];

const guideKey = "shared_living_guide_dismissed";

const inviteCode = /^\/join\/(SL-[A-F0-9]{16})\/?$/i.exec(
  window.location.pathname,
)?.[1];

function Workspace({ user, token }: { user: User; token: string }) {
  const logout = useAuthStore((state) => state.logout);
  const sessionWarning = useIdleSession();
  const connected = useRef(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const [showEmail, setShowEmail] = useState(false);
  const [showLegal, setShowLegal] = useState(false);
  const joinRequest = useRef<Promise<Group> | null>(null);
  const [guideOpen, setGuideOpen] = useState(false);
  const [welcome, setWelcome] = useState(() => {
    try {
      return localStorage.getItem(guideKey) !== "1";
    } catch {
      return true;
    }
  });
  function dismissWelcome() {
    setWelcome(false);
    try {
      localStorage.setItem(guideKey, "1");
    } catch {
      /* Storage unavailable. */
    }
  }
  const [page, setPage] = useState<Page>("overview");
  const [groupId, setGroupId] = useState<number>();
  const [revision, setRevision] = useState(0);
  const [notice, setNotice] = useState("");
  const [alerts, setAlerts] = useState(false);
  const action = useAction();
  const { status, error: realtimeError } = useRealtimeStore();
  const reload = useCallback(() => setRevision((value) => value + 1), []);
  const groups = useResource<Group[]>("/groups", revision);
  const available =
    groups.data?.filter((group) => group.status === "APPROVED") ?? [];
  const active =
    available.find((group) => group.id === groupId) ?? available[0];
  useEffect(() => {
    return connectRealtime(token, user, (event) => {
      if (
        typeof event === "object" &&
        event !== null &&
        "type" in event &&
        event.type === "connected"
      ) {
        if (connected.current) invalidateResources(["*"]);
        connected.current = true;
        return;
      }
      const update = realtimeUpdate(event);
      if (!update) return;
      if (update.notice) {
        setNotice(update.notice);
        void notify("Shared Living", update.notice);
      }
      invalidateResources(update.resources);
    });
  }, [token, user]);
  useEffect(() => {
    if (!menuOpen) return;
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape") setMenuOpen(false);
    };
    document.addEventListener("keydown", escape);
    return () => document.removeEventListener("keydown", escape);
  }, [menuOpen]);
  useEffect(() => {
    if (!inviteCode || !window.location.pathname.startsWith("/join/")) return;
    let cancelled = false;
    joinRequest.current ??= api
      .post<Group>(`/groups/join/${inviteCode}`)
      .then((response) => response.data);
    joinRequest.current
      .then((group) => {
        if (cancelled) return;
        window.history.replaceState(null, "", "/");
        setPage("groups");
        if (group.status === "APPROVED") setGroupId(group.id);
        setNotice(
          group.status === "APPROVED"
            ? `Đã tham gia nhóm ${group.name}.`
            : group.status === "PENDING"
              ? "Đã gửi yêu cầu. Hãy chờ chủ nhóm duyệt."
              : "Yêu cầu tham gia đã bị từ chối.",
        );
        reload();
      })
      .catch(() => {
        if (!cancelled)
          setNotice(
            "Không thể tham gia nhóm. Hãy kiểm tra hoặc mở lại liên kết mời.",
          );
      });
    return () => {
      cancelled = true;
    };
  }, [reload]);

  return (
    <div className="living-shell">
      <div className="mobile-bar">
        <strong>Shared Living</strong>
        <button
          className="secondary"
          aria-expanded={menuOpen}
          aria-controls="workspace-navigation"
          onClick={() => setMenuOpen(!menuOpen)}
        >
          <Menu aria-hidden="true" size={22} /> Menu nhóm
        </button>
      </div>
      {menuOpen && (
        <button
          className="nav-backdrop"
          aria-label="Đóng menu"
          onClick={() => setMenuOpen(false)}
        />
      )}
      <aside
        id="workspace-navigation"
        className={`living-nav${menuOpen ? " is-open" : ""}`}
      >
        <button
          className="mobile-close secondary"
          onClick={() => setMenuOpen(false)}
        >
          <X aria-hidden="true" size={22} /> Đóng menu
        </button>
        <div className="living-brand">
          <Building2 size={23} />
          <strong>Shared Living</strong>
        </div>
        <nav aria-label="Workspace">
          {pages.map(([id, label, Icon]) => (
            <button
              key={id}
              aria-current={page === id ? "page" : undefined}
              onClick={() => {
                setPage(id);
                setMenuOpen(false);
              }}
            >
              <Icon size={19} />
              {label}
            </button>
          ))}
          <button
            className="drawer-guide"
            onClick={() => {
              setMenuOpen(false);
              setGuideOpen(true);
            }}
          >
            ? Hướng dẫn
          </button>
        </nav>
        <div className="living-account">
          <strong>{user.name}</strong>
          <button onClick={logout}>
            <LogOut size={16} /> Đăng xuất
          </button>
        </div>
      </aside>
      <main className="living-main">
        <header className="living-toolbar">
          <label>
            Nhóm đang chọn{" "}
            <select
              value={active?.id ?? ""}
              disabled={!available.length}
              onChange={(event) => setGroupId(Number(event.target.value))}
            >
              {!available.length && (
                <option value="">Chưa có nhóm được duyệt</option>
              )}
              {available.map((group) => (
                <option key={group.id} value={group.id}>
                  {group.name}
                </option>
              ))}
            </select>
          </label>
          <button
            className="secondary"
            disabled={alerts || action.busy}
            onClick={() =>
              void action.run(async () => {
                const allowed = await enableAlerts();
                setAlerts(allowed);
                setNotice(
                  allowed
                    ? "Đã bật thông báo."
                    : "Chưa được cấp quyền thông báo.",
                );
              })
            }
          >
            <Bell size={17} />
            {alerts ? "Đã bật thông báo" : "Bật thông báo"}
          </button>
          <button
            className="secondary guide-trigger"
            onClick={() => setGuideOpen(true)}
          >
            ? Hướng dẫn
          </button>
          <button className="secondary" onClick={() => setShowEmail(true)}>
            Email tài khoản
          </button>
        </header>
        {sessionWarning && (
          <p className="app-notice" role="alert">
            Phiên đăng nhập sẽ hết hạn trong vòng 2 phút. Hãy tiếp tục thao tác
            để giữ phiên.
          </p>
        )}
        {showEmail && <EmailSettings close={() => setShowEmail(false)} />}
        {showLegal && <LegalModal close={() => setShowLegal(false)} />}
        {welcome && (page === "overview" || page === "groups") && (
          <section className="living-card living-stack guide-welcome">
            <h2>Chào mừng đến với Shared Living</h2>
            <div className="living-buttons">
              <button className="primary" onClick={() => setGuideOpen(true)}>
                Xem hướng dẫn nhanh
              </button>
              <button className="secondary" onClick={dismissWelcome}>
                Ẩn lời chào
              </button>
            </div>
          </section>
        )}
        {guideOpen && (
          <UserGuideModal
            close={() => setGuideOpen(false)}
            go={(destination) => {
              setPage(destination);
              setGuideOpen(false);
            }}
          />
        )}
        {status !== "online" && page !== "chat" && (
          <p className="app-notice" role="status">
            {realtimeError ||
              "Đang kết nối lại để nhận cập nhật trực tiếp. Dữ liệu hiển thị có thể chưa mới nhất."}
          </p>
        )}
        {notice && (
          <div className="app-notice" role="status">
            {notice}
            <button className="secondary" onClick={() => setNotice("")}>
              Đóng
            </button>
          </div>
        )}
        {(groups.error || action.error) && (
          <p className="error" role="alert">
            {groups.error || action.error}
          </p>
        )}
        {page === "overview" && (
          <Suspense fallback={<p role="status">Loading the overview…</p>}>
            <OverviewAnalyticsPage
              key={active?.id}
              group={active}
              revision={revision}
              reload={reload}
              userId={user.id}
              configure={() => setPage("groups")}
            />
          </Suspense>
        )}
        {page === "groups" && (
          <GroupHubPage
            key={active?.id}
            active={active}
            groups={groups.data ?? []}
            userId={user.id}
            select={setGroupId}
            reload={reload}
            revision={revision}
          />
        )}
        {page === "advisor" && (
          <div className="living-stack">
            <AiAdvisorPage
              key={active?.id}
              groupId={active?.id}
              revision={revision}
              reload={reload}
            />
            {active && (
              <GroupBudgetInsights
                key={active.id}
                group={active}
                revision={revision}
                reload={reload}
              />
            )}
          </div>
        )}
        {page === "debts" && active && (
          <SmartDebtsAndQrPage
            key={active.id}
            group={active}
            userId={user.id}
            revision={revision}
            reload={reload}
          />
        )}
        {page === "chat" && active && (
          <GroupChatPage
            key={active.id}
            group={active}
            userId={user.id}
            revision={revision}
            reload={reload}
          />
        )}
        {(page === "debts" || page === "chat") && !active && (
          <div className="living-card">
            <p>Hãy chọn một nhóm đã được duyệt để tiếp tục.</p>
            <button className="primary" onClick={() => setPage("groups")}>
              Đến trang nhóm
            </button>
          </div>
        )}
        <footer className="legal-footer">
          <LegalLink open={() => setShowLegal(true)} />
        </footer>
      </main>
    </div>
  );
}

export default function LivingApp() {
  const { user, token } = useAuthStore();
  const [showGuide, setShowGuide] = useState(false);
  const preview = useResource<{
    name: string;
    member_count: number;
    creator_name: string;
  }>(!user && inviteCode ? `/groups/join/${inviteCode}` : null);
  return user && token ? (
    <Workspace key={user.id} user={user} token={token} />
  ) : (
    <>
      <div className="guide-auth">
        <button
          className="secondary guide-trigger"
          onClick={() => setShowGuide(true)}
        >
          ? Hướng dẫn
        </button>
      </div>
      {inviteCode && (
        <div className="app-notice" role="status">
          {preview.data
            ? `Lời mời vào nhóm ${preview.data.name} · ${preview.data.member_count} thành viên · Chủ nhóm: ${preview.data.creator_name}. Đăng nhập để tiếp tục.`
            : preview.error
              ? "Không tìm thấy liên kết mời."
              : "Đang tải thông tin lời mời…"}
        </div>
      )}
      <LoginRegisterPage />
      {showGuide && <UserGuideModal close={() => setShowGuide(false)} />}
    </>
  );
}
