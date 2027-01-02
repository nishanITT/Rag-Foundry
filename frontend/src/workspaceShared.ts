import { useState, useEffect } from "react";
import { canRoleOpen } from "./access.js";
export type Page =
  | "Overview"
  | "Ingestion"
  | "Retrieval"
  | "Configuration"
  | "Evaluations"
  | "Access";
export type Role = "Platform Manager" | "Admin" | "End User";
export const ALL_ROLES: Role[] = ["Admin", "Platform Manager", "End User"];
export type Session = {
  token: string;
  userId: string;
  role: Role;
  roles: Role[];
  dataScopes: Array<"shared" | "confidential">;
  expiresAt: number;
};
const configuredApiBase = import.meta.env.VITE_API_BASE_URL ?? "";
export const API = configuredApiBase.endsWith("/")
  ? configuredApiBase.slice(0, -1)
  : configuredApiBase;
export const nav: { label: Page; icon: string; group: string }[] = [
  { label: "Overview", icon: "▦", group: "WORKSPACE" },
  { label: "Ingestion", icon: "↥", group: "DATA" },
  { label: "Retrieval", icon: "⌕", group: "ASSISTANT" },
  { label: "Configuration", icon: "⚙", group: "ASSISTANT" },
  { label: "Evaluations", icon: "◫", group: "QUALITY" },
  { label: "Access", icon: "♙", group: "WORKSPACE" },
];
export function normalizeRoles(input: unknown, fallback: Role): Role[] {
  if (!Array.isArray(input)) return [fallback];
  const valid = input.filter(
    (item): item is Role =>
      item === "Admin" || item === "Platform Manager" || item === "End User",
  );
  if (!valid.length) return [fallback];
  return ALL_ROLES.filter((role) => valid.includes(role));
}
export function roleShort(role: Role): string {
  if (role === "Platform Manager") return "PM";
  if (role === "Admin") return "AD";
  return "EU";
}
export function canOpen(roles: Role[], page: Page) {
  return roles.some((role) => canRoleOpen(role, page));
}

export type ProviderOption = {
  provider: "local" | "groq" | "gemini";
  label: string;
  configured: boolean;
  default_model: string;
  is_default: boolean;
};

type ProviderState = {
  providers: ProviderOption[];
  status: "loading" | "unavailable" | "ready";
};

export function useProviders(token: string): ProviderState {
  const [result, setResult] = useState<{ token: string; state: ProviderState } | null>(null);
  useEffect(() => {
    if (!token) return;
    const controller = new AbortController();
    fetch(`${API}/providers`, {
      headers: { Authorization: token },
      signal: controller.signal,
    })
      .then(async (response) => {
        if (!response.ok) throw new Error("Provider lookup failed");
        const data = await response.json();
        if (!Array.isArray(data.providers)) throw new Error("Invalid provider response");
        if (!controller.signal.aborted) {
          setResult({ token, state: { providers: data.providers, status: "ready" } });
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) {
          setResult({ token, state: { providers: [], status: "unavailable" } });
        }
      });
    return () => controller.abort();
  }, [token]);
  return result?.token === token ? result.state : { providers: [], status: "loading" };
}

export type WorkspaceItem = {
  collection_id: string;
  name: string;
  description?: string;
};

export const SESSION_STORAGE_KEY = "rag_foundry_session_v1";

export function loadStoredSession(): Session | null {
  try {
    const raw = localStorage.getItem(SESSION_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<Session>;
    if (!parsed || typeof parsed.token !== "string" || !parsed.token.trim()) {
      return null;
    }
    return parsed as Session;
  } catch {
    return null;
  }
}

export type TrackedIngestionJob = { jobId: string; collection: string };

export function mergeTrackedJobs(
  current: TrackedIngestionJob[],
  added: TrackedIngestionJob[],
): TrackedIngestionJob[] {
  const known = new Set(
    current.map((job) => `${job.collection}\u0000${job.jobId}`),
  );
  const unique = added.filter((job) => {
    const key = `${job.collection}\u0000${job.jobId}`;
    if (known.has(key)) return false;
    known.add(key);
    return true;
  });
  return [...unique, ...current];
}

export async function fetchDefaultWorkspace(token: string): Promise<unknown> {
  const response = await fetch(`${API}/workspace`, { headers: { Authorization: token } });
  return response.ok ? response.json() : null;
}
