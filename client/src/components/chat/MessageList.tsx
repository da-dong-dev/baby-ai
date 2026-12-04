import { useEffect, useMemo, useRef } from 'react';
import type { Message } from '../../types/chat';
import { MessageBubble } from './MessageBubble';
import { EmptyState } from './EmptyState';
import { useScrollToBottom } from '../../hooks/useScrollToBottom';
import styles from './MessageList.module.less';

/**
 * @fileoverview MessageList — the main chat message container.
 *
 * Renders the full conversation history as a scrollable list of {@link MessageBubble}
 * components. When the message array is empty, it falls back to the {@link EmptyState}
 * view so the user sees suggested prompts instead of a blank screen.
 *
 * The component also manages scroll behaviour:
 * - Auto-scrolls to the bottom on every new message (via {@link useScrollToBottom}).
 * - Shows a "scroll to bottom" floating button when the user has scrolled up.
 * - Includes a trailing spacer so the last message sits comfortably above the input area.
 */

/**
 * Props accepted by the {@link MessageList} component.
 */
interface MessageListProps {
  /** The ordered list of chat messages to display (oldest first). */
  messages: Message[];
  /** Called when the user taps a suggestion pill inside the empty state. */
  onSuggestionClick: (text: string) => void;
  /** Optional callback to read a message aloud via TTS（传入消息 id 和正文）。 */
  onReadAloud?: (messageId: string, text: string) => void;
  /** 正在朗读的消息 id；该消息的按钮显示为「停止」。 */
  speakingMessageId?: string | null;
  /** 右侧引用面板当前展示的是哪条助手消息的引用。 */
  selectedReferencesId?: string | null;
  /** 点击某条消息上的「引用 N 条」时调用，把面板切到那一轮。 */
  onShowReferences?: (messageId: string) => void;
}

/**
 * The scrollable message list for a chat conversation.
 *
 * Two distinct layouts are rendered depending on whether messages exist:
 * 1. **Empty state** — shows suggestion pills so the user can start a conversation.
 * 2. **Message list** — renders each message as a {@link MessageBubble}, with
 *    auto-scroll and a "back to bottom" button when scrolled up.
 *
 * @param props - See {@link MessageListProps}.
 * @returns A React element wrapping either an empty state or the message history.
 */
export function MessageList({
  messages,
  onSuggestionClick,
  onReadAloud,
  speakingMessageId,
  selectedReferencesId,
  onShowReferences,
}: MessageListProps) {
  // Auto-scroll behaviour: the hook re-scrolls whenever `messages` changes.
  const { containerRef, showScrollButton, scrollToBottom, handleScroll } =
    useScrollToBottom([messages]);

  /**
   * 发送消息时强制回到底部。
   *
   * `useScrollToBottom` 的默认策略是「用户滚上去看历史时不要打断」，
   * 但这条策略不适用于**自己刚发出的消息**：新消息和正在生成的回答都在
   * 视口下方，如果还停在旧历史里，用户会以为消息没发出去。
   *
   * 注意不能看「最后一条消息」：发送时 `useChat` 会同步追加 user 消息和
   * assistant 占位，React 把两次 setState 合并后，最后一条永远是 assistant。
   * 所以这里跟踪**最后一条 user 消息的 id** —— 它只在真正发送时变化，
   * 助手流式追加 token 不会触发，也就不会把正在翻历史的用户拽走。
   */
  const lastUserId = useMemo(() => {
    for (let i = messages.length - 1; i >= 0; i--) {
      if (messages[i].role === 'user') return messages[i].id;
    }
    return null;
  }, [messages]);

  const prevLastUserIdRef = useRef<string | null>(null);
  useEffect(() => {
    if (!lastUserId || lastUserId === prevLastUserIdRef.current) return;
    prevLastUserIdRef.current = lastUserId;
    scrollToBottom(false);
  }, [lastUserId, scrollToBottom]);

  // No messages yet — render the empty-state view with prompt suggestions.
  if (messages.length === 0) {
    return (
      <div className={styles.emptyWrapper} ref={containerRef}>
        <EmptyState onSuggestionClick={onSuggestionClick} />
      </div>
    );
  }

  // Messages exist — render the scrollable message history plus a "scroll to
  // bottom" floating button that appears when the user has scrolled away from
  // the latest message.
  return (
    <div className={styles.wrapper}>
      <div
        ref={containerRef}
        onScroll={handleScroll}
        className={styles.scrollArea}
      >
        {/* Render each message as a bubble; the last one gets a special flag
            so it can e.g. show a read-aloud affordance. */}
        {messages.map((msg, index) => (
          <MessageBubble
            key={msg.id}
            message={msg}
            isLast={index === messages.length - 1}
            onReadAloud={onReadAloud}
            isReading={speakingMessageId === msg.id}
            isReferencesTarget={selectedReferencesId === msg.id}
            onShowReferences={onShowReferences}
          />
        ))}
        {/* 底部留白 — extra spacing below the last message so it is not
            hidden behind the input bar or other fixed UI elements. */}
        <div className={styles.spacer} />
      </div>

      {/* 回到底部按钮 — floating button that lets the user jump back to the
          most recent message when they have scrolled up into history. */}
      {showScrollButton && (
        <button
          onClick={() => scrollToBottom()}
          className={`${styles.scrollButton} animate-fade-in`}
        >
          ↓ 回到底部
        </button>
      )}
    </div>
  );
}
