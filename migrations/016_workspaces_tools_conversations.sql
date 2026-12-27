-- Multiple workspaces (use cases), custom tools (SQL/HTTP/MCP/web_search),
-- and server-side conversation history for multi-turn retrieval.

CREATE TABLE IF NOT EXISTS workspaces (
    collection_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    created_by TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

INSERT INTO workspaces (collection_id, name, description, created_by)
VALUES ('workspace', 'Current workspace', 'Default workspace for documents, tables, and retrieval.', 'system')
ON CONFLICT (collection_id) DO NOTHING;

CREATE TABLE IF NOT EXISTS custom_tools (
    tool_id TEXT PRIMARY KEY,
    collection_id TEXT NOT NULL REFERENCES workspaces(collection_id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('sql', 'http', 'mcp', 'web_search')),
    description TEXT NOT NULL,
    config JSONB NOT NULL DEFAULT '{}'::jsonb,
    input_schema JSONB NOT NULL DEFAULT '{"type":"object","properties":{},"required":[],"additionalProperties":false}'::jsonb,
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    created_by TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (collection_id, name)
);

CREATE INDEX IF NOT EXISTS idx_custom_tools_collection
    ON custom_tools (collection_id);

CREATE TABLE IF NOT EXISTS conversations (
    conversation_id TEXT PRIMARY KEY,
    collection_id TEXT NOT NULL REFERENCES workspaces(collection_id) ON DELETE CASCADE,
    user_id TEXT NOT NULL,
    title TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_conversations_collection_user
    ON conversations (collection_id, user_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS conversation_messages (
    message_id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversations(conversation_id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content TEXT NOT NULL,
    status TEXT,
    citations JSONB NOT NULL DEFAULT '[]'::jsonb,
    tools_called JSONB NOT NULL DEFAULT '[]'::jsonb,
    config_version TEXT,
    is_error BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_conversation_messages_conv
    ON conversation_messages (conversation_id, created_at ASC);
