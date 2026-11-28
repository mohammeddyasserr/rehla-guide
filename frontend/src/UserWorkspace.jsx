import { useEffect, useRef, useState } from 'react'
import { apiRequest, getErrorMessage } from './api.js'

function formatChatDate(value) {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return 'Date unavailable'
  return new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' }).format(date)
}

function isArabic(text) {
  return /[\u0600-\u06FF]/.test(text)
}

async function loadAllChats(token) {
  const pageSize = 100
  const allChats = []
  let offset = 0
  while (true) {
    const page = await apiRequest(`/chats?limit=${pageSize}&offset=${offset}`, { token })
    allChats.push(...page)
    offset += page.length
    if (page.length < pageSize) return allChats
  }
}

export default function UserWorkspace({ session, onSignOut }) {
  const [chats, setChats] = useState([])
  const [activeChatId, setActiveChatId] = useState(null)
  const [messages, setMessages] = useState([])
  const [draft, setDraft] = useState('')
  const [loadingChats, setLoadingChats] = useState(true)
  const [loadingMessages, setLoadingMessages] = useState(false)
  const [sending, setSending] = useState(false)
  const [error, setError] = useState('')
  const activeChatRef = useRef(null)
  const historyRequestRef = useRef(0)
  const bottomRef = useRef(null)

  useEffect(() => {
    loadAllChats(session.access_token)
      .then((items) => {
        setChats(items)
        if (items.length) openChat(items[0].chat_id)
      })
      .catch((requestError) => setError(getErrorMessage(requestError)))
      .finally(() => setLoadingChats(false))
  }, [session.access_token])

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' })
  }, [messages, sending])

  async function openChat(chatId) {
    activeChatRef.current = chatId
    setActiveChatId(chatId)
    setMessages([])
    setError('')
    setLoadingMessages(true)
    const requestId = ++historyRequestRef.current
    try {
      const history = await apiRequest(`/chats/${chatId}/messages?limit=500`, { token: session.access_token })
      if (historyRequestRef.current === requestId) setMessages(history)
    } catch (requestError) {
      if (historyRequestRef.current === requestId) setError(getErrorMessage(requestError))
    } finally {
      if (historyRequestRef.current === requestId) setLoadingMessages(false)
    }
  }

  function startNewChat() {
    historyRequestRef.current += 1
    activeChatRef.current = null
    setActiveChatId(null)
    setMessages([])
    setLoadingMessages(false)
    setError('')
  }

  async function sendMessage(event) {
    event.preventDefault()
    const message = draft.trim()
    if (!message || sending) return
    const requestChatId = activeChatRef.current
    const sentAt = new Date().toISOString()
    const userMessage = { id: `pending-${sentAt}`, role: 'user', content: message, created_at: sentAt }
    setDraft('')
    setError('')
    setSending(true)
    if (activeChatRef.current === requestChatId) setMessages((current) => [...current, userMessage])

    try {
      const result = await apiRequest('/chats', {
        method: 'POST',
        token: session.access_token,
        body: { message, chat_id: requestChatId },
      })
      const responseMessage = {
        id: `response-${Date.now()}`,
        role: 'assistant',
        content: result.message,
        created_at: new Date().toISOString(),
      }
      if (activeChatRef.current === requestChatId) {
        activeChatRef.current = result.chat_id
        setActiveChatId(result.chat_id)
        setMessages((current) => [...current, responseMessage])
      }
      setChats(await loadAllChats(session.access_token))
    } catch (requestError) {
      setError(getErrorMessage(requestError))
    } finally {
      setSending(false)
    }
  }

  return (
    <main className="workspace">
      <aside className="chat-sidebar" aria-label="Your chats">
        <div className="sidebar-topline">
          <a className="wordmark" href="/" aria-label="Rehla Guide home">rehla<span>.</span></a>
          <button className="quiet-button" type="button" onClick={onSignOut}>Sign out</button>
        </div>
        <div className="sidebar-heading">
          <div><p className="eyebrow">YOUR JOURNEYS</p><h1>Conversations</h1></div>
          <button className="new-chat-button" type="button" onClick={startNewChat} aria-label="Start a new chat" title="Start a new chat">+</button>
        </div>
        <div className="chat-list" aria-live="polite">
          {loadingChats && <p className="muted-copy">Loading conversations...</p>}
          {!loadingChats && chats.length === 0 && <p className="empty-sidebar">Your conversations will appear here.</p>}
          {chats.map((chat) => (
            <button
              className={`chat-link${activeChatId === chat.chat_id ? ' is-active' : ''}`}
              type="button"
              key={chat.chat_id}
              onClick={() => openChat(chat.chat_id)}
            >
              <span className="chat-link-title">{chat.last_message_preview || 'New conversation'}</span>
              <time dateTime={chat.updated_at}>{formatChatDate(chat.updated_at)}</time>
            </button>
          ))}
        </div>
        <div className="account-line">
          <span className="avatar-initial" aria-hidden="true">{(session.user.name || session.user.email || 'U')[0].toUpperCase()}</span>
          <span className="account-name">{session.user.name || session.user.email}</span>
        </div>
      </aside>

      <section className="conversation-panel" aria-label="Conversation">
        <header className="conversation-header">
          <div><p className="eyebrow">TRIP PLANNING</p><h2>{activeChatId ? 'Your travel guide' : 'Where will you go?'}</h2></div>
          {activeChatId && <span className="connection-indicator">Assistant ready</span>}
        </header>
        <div className="message-scroll" aria-live="polite" aria-busy={loadingMessages || sending}>
          {!activeChatId && messages.length === 0 && !loadingMessages && (
            <div className="conversation-empty">
              <span className="empty-mark" aria-hidden="true">R</span>
              <h3>Let’s plan something memorable.</h3>
              <p>Tell your guide where you want to go, when you’re traveling, or what you love to do.</p>
            </div>
          )}
          {loadingMessages && <p className="center-status">Loading messages...</p>}
          {messages.map((message) => (
            <article
              className={`message-row ${message.role === 'user' ? 'from-user' : 'from-assistant'}`}
              key={message.id}
              dir={isArabic(message.content) ? 'rtl' : 'auto'}
            >
              <div className="message-meta">
                <strong>{message.role === 'user' ? 'You' : 'Rehla Guide'}</strong>
                {message.created_at && <time dateTime={message.created_at}>{formatChatDate(message.created_at)}</time>}
              </div>
              <p>{message.content}</p>
            </article>
          ))}
          {sending && <p className="center-status assistant-thinking">Your guide is thinking...</p>}
          <div ref={bottomRef} />
        </div>
        <div className="composer-area">
          {error && <p className="error-message inline-error" role="alert">{error}</p>}
          <form className="message-composer" onSubmit={sendMessage}>
            <label className="visually-hidden" htmlFor="message-draft">Message your travel guide</label>
            <textarea
              id="message-draft"
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
              placeholder="Ask about a destination, dates, or activities..."
              rows={2}
              maxLength={10000}
              disabled={sending}
              onKeyDown={(event) => {
                if (event.key === 'Enter' && !event.shiftKey) {
                  event.preventDefault()
                  event.currentTarget.form.requestSubmit()
                }
              }}
            />
            <button className="send-button" type="submit" disabled={sending || !draft.trim()} aria-label="Send message">
              {sending ? 'Sending...' : 'Send'}
            </button>
          </form>
          <p className="composer-hint">Enter to send · Shift + Enter for a new line</p>
        </div>
      </section>
    </main>
  )
}