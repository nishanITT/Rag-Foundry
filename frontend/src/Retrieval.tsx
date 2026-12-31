import { useRef, useEffect, useState, type FormEvent } from "react";
import { type Role, API, useProviders } from "./workspaceShared";
import { Heading, Panel } from "./workspaceComponents";
type CitationSource = {
  evidence_id: string;
  document_id?: string | null;
  document_name?: string | null;
  page_number?: number | null;
};

type ChatMessage = {
  id: string;
  role: "user" | "assistant";
  content: string;
  status?: string;
  citations?: string[];
  citationSources?: CitationSource[];
  toolsCalled?: string[];
  configVersion?: string;
  error?: boolean;
  createdAt: number;
};

type ChatThread = {
  id: string;
  title: string;
  messages: ChatMessage[];
  updatedAt: number;
};

const DEFAULT_THREAD_TITLE = "New conversation";
const CHAT_SUGGESTIONS = [
  "When does the Coastal Solar Microgrid Pilot start and how many clinics does it cover?",
  "Compare the Rural Health Pilot and the Coastal Solar Microgrid Pilot.",
  "What is the total monthly patients across active clinics in Karnataka?",
  "Which document mentions cold-chain storage for vaccines?",
];

function chatStorageKey(userId: string, collection: string) {
  return `rag-foundry.chat-threads.v1:${encodeURIComponent(collection)}:${encodeURIComponent(userId)}`;
}

function makeChatId() {
  return typeof crypto !== "undefined" && "randomUUID" in crypto
    ? crypto.randomUUID()
    : `${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

function deriveThreadTitle(text: string): string {
  const cleaned = text.trim().replace(/\s+/g, " ");
  if (!cleaned) return DEFAULT_THREAD_TITLE;
  return cleaned.length > 48 ? `${cleaned.slice(0, 45)}…` : cleaned;
}

function loadChatThreads(userId: string, collection: string): ChatThread[] {
  try {
    const raw = localStorage.getItem(chatStorageKey(userId, collection));
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter((item): item is ChatThread => {
      if (!item || typeof item !== "object") return false;
      const thread = item as Record<string, unknown>;
      return (
        typeof thread.id === "string" &&
        typeof thread.title === "string" &&
        Array.isArray(thread.messages) &&
        typeof thread.updatedAt === "number"
      );
    });
  } catch {
    return [];
  }
}

export default function Retrieval({
  collection,
  token,
  userId,
  role,
  dataScopes,
}: {
  collection: string;
  token: string;
  userId: string;
  role: Role;
  dataScopes: Array<"shared" | "confidential">;
}) {
  const isEndUser = role === "End User";
  const [threads, setThreads] = useState<ChatThread[]>(() =>
    loadChatThreads(userId, collection),
  );
  const [activeThreadId, setActiveThreadId] = useState<string>(() => {
    const existing = loadChatThreads(userId, collection);
    return existing[0]?.id ?? "";
  });
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editValue, setEditValue] = useState("");
  const editInputRef = useRef<HTMLInputElement>(null);
  const composerRef = useRef<HTMLTextAreaElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const activeRequestRef = useRef<AbortController | null>(null);

  function cancelActiveRequest() {
    if (activeRequestRef.current) {
      activeRequestRef.current.abort();
      activeRequestRef.current = null;
    }
    setBusy(false);
    setLiveTools([]);
    setLiveStatus("");
  }

  const [question, setQuestion] = useState("");
  const [dataScope, setDataScope] = useState<"shared" | "confidential">(
    "shared",
  );
  const { providers, status: providerStatus } = useProviders(token);
  const [modelProvider, setModelProvider] = useState<string>("");
  const [busy, setBusy] = useState(false);
  const [liveTools, setLiveTools] = useState<
    Array<{ tool: string; state: "running" | "done" | "error" }>
  >([]);
  const [liveStatus, setLiveStatus] = useState("");

  const activeThread = threads.find((item) => item.id === activeThreadId);
  const messages = activeThread?.messages ?? [];

  const activeDataScope =
    dataScopes.includes("confidential") && !dataScopes.includes("shared")
      ? "confidential"
      : dataScope;

  useEffect(() => {
    try {
      localStorage.setItem(
        chatStorageKey(userId, collection),
        JSON.stringify(threads),
      );
    } catch {
      // Conversations remain available in memory if browser storage is unavailable.
    }
  }, [threads, userId, collection]);

  useEffect(() => {
    if (editingId) editInputRef.current?.focus();
  }, [editingId]);

  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
  }, [messages.length, busy, activeThreadId]);

  useEffect(() => {
    composerRef.current?.focus();
  }, [activeThreadId, busy]);

  // Load server-side conversation list for the current user & workspace.
  useEffect(() => {
    if (!collection.trim() || !token) return;
    let active = true;
    const encoded = encodeURIComponent(collection.trim());
    fetch(`${API}/collections/${encoded}/conversations`, {
      headers: { Authorization: token },
    })
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (!active || !data || !Array.isArray(data.conversations)) return;
        const serverThreads: ChatThread[] = data.conversations.map(
          (row: Record<string, unknown>) => ({
            id: String(row.conversation_id),
            title:
              typeof row.title === "string" && row.title.trim()
                ? row.title
                : DEFAULT_THREAD_TITLE,
            messages: [],
            updatedAt: row.updated_at
              ? Date.parse(String(row.updated_at)) || Date.now()
              : Date.now(),
          }),
        );
        if (serverThreads.length > 0) {
          setThreads((current) => {
            const byId = new Map(current.map((t) => [t.id, t]));
            return serverThreads.map((st) => {
              const local = byId.get(st.id);
              return local && local.messages.length > 0
                ? { ...st, messages: local.messages }
                : st;
            });
          });
          setActiveThreadId((prev) =>
            serverThreads.some((t) => t.id === prev)
              ? prev
              : serverThreads[0].id,
          );
        }
      })
      .catch(() => undefined);
    return () => {
      active = false;
    };
  }, [collection, token]);

  // Fetch server-side messages when switching to a thread that has none loaded yet.
  const loadedThreadsRef = useRef(new Set<string>());
  useEffect(() => {
    if (!activeThreadId || !collection.trim() || !token) return;
    const target = threads.find((t) => t.id === activeThreadId);
    if (!target || target.messages.length > 0) return;
    const loadedKey = `${userId}:${collection}:${activeThreadId}`;
    if (loadedThreadsRef.current.has(loadedKey)) return;
    if (!/^[0-9a-f-]{36}$/i.test(activeThreadId)) return;
    let active = true;
    const encoded = encodeURIComponent(collection.trim());
    fetch(
      `${API}/collections/${encoded}/conversations/${encodeURIComponent(activeThreadId)}`,
      { headers: { Authorization: token } },
    )
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (!active || !data || !Array.isArray(data.messages)) return;
        loadedThreadsRef.current.add(loadedKey);
        const loaded: ChatMessage[] = data.messages.map(
          (m: Record<string, unknown>) => ({
            id: String(m.message_id),
            role: m.role === "user" ? "user" : "assistant",
            content: typeof m.content === "string" ? m.content : "",
            status: typeof m.status === "string" ? m.status : undefined,
            citations: Array.isArray(m.citations)
              ? m.citations.filter((c): c is string => typeof c === "string")
              : undefined,
            toolsCalled: Array.isArray(m.tools_called)
              ? m.tools_called.filter((t): t is string => typeof t === "string")
              : undefined,
            configVersion:
              typeof m.config_version === "string"
                ? m.config_version
                : undefined,
            error: Boolean(m.error),
            createdAt: m.created_at
              ? Date.parse(String(m.created_at)) || Date.now()
              : Date.now(),
          }),
        );
        if (loaded.length > 0) {
          setThreads((current) =>
            current.map((t) =>
              t.id === activeThreadId ? { ...t, messages: loaded } : t,
            ),
          );
        }
      })
      .catch(() => undefined);
    return () => {
      active = false;
    };
  }, [activeThreadId, collection, token, threads, userId]);

  async function ensureServerConversation(
    title: string,
    existingId: string,
  ): Promise<string> {
    if (/^[0-9a-f-]{36}$/i.test(existingId)) return existingId;
    if (!collection.trim() || !token) return existingId;
    try {
      const response = await fetch(
        `${API}/collections/${encodeURIComponent(collection.trim())}/conversations`,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Authorization: token,
          },
          body: JSON.stringify({ title }),
        },
      );
      if (!response.ok) return existingId;
      const data = await response.json().catch(() => null);
      if (data && typeof data.conversation_id === "string") {
        return data.conversation_id;
      }
    } catch {
      // Fall back to local thread ID if server is offline.
    }
    return existingId;
  }

  function startNewThread() {
    cancelActiveRequest();
    const thread: ChatThread = {
      id: makeChatId(),
      title: DEFAULT_THREAD_TITLE,
      messages: [],
      updatedAt: Date.now(),
    };
    setThreads((current) => [thread, ...current]);
    setActiveThreadId(thread.id);
    setQuestion("");
  }

  function deleteThread(threadId: string) {
    if (activeThreadId === threadId) {
      cancelActiveRequest();
    }
    setThreads((current) => {
      const next = current.filter((item) => item.id !== threadId);
      if (activeThreadId === threadId) {
        setActiveThreadId(next[0]?.id ?? "");
      }
      return next;
    });
    if (/^[0-9a-f-]{36}$/i.test(threadId) && token) {
      void fetch(
        `${API}/collections/${encodeURIComponent(collection.trim())}/conversations/${encodeURIComponent(threadId)}`,
        { method: "DELETE", headers: { Authorization: token } },
      ).catch(() => undefined);
    }
  }

  function commitRename() {
    if (editingId && editValue.trim()) {
      const nextTitle = editValue.trim();
      const targetId = editingId;
      setThreads((current) =>
        current.map((item) =>
          item.id === targetId
            ? { ...item, title: nextTitle, updatedAt: Date.now() }
            : item,
        ),
      );
      if (/^[0-9a-f-]{36}$/i.test(targetId) && token) {
        void fetch(
          `${API}/collections/${encodeURIComponent(collection.trim())}/conversations/${encodeURIComponent(targetId)}`,
          {
            method: "PATCH",
            headers: {
              "Content-Type": "application/json",
              Authorization: token,
            },
            body: JSON.stringify({ title: nextTitle }),
          },
        ).catch(() => undefined);
      }
    }
    setEditingId(null);
  }

  async function sendQuestion(rawText: string) {
    const trimmed = rawText.trim();
    if (!trimmed || busy) return;

    const now = Date.now();
    let threadId = activeThreadId;
    const derivedTitle = deriveThreadTitle(trimmed);
    if (!threadId || !threads.some((item) => item.id === threadId)) {
      const serverId = await ensureServerConversation(
        derivedTitle,
        makeChatId(),
      );
      const created: ChatThread = {
        id: serverId,
        title: derivedTitle,
        messages: [],
        updatedAt: now,
      };
      threadId = created.id;
      setThreads((current) => [created, ...current]);
      setActiveThreadId(created.id);
    } else if (!/^[0-9a-f-]{36}$/i.test(threadId)) {
      const currentThread = threads.find((item) => item.id === threadId);
      const serverId = await ensureServerConversation(
        currentThread?.title && currentThread.title !== DEFAULT_THREAD_TITLE
          ? currentThread.title
          : derivedTitle,
        threadId,
      );
      if (serverId !== threadId) {
        const oldId = threadId;
        threadId = serverId;
        setThreads((current) =>
          current.map((item) =>
            item.id === oldId ? { ...item, id: serverId } : item,
          ),
        );
        setActiveThreadId(serverId);
      }
    }

    const userMsg: ChatMessage = {
      id: makeChatId(),
      role: "user",
      content: trimmed,
      createdAt: now,
    };
    setThreads((current) =>
      current.map((item) => {
        if (item.id !== threadId) return item;
        const isFirst = item.messages.length === 0;
        return {
          ...item,
          title:
            isFirst && item.title === DEFAULT_THREAD_TITLE
              ? deriveThreadTitle(trimmed)
              : item.title,
          messages: [...item.messages, userMsg],
          updatedAt: now,
        };
      }),
    );
    if (activeRequestRef.current) {
      activeRequestRef.current.abort();
    }
    const controller = new AbortController();
    activeRequestRef.current = controller;
    setQuestion("");
    setBusy(true);
    setLiveTools([]);
    setLiveStatus("Planning tool call…");

    try {
      const requestInit: RequestInit = {
        method: "POST",
        signal: controller.signal,
        headers: {
          "Content-Type": "application/json",
          ...(token ? { Authorization: token } : {}),
        },
        body: JSON.stringify({
          collection_id: collection.trim(),
          question: trimmed,
          data_scope: activeDataScope,
          conversation_id: /^[0-9a-f-]{36}$/i.test(threadId) ? threadId : null,
          ...(modelProvider ? { model_provider: modelProvider } : {}),
        }),
      };
      let response = await fetch(`${API}/retrieval/answer/stream`, requestInit);
      if (response.status === 404 || response.status === 405) {
        setLiveStatus("Searching authorized sources…");
        response = await fetch(`${API}/retrieval/answer`, requestInit);
        const fallbackData = await response.json().catch(() => ({}));
        if (!response.ok) {
          throw new Error(
            fallbackData.detail ?? `Request failed (${response.status})`,
          );
        }
        const assistantMsg: ChatMessage = {
          id: makeChatId(),
          role: "assistant",
          content:
            typeof fallbackData.answer === "string" ? fallbackData.answer : "",
          status:
            typeof fallbackData.status === "string"
              ? fallbackData.status
              : "unavailable",
          citations: Array.isArray(fallbackData.citations)
            ? fallbackData.citations.filter(
                (item: unknown): item is string => typeof item === "string",
              )
            : [],
          citationSources: Array.isArray(fallbackData.citation_sources)
            ? (fallbackData.citation_sources as CitationSource[])
            : [],
          toolsCalled: Array.isArray(fallbackData.tools_called)
            ? fallbackData.tools_called.filter(
                (item: unknown): item is string => typeof item === "string",
              )
            : [],
          configVersion:
            typeof fallbackData.configuration_version === "string" ||
            typeof fallbackData.configuration_version === "number"
              ? String(fallbackData.configuration_version)
              : "",
          createdAt: Date.now(),
        };
        setThreads((current) =>
          current.map((item) =>
            item.id === threadId
              ? {
                  ...item,
                  messages: [...item.messages, assistantMsg],
                  updatedAt: Date.now(),
                }
              : item,
          ),
        );
        return;
      }
      if (!response.ok) {
        const errData = await response.json().catch(() => ({}));
        throw new Error(
          errData.detail ?? `Request failed (${response.status})`,
        );
      }
      if (!response.body) {
        throw new Error("Streaming response body is unavailable.");
      }
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let finalPayload: Record<string, unknown> | null = null;
      const observedTools: string[] = [];

      const handleEvent = (event: Record<string, unknown>) => {
        if (event.type === "tool_start" && typeof event.tool === "string") {
          const toolName = event.tool;
          observedTools.push(toolName);
          setLiveStatus(`Calling ${toolName}…`);
          setLiveTools((current) => [
            ...current,
            { tool: toolName, state: "running" },
          ]);
        } else if (
          event.type === "tool_end" &&
          typeof event.tool === "string"
        ) {
          const toolName = event.tool;
          const ok = Boolean(event.ok);
          setLiveTools((current) => {
            const next = [...current];
            for (let idx = next.length - 1; idx >= 0; idx -= 1) {
              if (
                next[idx].tool === toolName &&
                next[idx].state === "running"
              ) {
                next[idx] = { tool: toolName, state: ok ? "done" : "error" };
                break;
              }
            }
            return next;
          });
        } else if (
          event.type === "status" &&
          typeof event.message === "string"
        ) {
          setLiveStatus(event.message);
        } else if (event.type === "result") {
          finalPayload = event;
        } else if (event.type === "error") {
          throw new Error(
            typeof event.detail === "string"
              ? event.detail
              : "Retrieval failed.",
          );
        }
      };

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split("\n");
        buffer = lines.pop() ?? "";
        for (const rawLine of lines) {
          const line = rawLine.trim();
          if (!line) continue;
          const parsed = JSON.parse(line) as Record<string, unknown>;
          handleEvent(parsed);
        }
      }
      if (buffer.trim()) {
        handleEvent(JSON.parse(buffer.trim()) as Record<string, unknown>);
      }
      if (!finalPayload) {
        throw new Error("Retrieval stream ended without a final answer.");
      }
      const data = finalPayload as Record<string, unknown>;
      const toolsCalled = Array.isArray(data.tools_called)
        ? data.tools_called.filter(
            (item): item is string => typeof item === "string",
          )
        : observedTools;
      const assistantMsg: ChatMessage = {
        id: makeChatId(),
        role: "assistant",
        content: typeof data.answer === "string" ? data.answer : "",
        status: typeof data.status === "string" ? data.status : "unavailable",
        citations: Array.isArray(data.citations)
          ? data.citations.filter(
              (item): item is string => typeof item === "string",
            )
          : [],
        citationSources: Array.isArray(data.citation_sources)
          ? (data.citation_sources as CitationSource[])
          : [],
        toolsCalled,
        configVersion:
          typeof data.configuration_version === "string" ||
          typeof data.configuration_version === "number"
            ? String(data.configuration_version)
            : "",
        createdAt: Date.now(),
      };
      setThreads((current) =>
        current.map((item) =>
          item.id === threadId
            ? {
                ...item,
                messages: [...item.messages, assistantMsg],
                updatedAt: Date.now(),
              }
            : item,
        ),
      );
    } catch (cause) {
      if (cause instanceof DOMException && cause.name === "AbortError") {
        return;
      }
      const errorMsg: ChatMessage = {
        id: makeChatId(),
        role: "assistant",
        content:
          cause instanceof Error
            ? cause.message
            : "Could not reach retrieval API.",
        error: true,
        createdAt: Date.now(),
      };
      setThreads((current) =>
        current.map((item) =>
          item.id === threadId
            ? {
                ...item,
                messages: [...item.messages, errorMsg],
                updatedAt: Date.now(),
              }
            : item,
        ),
      );
    } finally {
      if (activeRequestRef.current === controller) {
        activeRequestRef.current = null;
        setBusy(false);
        setLiveTools([]);
        setLiveStatus("");
      }
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    void sendQuestion(question);
  }

  const orderedThreads = [...threads].sort(
    (left, right) => right.updatedAt - left.updatedAt,
  );

  return (
    <>
      <Heading
        eyebrow={isEndUser ? "ASSISTANT" : "ASSISTANT · PLAYGROUND"}
        title={isEndUser ? "Assistant" : "Ask your knowledge base"}
        text={
          isEndUser
            ? "Ask questions across your authorized documents and data."
            : "Test the single-agent retrieval route and inspect returned citations."
        }
        action={
          !isEndUser ? (
            <span className="published-chip">
              <i /> Host-published config
            </span>
          ) : undefined
        }
      />
      <div className="playground user-mode">
        <Panel className="chat-shell">
          <aside className="thread-sidebar" aria-label="Conversations">
            <button
              type="button"
              className="new-thread-btn"
              onClick={startNewThread}
            >
              <span>＋</span> New conversation
            </button>
            <div className="thread-sidebar-label">Recent</div>
            <nav className="thread-list">
              {orderedThreads.length === 0 ? (
                <div className="thread-empty">No conversations yet.</div>
              ) : (
                orderedThreads.map((thread) => {
                  const isActive = thread.id === activeThreadId;
                  return (
                    <div
                      key={thread.id}
                      className={`thread-row ${isActive ? "active" : ""}`}
                    >
                      {editingId === thread.id ? (
                        <input
                          ref={editInputRef}
                          className="thread-rename-input"
                          value={editValue}
                          onChange={(event) => setEditValue(event.target.value)}
                          onBlur={commitRename}
                          onKeyDown={(event) => {
                            if (event.key === "Enter") commitRename();
                            if (event.key === "Escape") setEditingId(null);
                          }}
                        />
                      ) : (
                        <button
                          type="button"
                          className="thread-select-btn"
                          onClick={() => setActiveThreadId(thread.id)}
                        >
                          <span className="thread-icon">▤</span>
                          <span className="thread-title">{thread.title}</span>
                        </button>
                      )}
                      {editingId !== thread.id && (
                        <div className="thread-actions">
                          <button
                            type="button"
                            aria-label="Rename conversation"
                            title="Rename"
                            onClick={() => {
                              setEditingId(thread.id);
                              setEditValue(thread.title);
                            }}
                          >
                            ✎
                          </button>
                          <button
                            type="button"
                            aria-label="Delete conversation"
                            title="Delete"
                            onClick={() => deleteThread(thread.id)}
                          >
                            ✕
                          </button>
                        </div>
                      )}
                    </div>
                  );
                })
              )}
            </nav>
            <div className="thread-storage-note">
              Saved locally in this browser
            </div>
          </aside>
          <div className="chat-main">
            <div className="chat-head">
              <span className="spark">✦</span>
              <div>
                <b>{activeThread?.title ?? "RAG assistant"}</b>
                <small>
                  {isEndUser
                    ? "Grounded answers with citations"
                    : "One agent · configured tool registry"}
                </small>
              </div>
              <span className="ready-chip">{busy ? "Searching" : "Ready"}</span>
            </div>
            <div className="chat-content" ref={scrollRef}>
              {messages.length === 0 && !busy ? (
                <div className="chat-empty">
                  <span className="big-spark">✦</span>
                  <h2>Start with a question</h2>
                  <p>Ask about content in your authorized collection.</p>
                  {CHAT_SUGGESTIONS.map((suggestion) => (
                    <button
                      type="button"
                      key={suggestion}
                      onClick={() => void sendQuestion(suggestion)}
                    >
                      {suggestion}
                      <span>↗</span>
                    </button>
                  ))}
                </div>
              ) : (
                <div className="messages">
                  {messages.map((message) =>
                    message.role === "user" ? (
                      <div className="user-bubble" key={message.id}>
                        {message.content}
                      </div>
                    ) : message.error ? (
                      <div
                        className="error-message chat-msg-gap"
                        key={message.id}
                      >
                        {message.content}
                      </div>
                    ) : (
                      <div className="answer" key={message.id}>
                        <div>
                          <span className="spark">✦</span>
                          <b>Answer</b>
                          {message.status && (
                            <span className={`status-chip ${message.status}`}>
                              {message.status}
                            </span>
                          )}
                          {message.configVersion && (
                            <span className="subtle-tag">
                              v{message.configVersion}
                            </span>
                          )}
                        </div>
                        <p>{message.content}</p>
                        {message.toolsCalled &&
                          message.toolsCalled.length > 0 && (
                            <section className="tool-trace-list">
                              <small>TOOLS CALLED</small>
                              <div className="tool-trace-chips">
                                {message.toolsCalled.map((tool, idx) => (
                                  <span
                                    className="tool-trace-chip"
                                    key={`${tool}-${idx}`}
                                  >
                                    ⚙ {tool}
                                  </span>
                                ))}
                              </div>
                            </section>
                          )}
                        {message.citations && message.citations.length > 0 && (
                          <section className="citation-list">
                            <small>CITED REPORTS</small>
                            {(message.citationSources && message.citationSources.length > 0
                              ? message.citationSources
                              : message.citations.map((id) => ({
                                  evidence_id: id,
                                  document_id: null,
                                  document_name: null,
                                  page_number: null,
                                }))
                            ).map((source) => {
                              const label = source.document_name
                                ? source.page_number
                                  ? `${source.document_name} · p.${source.page_number}`
                                  : source.document_name
                                : source.evidence_id;
                              if (source.document_id) {
                                return (
                                  <button
                                    type="button"
                                    className="citation citation-link"
                                    key={`${source.evidence_id}-${source.page_number ?? ""}`}
                                    title={`Open ${source.document_name ?? source.document_id}`}
                                    onClick={async () => {
                                      try {
                                        const params = new URLSearchParams({
                                          collection_id: collection.trim(),
                                          data_scope: activeDataScope,
                                        });
                                        const resp = await fetch(
                                          `${API}/retrieval/documents/${encodeURIComponent(source.document_id!)}/file?${params.toString()}`,
                                          { headers: token ? { Authorization: token } : {} },
                                        );
                                        if (!resp.ok) {
                                          throw new Error(`Unable to open document (${resp.status})`);
                                        }
                                        const blob = await resp.blob();
                                        const url = URL.createObjectURL(blob);
                                        const pageHash = source.page_number ? `#page=${source.page_number}` : "";
                                        window.open(`${url}${pageHash}`, "_blank", "noopener,noreferrer");
                                        window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
                                      } catch (err) {
                                        console.error(err);
                                      }
                                    }}
                                  >
                                    📄 {label}
                                  </button>
                                );
                              }
                              return (
                                <span className="citation" key={source.evidence_id}>
                                  ▤ {label}
                                </span>
                              );
                            })}
                          </section>
                        )}
                      </div>
                    ),
                  )}
                  {busy && (
                    <div className="pending-answer chat-msg-gap tool-live-box">
                      <div className="tool-live-status">
                        {liveStatus || "Planning tool call…"}
                      </div>
                      {liveTools.length > 0 && (
                        <div className="tool-trace-chips">
                          {liveTools.map((entry, idx) => (
                            <span
                              className={`tool-trace-chip ${entry.state}`}
                              key={`${entry.tool}-${idx}`}
                            >
                              {entry.state === "running"
                                ? "◌"
                                : entry.state === "done"
                                  ? "✓"
                                  : "!"}{" "}
                              {entry.tool}
                            </span>
                          ))}
                        </div>
                      )}
                    </div>
                  )}
                </div>
              )}
            </div>
            <form className="composer" onSubmit={submit}>
              <div className="composer-options">
                {dataScopes.includes("confidential") &&
                  dataScopes.includes("shared") && (
                    <label className="composer-scope">
                      Search scope
                      <select
                        value={activeDataScope}
                        onChange={(event) =>
                          setDataScope(
                            event.target.value as "shared" | "confidential",
                          )
                        }
                      >
                        <option value="shared">Shared data</option>
                        <option value="confidential">
                          Shared and confidential data
                        </option>
                      </select>
                    </label>
                  )}
                <label className="composer-scope">
                  Model
                  <select
                    value={modelProvider}
                    onChange={(event) => setModelProvider(event.target.value)}
                  >
                    <option value="">
                      Default (
                      {providers.find((p) => p.is_default)?.label ?? "backend"})
                    </option>
                    {providerStatus !== "ready" && (
                      <option disabled>
                        {providerStatus === "loading" ? "Loading providers…" : "Provider list unavailable"}
                      </option>
                    )}
                    {providers.map((item) => (
                      <option
                        key={item.provider}
                        value={item.provider}
                        disabled={!item.configured}
                      >
                        {item.label}
                        {item.configured ? "" : " (not configured)"}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
              <textarea
                ref={composerRef}
                value={question}
                onChange={(event) => setQuestion(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && !event.shiftKey) {
                    event.preventDefault();
                    if (!busy && question.trim()) void sendQuestion(question);
                  }
                }}
                rows={2}
                placeholder="Ask a question about your sources…"
              />
              <div>
                <small>Enter to send · Shift+Enter for newline</small>
                <button className="primary" disabled={busy || !question.trim()}>
                  {busy ? "Searching…" : "Send ↑"}
                </button>
              </div>
              <p className="composer-disclaimer">
                Answers are grounded in your authorized sources. Citations are
                shown for verification.
              </p>
            </form>
          </div>
        </Panel>
      </div>
    </>
  );
}
