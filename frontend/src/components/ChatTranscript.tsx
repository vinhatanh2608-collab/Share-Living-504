import { useLayoutEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { ArrowDown } from "lucide-react";

export function submitChatOnEnter(event: KeyboardEvent<HTMLTextAreaElement>) {
  if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing || event.keyCode === 229) return;
  if (window.matchMedia("(pointer: coarse)").matches) return;
  event.preventDefault();
  if (!event.repeat) event.currentTarget.form?.requestSubmit();
}

export function useChatScroll() {
  const viewport = useRef<HTMLDivElement>(null);
  const following = useRef(true);
  const anchor = useRef<{ node: Element; top: number }>();
  const [atLatest, setAtLatest] = useState(true);

  function trackScroll() {
    const node = viewport.current;
    if (!node) return;
    following.current = node.scrollHeight - node.scrollTop - node.clientHeight < 48;
    setAtLatest(following.current);
  }

  function jumpToLatest() {
    following.current = true;
    if (viewport.current) viewport.current.scrollTop = viewport.current.scrollHeight;
    setAtLatest(true);
  }

  function keepPosition() {
    const viewportTop = viewport.current?.getBoundingClientRect().top ?? 0;
    const node = Array.from(viewport.current?.querySelectorAll("[data-chat-message]") ?? [])
      .find(message => message.getBoundingClientRect().bottom > viewportTop);
    if (node) anchor.current = { node, top: node.getBoundingClientRect().top };
  }

  useLayoutEffect(() => {
    const node = viewport.current;
    if (!node) return;
    if (anchor.current?.node.isConnected) {
      node.scrollTop += anchor.current.node.getBoundingClientRect().top - anchor.current.top;
      trackScroll();
    } else if (following.current) {
      node.scrollTop = node.scrollHeight;
    }
    anchor.current = undefined;
  });

  return { viewport, atLatest, trackScroll, jumpToLatest, keepPosition };
}

export default function ChatTranscript({ label, scroll, children }: {
  label: string; scroll: ReturnType<typeof useChatScroll>; children: ReactNode;
}) {
  return <div className="chat-transcript">
    <div className="chat-viewport" ref={scroll.viewport} onScroll={scroll.trackScroll}
      role="region" aria-label={label} tabIndex={0}>
      <div className="chat-messages">{children}</div>
    </div>
    {!scroll.atLatest && <button className="secondary chat-latest" type="button" onClick={() => {
      scroll.jumpToLatest();
      scroll.viewport.current?.focus({ preventScroll: true });
    }}>
      <ArrowDown size={16} aria-hidden="true" /> Về cuối cuộc trò chuyện
    </button>}
  </div>;
}
