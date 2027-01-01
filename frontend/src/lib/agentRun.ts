/**
 * Streaming client for the agent-run proxy.
 *
 * Runs stream from a Lambda MicroVM (up to 8 hours) whose endpoint is minted by
 * the API Gateway control plane (`POST /v1/agent-run/session`). The MicroVM
 * forwards the Auth0 token to AgentCore, which validates it; the runtime
 * streams normalized SSE frames. Set `VITE_AGENT_RUN_MICROVM=true` for the
 * MicroVM path, or point `VITE_AGENT_RUN_URL` at the local worker (dev).
 */

import { API_BASE_URL } from './api'
import type { RunResourceOverrides } from './agents'

export type AgentUsage = Record<string, number | null>

/** Context-window fill for the conversation, reported by the runtime. */
export type ContextBreakdown = {
  /** System prompt tokens. */
  system: number
  /** Tool/function schema tokens. */
  tools: number
  /** Conversation history tokens. */
  messages: number
}

export type RunContext = {
  usedTokens: number
  limitTokens: number
  /** usedTokens / limitTokens (0–1+). */
  ratio: number
  /** True once the conversation has reached the model's context limit. */
  full: boolean
  /** Per-component token split (system prompt / tools / history). */
  breakdown?: ContextBreakdown
}

export type AgentPlanTodo = {
  id: string
  title: string
  detail?: string
  tool?: string
  query?: string
}

export type AgentPlanSubQuery = {
  id: string
  query: string
  todos: AgentPlanTodo[]
}

/** A citation source extracted from a tool result (web page or KB document). */
export type AgentSource = {
  kind: 'web' | 'knowledge'
  /** Run-global citation number, matching the inline ``[n]`` in the answer. */
  index?: number
  title: string
  url?: string
  subtitle?: string
  snippet?: string
  /** Knowledge sources: the document to preview and the cited page. */
  documentId?: string
  knowledgeBaseId?: string
  contentType?: string
  page?: number
  /** Web sources: preview assets returned by the search provider. */
  favicon?: string
  image?: string
  /** Web sources: publication date (ISO-8601 UTC) when the provider reports one. */
  publishedAt?: string | null
  /**
   * In-app page this source documents, when the source is platform knowledge.
   * AI Assistant links it; the agent chat carousel does not use it.
   */
  route?: string
}

/** A skill folded into the agent's system prompt (not a tool). */
export type AgentSkillRef = {
  id?: string
  name: string
}

/**
 * One long-term memory record injected into this run.
 *
 * Retrieved by similarity and re-sent on every model call, so an answer that
 * recites a stored preference reads as hallucination unless the run says what
 * memory was in context.
 */
export type AgentMemoryRef = {
  /** The record text (already capped by the runtime). */
  text: string
  /** Cosine similarity to the user's ask (0–1), when the store reports it. */
  score?: number | null
  /** The store that supplied it. */
  store?: string
}

/** A storage file attached to a run (downloaded and extracted server-side). */
export type AgentAttachmentRef = {
  id?: string
  fileName: string
  chars?: number
}

/**
 * Cache provenance for a tool result: whether it was served from a cache
 * (and which one) instead of being recomputed.
 */
export type AgentToolCache = {
  hit: boolean
  /** How the result was served: an exact key hit, a semantic (nearest-query) hit, or not cached. */
  kind?: 'exact' | 'semantic' | 'none'
  /** The backend that answered: `redis`, `s3vectors`, `dynamodb` or `none`. */
  backend?: string
  /** Semantic hits only: cosine similarity of the matched query. */
  similarity?: number
}

/** One walked knowledge-graph relationship: subject → predicate → object. */
export type AgentToolGraphRelationship = {
  subject: string
  predicate: string
  object: string
  /** 0 = the entity matched the question; higher = reached by traversal. */
  hop?: number | null
}

/**
 * Graph provenance for a knowledge search: how the graph produced the passages
 * (and whether the hybrid legs answered instead because the graph had nothing).
 */
export type AgentToolGraph = {
  enabled?: boolean
  /** `graph` = the graph answered; `hybrid` = a hybrid knowledge base or an opt-out. */
  strategy?: 'graph' | 'hybrid'
  /** True when the graph found nothing and the hybrid legs answered the query. */
  fallback?: boolean
  reason?: string
  seeds?: number
  nodes?: number
  edges?: number
  parents?: number
  relationships?: AgentToolGraphRelationship[]
}

export type AgentRunEvent =
  | {
      type: 'run.started'
      runId: string
      agentId: string
      sessionId: string
      /** The model the runtime is using (present when the agent's model is "auto"). */
      model?: string
      auto?: { selected: string }
    }
  | { type: 'skills'; skills?: AgentSkillRef[] }
  | { type: 'memory'; count?: number; entries?: AgentMemoryRef[] }
  | { type: 'attachments'; files?: AgentAttachmentRef[] }
  | { type: 'plan.started' }
  | { type: 'tuning.warming'; family: string; name?: string; etaSeconds?: number }
  | { type: 'tuning.warm'; family: string; copies?: number; warmUntil?: string | null }
  | {
      type: 'plan'
      understanding?: string
      subQueries?: AgentPlanSubQuery[]
    }
  | { type: 'text'; data: string }
  | { type: 'tool.start'; name: string; toolUseId?: string; input?: unknown }
  | { type: 'tool.input'; toolUseId?: string; input?: unknown }
  | { type: 'tool.stream'; name?: string; toolUseId?: string; data?: unknown }
  | {
      type: 'tool.result'
      toolUseId?: string
      status?: string
      data?: string
      input?: unknown
      sources?: AgentSource[]
      /** Whether the result came from a cache (and which one). */
      cache?: AgentToolCache
      /** Knowledge-graph provenance (only on a Graph RAG knowledge search). */
      graph?: AgentToolGraph
    }
  | {
      /** Human-in-the-loop: the run paused for the user's answer. */
      type: 'question'
      questionId: string
      question: string
      options?: string[]
      allowCustom?: boolean
      /** Present when a resumed turn is replayed from the transcript. */
      answer?: string
    }
  | {
      type: 'run.completed'
      stopReason?: string
      usage?: AgentUsage
      /**
       * AI Assistant's final answer text. The agent runtime does not send it (its answer
       * arrives as `text` frames), but AI Assistant's `FrameWriter` does — and the widget
       * needs it: the reducer blanks the accumulated answer when a tool call
       * starts, so a turn that streamed its text *before* its last tool call
       * would otherwise render as "No answer."
       */
      text?: string
      /** AI Assistant's run-global citations, including ones gathered before any tool call. */
      sources?: AgentSource[]
    }
  | { type: 'trace'; traceId?: string | null; traceUrl?: string | null }
  | {
      type: 'context'
      usedTokens: number
      limitTokens: number
      ratio: number
      full: boolean
      breakdown?: ContextBreakdown
    }
  | { type: 'run.error'; message: string }

const RUN_URL = (import.meta.env.VITE_AGENT_RUN_URL ?? '').replace(/\/+$/, '')
// When true, runs stream from a Lambda MicroVM (up to 8 hours, vs the
// 15-minute Function cap). The session is bootstrapped through API Gateway
// (`POST /v1/agent-run/session`, JWT-authorised at the gateway), which launches
// the MicroVM and returns its endpoint + ingress token. When false (local dev),
// stream straight from `RUN_URL/invocations`.
const USE_MICROVM = (import.meta.env.VITE_AGENT_RUN_MICROVM ?? '') === 'true'

export function agentRunConfigured(): boolean {
  return USE_MICROVM || RUN_URL.length > 0
}

/** Wire shape from the control plane (`expiresAt` is an ISO timestamp). */
type MicrovmSessionResponse = { endpoint: string; token: string; expiresAt: string }
type MicrovmSession = { endpoint: string; token: string; expiresAt: number }
let cachedSession: MicrovmSession | null = null

// Reuse a MicroVM session only while it still has a comfortable margin left: a
// MicroVM is launched on demand and terminates after it has been idle for a
// while, so a stale endpoint must be re-bootstrapped before then.
const SESSION_REUSE_MARGIN_MS = 10 * 60 * 1000

/** Ask the gateway control plane for a MicroVM endpoint + ingress token. */
async function microvmSession(authToken: string): Promise<{ endpoint: string; token: string }> {
  if (cachedSession && cachedSession.expiresAt - Date.now() > SESSION_REUSE_MARGIN_MS) {
    return { endpoint: cachedSession.endpoint, token: cachedSession.token }
  }
  const response = await fetch(`${API_BASE_URL}/v1/agent-run/session`, {
    method: 'POST',
    headers: { authorization: `Bearer ${authToken}`, 'content-type': 'application/json' },
    body: '{}',
  })
  if (!response.ok) throw new Error(`Agent session failed (${response.status})`)
  const data = (await response.json()) as MicrovmSessionResponse
  const expiresAt = Date.parse(data.expiresAt)
  cachedSession = {
    endpoint: data.endpoint,
    token: data.token,
    expiresAt: Number.isFinite(expiresAt) ? expiresAt : Date.now() + 20 * 60 * 1000,
  }
  return { endpoint: data.endpoint, token: data.token }
}

type RunParams = {
  token: string
  agentId: string
  input: string
  conversationId: string
  /** Per-run model override; falls back to the agent's saved model. */
  model?: string
  /**
   * Vault provider secret to run on. An empty string forces the platform
   * gateway (overriding a provider saved on the agent); `undefined` inherits it.
   */
  providerSecretId?: string
  /** Per-run answer depth override (summarize | normal | detailed). */
  answerMode?: string
  /** Per-run reasoning effort override (low | medium | high). */
  reasoning?: string
  /** Per-run overrides of attached KBs / skills / MCP servers / files. */
  overrides?: RunResourceOverrides
  /**
   * Chat-only human-in-the-loop. `true` lets the agent pause and ask the user
   * (auto-approve off); `false` makes it assume instead. Omitted everywhere else.
   */
  humanInLoop?: boolean
  /** Answers to a paused run's questions; resumes the same run. */
  interruptResponses?: { interruptId: string; response: string }[]
  /** The pending question, replayed into the resumed turn's transcript. */
  pendingQuestion?: PendingQuestion
  /** The paused turn's run id, so the resume replaces it instead of appending. */
  resumeRunId?: string
  onEvent: (event: AgentRunEvent) => void
  signal?: AbortSignal
}

/** A human-in-the-loop question, with the user's answer once provided. */
export type PendingQuestion = {
  questionId: string
  question: string
  options?: string[]
  allowCustom?: boolean
  answer?: string
}

/** Incremental SSE frame parser; invokes `onEvent` for each `data:` frame. */
export function makeFrameParser<T>(onEvent: (event: T) => void): (chunk: string) => void {
  let buffer = ''
  return (chunk) => {
    buffer += chunk
    const frames = buffer.split('\n\n')
    buffer = frames.pop() ?? ''
    for (const frame of frames) {
      const line = frame.split('\n').find((entry) => entry.startsWith('data:'))
      if (!line) continue
      try {
        onEvent(JSON.parse(line.slice(5).trim()) as T)
      } catch {
        // Ignore keep-alives / partial frames.
      }
    }
  }
}

/** A run request body the runtime understands (agent or workflow). */
export type RunPayload = Record<string, unknown>

/** Transport-agnostic stream request shared by agents and workflows. */
export type StreamRequest<T> = {
  token: string
  payload: RunPayload
  onEvent: (event: T) => void
  signal?: AbortSignal
}

export function agentRunPayload(params: RunParams): RunPayload {
  return {
    agentId: params.agentId,
    input: params.input,
    conversationId: params.conversationId,
    ...(params.model ? { model: params.model } : {}),
    ...(params.providerSecretId !== undefined
      ? { providerSecretId: params.providerSecretId }
      : {}),
    ...(params.answerMode ? { answerMode: params.answerMode } : {}),
    ...(params.reasoning ? { reasoning: params.reasoning } : {}),
    ...(params.humanInLoop !== undefined ? { humanInLoop: params.humanInLoop } : {}),
    ...(params.interruptResponses ? { interruptResponses: params.interruptResponses } : {}),
    ...(params.pendingQuestion ? { pendingQuestion: params.pendingQuestion } : {}),
    ...(params.resumeRunId ? { resumeRunId: params.resumeRunId } : {}),
    ...(params.overrides ?? {}),
  }
}

/**
 * Stream a run through the Lambda MicroVM over WebSocket.
 *
 * Browsers can't put the MicroVM ingress token in an HTTP header (the CORS
 * preflight strips custom headers and the ingress rejects it), so the token
 * travels in the `lambda-microvms.authentication.*` WebSocket subprotocol.
 * The Auth0 token is sent in the first message and forwarded to AgentCore.
 */
async function streamViaMicrovm<T>(request: StreamRequest<T>): Promise<void> {
  const session = await microvmSession(request.token)
  const parse = makeFrameParser(request.onEvent)

  await new Promise<void>((resolve, reject) => {
    const socket = new WebSocket(`wss://${session.endpoint}/invocations`, [
      'lambda-microvms',
      `lambda-microvms.authentication.${session.token}`,
      'lambda-microvms.port.8080',
    ])
    let settled = false
    const abort = () => socket.close()
    request.signal?.addEventListener('abort', abort)

    socket.onopen = () => {
      socket.send(JSON.stringify({ token: request.token, payload: request.payload }))
    }
    socket.onmessage = (event) => {
      if (typeof event.data === 'string') parse(event.data)
    }
    socket.onerror = () => {
      if (!settled) {
        settled = true
        reject(new Error('Agent stream failed'))
      }
    }
    socket.onclose = () => {
      request.signal?.removeEventListener('abort', abort)
      if (!settled) {
        settled = true
        resolve()
      }
    }
  })
}

/**
 * Stream one invocation to the runtime (agent or workflow). Shared by
 * `runAgentStream` and `runWorkflowStream` so the transport lives in one place.
 */
export async function streamInvocation<T>(request: StreamRequest<T>): Promise<void> {
  if (USE_MICROVM) {
    await streamViaMicrovm(request)
    return
  }
  if (!RUN_URL) throw new Error('Agent run URL is not configured')
  const conversationId = String(request.payload.conversationId ?? '')
  const sessionId =
    conversationId.length >= 33
      ? conversationId
      : `${conversationId}-${'0'.repeat(33)}`.slice(0, 64)

  const response = await fetch(`${RUN_URL}/invocations`, {
    method: 'POST',
    headers: {
      authorization: `Bearer ${request.token}`,
      'content-type': 'application/json',
      accept: 'text/event-stream',
      'x-agent-session': sessionId,
    },
    body: JSON.stringify(request.payload),
    signal: request.signal,
  })

  if (!response.ok || !response.body) {
    throw new Error(`Agent run failed (${response.status})`)
  }

  const parse = makeFrameParser(request.onEvent)
  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  for (;;) {
    const { value, done } = await reader.read()
    if (done) break
    parse(decoder.decode(value, { stream: true }))
  }
}

export async function runAgentStream(params: RunParams): Promise<void> {
  await streamInvocation<AgentRunEvent>({
    token: params.token,
    payload: agentRunPayload(params),
    onEvent: params.onEvent,
    signal: params.signal,
  })
}
