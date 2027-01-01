/**
 * Reducer that turns the workflow runtime's SSE frames into renderable state.
 *
 * Each agent node keeps its own little run (streamed text, tool calls, sources)
 * and the run keeps a global handoff list. Shared by the workflow builder and the
 * chat screen so both render identical structure.
 */

import { formatToolInput, stringifyToolData } from './chat'
import type { AgentRunEvent } from './agentRun'
import { claimResultRow, claimToolRow, newLocalToolId } from './toolCalls'
import type {
  WorkflowNodeRun,
  WorkflowRunEvent,
  WorkflowRunFields,
  WorkflowRunNodeMeta,
  WorkflowSource,
  WorkflowToolCall,
} from './workflowRun'
import type { WorkflowMode } from './workflows'

export function createWorkflowRunFields(
  mode: WorkflowMode,
  startedAt = Date.now(),
): WorkflowRunFields {
  return {
    mode,
    status: 'streaming',
    nodes: [],
    handoffs: [],
    answer: '',
    sources: [],
    startedAt,
  }
}

function makeNode(meta: {
  id: string
  name?: string
  agentName?: string
  model?: string
  role?: 'host' | 'agent'
  stage?: 'host' | 'dispatch' | 'synthesis'
}): WorkflowNodeRun {
  return {
    id: meta.id,
    name: meta.name || meta.agentName || meta.id,
    agentName: meta.agentName || meta.name || meta.id,
    model: meta.model,
    role: meta.role,
    stage: meta.stage,
    status: 'pending',
    output: '',
    tools: [],
    sources: [],
  }
}

function sourceKey(source: WorkflowSource): string {
  return source.url || `${source.kind}:${source.title}:${source.subtitle ?? ''}`
}

/** Identity of one transition, so a repeated frame cannot double-count it. */
function handoffKey(from: string[], to: string[], message?: string): string {
  return `${[...from].sort().join(',')}>${[...to].sort().join(',')}:${message ?? ''}`
}

/**
 * A monotonic timestamp for a frame that carries none (older transcripts).
 *
 * The timeline is ordered by time, so replaying a transcript without `at`
 * (every frame stamped "now") would render in the wrong order. Advancing one
 * tick past everything seen so far keeps the recorded order intact.
 */
function nextAt(state: WorkflowRunFields): number {
  let latest = state.startedAt
  for (const node of state.nodes) {
    latest = Math.max(latest, node.startedAt ?? 0, node.endedAt ?? 0)
  }
  for (const handoff of state.handoffs) {
    latest = Math.max(latest, handoff.at)
  }
  return latest + 1
}

function mergeSources(current: WorkflowSource[], incoming: WorkflowSource[]): WorkflowSource[] {
  const seen = new Set(current.map(sourceKey))
  const next = [...current]
  for (const source of incoming) {
    const key = sourceKey(source)
    if (!key || seen.has(key)) continue
    seen.add(key)
    next.push(source)
  }
  return next
}

function updateNode(
  state: WorkflowRunFields,
  nodeId: string,
  fn: (node: WorkflowNodeRun) => WorkflowNodeRun,
): WorkflowRunFields {
  let found = false
  const nodes = state.nodes.map((node) => {
    if (node.id !== nodeId) return node
    found = true
    return fn(node)
  })
  if (!found) {
    nodes.push(fn(makeNode({ id: nodeId })))
  }
  return { ...state, nodes }
}

/**
 * The node whose text becomes the final answer: the graph synthesizer or the
 * swarm host. Older transcripts carry no `stage`, so fall back to the reserved
 * node id for the recorded mode.
 */
function isAnswerNode(state: WorkflowRunFields, nodeId: string): boolean {
  const node = state.nodes.find((entry) => entry.id === nodeId)
  if (node?.stage === 'synthesis' || node?.stage === 'host') return true
  if (node?.stage === 'dispatch') return false
  return state.mode === 'swarm' ? nodeId === 'host' : nodeId === 'host-synth'
}

function applyToolStart(
  node: WorkflowNodeRun,
  event: Extract<AgentRunEvent, { type: 'tool.start' }>,
): WorkflowNodeRun {
  const formatted = formatToolInput(event.input)
  const existing = claimToolRow(node.tools, event.name, event.toolUseId)
  if (existing) {
    // The real id re-keys the placeholder row — one row per call, never two.
    const id = event.toolUseId || existing.id
    return {
      ...node,
      tools: node.tools.map((tool) =>
        tool.id === existing.id ? { ...tool, id, input: formatted || tool.input } : tool,
      ),
    }
  }
  const tool: WorkflowToolCall = {
    id: event.toolUseId || newLocalToolId(),
    name: event.name,
    status: 'running',
    input: formatted,
  }
  return { ...node, tools: [...node.tools, tool] }
}

function applyInnerEvent(node: WorkflowNodeRun, event: AgentRunEvent): WorkflowNodeRun {
  switch (event.type) {
    case 'text':
      return { ...node, status: 'running', output: node.output + event.data }
    case 'tool.start':
      return { ...applyToolStart(node, event), status: 'running' }
    case 'tool.input': {
      if (!event.toolUseId) return node
      const text = formatToolInput(event.input)
      if (!text) return node
      return {
        ...node,
        tools: node.tools.map((tool) =>
          tool.id === event.toolUseId ? { ...tool, input: text } : tool,
        ),
      }
    }
    case 'tool.stream': {
      if (!event.toolUseId) return node
      const chunk = stringifyToolData(event.data)
      if (!chunk) return node
      return {
        ...node,
        tools: node.tools.map((tool) =>
          tool.id === event.toolUseId ? { ...tool, output: (tool.output ?? '') + chunk } : tool,
        ),
      }
    }
    case 'tool.result': {
      const target = claimResultRow(node.tools, event.toolUseId)
      if (!target) return node
      // A result that names the call resolves (and re-keys) the placeholder row.
      const targetId = event.toolUseId || target.id
      const status: WorkflowToolCall['status'] = event.status === 'error' ? 'error' : 'success'
      const incoming: WorkflowSource[] = (event.sources ?? []).map((source, index) => ({
        ...source,
        id: `${targetId}-${index}`,
      }))
      return {
        ...node,
        tools: node.tools.map((tool) =>
          tool.id === target.id
            ? {
                ...tool,
                id: targetId,
                status,
                output: event.data || tool.output,
                input: event.input ? formatToolInput(event.input) : tool.input,
                sources: incoming.length > 0 ? incoming : tool.sources,
              }
            : tool,
        ),
        sources: mergeSources(node.sources, incoming),
      }
    }
    case 'run.error':
      return { ...node, status: 'error' }
    default:
      return node
  }
}

/** Fold one workflow runtime event into the run state. */
export function reduceWorkflowEvent(
  state: WorkflowRunFields,
  event: WorkflowRunEvent,
): WorkflowRunFields {
  switch (event.type) {
    case 'run.started':
      return {
        ...state,
        runId: event.runId,
        mode: event.mode,
        ...(event.model ? { model: event.model } : {}),
        ...(event.auto ? { auto: true } : {}),
      }

    case 'workflow':
      return {
        ...state,
        mode: event.mode,
        nodes: event.nodes.map((node) => {
          // Older transcripts sent `nodeId`; the current wire shape uses `id`.
          const meta = node as WorkflowRunNodeMeta & { nodeId?: string }
          const id = meta.id ?? meta.nodeId ?? ''
          const normalized: WorkflowRunNodeMeta = { ...meta, id }
          const existing = state.nodes.find((entry) => entry.id === id)
          return existing ? { ...existing, ...makeNode(normalized) } : makeNode(normalized)
        }),
      }

    case 'tuning.warming':
      return {
        ...state,
        tuningWarming: {
          family: event.family,
          ...(event.name ? { name: event.name } : {}),
          ...(event.etaSeconds ? { etaSeconds: event.etaSeconds } : {}),
        },
      }

    case 'tuning.warm':
      return { ...state, tuningWarming: undefined }

    case 'plan':
      // The swarm's order, decided before execution — also the order it ran in.
      return { ...state, plan: event.steps, planModel: event.model ?? undefined }

    case 'node.skipped':
      // A teammate the plan did not need: finished, never left "queued".
      return updateNode(state, event.nodeId, (node) => ({
        ...node,
        status: 'skipped',
        endedAt: event.at ?? Date.now(),
      }))

    case 'node.started':
      return updateNode(state, event.nodeId, (node) => ({
        ...node,
        name: event.nodeName || node.name,
        agentName: event.agentName || node.agentName,
        status: 'running',
        startedAt: node.startedAt ?? event.at ?? nextAt(state),
      }))

    case 'node.handoff': {
      // A re-emitted frame can repeat the transition that just arrived. Compare
      // with the previous one only: a genuine second handoff of the same work is
      // real run history and must stay visible.
      const key = handoffKey(event.from, event.to, event.message)
      const last = state.handoffs[state.handoffs.length - 1]
      if (last && handoffKey(last.from, last.to, last.message) === key) {
        return state
      }
      return {
        ...state,
        // The hander-off's text ("handing off to…") is narration, not the
        // answer. A host that gets the work back starts writing clean.
        answer: event.from.some((id) => isAnswerNode(state, id)) ? '' : state.answer,
        handoffs: [
          ...state.handoffs,
          {
            id: crypto.randomUUID(),
            from: event.from,
            to: event.to,
            message: event.message,
            at: event.at ?? nextAt(state),
          },
        ],
      }
    }

    case 'node.completed':
      return updateNode(state, event.nodeId, (node) => ({
        ...node,
        status: event.status === 'failed' ? 'error' : 'done',
        endedAt: event.at ?? Date.now(),
        usage: event.usage ?? node.usage,
      }))

    case 'node.stream': {
      const next = updateNode(state, event.nodeId, (node) =>
        applyInnerEvent(node, event.event),
      )
      // Stream the final-answer host's text into the answer as it arrives, so
      // the chat types it out. Intermediate agents never stream text.
      if (event.event.type !== 'text' || !isAnswerNode(next, event.nodeId)) {
        return next
      }
      return { ...next, answer: next.answer + event.event.data }
    }

    case 'question':
      return {
        ...state,
        // Any text streamed before the question is preamble, not the answer.
        answer: '',
        status: 'awaiting_input',
        humanQuestion: {
          questionId: event.questionId,
          question: event.question,
          options: event.options ?? [],
          allowCustom: event.allowCustom ?? true,
          ...(event.answer ? { answer: event.answer } : {}),
        },
      }

    case 'trace':
      return {
        ...state,
        traceUrl: event.traceUrl ?? state.traceUrl,
        traceId: event.traceId ?? state.traceId,
      }

    case 'run.completed':
      return {
        ...state,
        status: 'done',
        answer: event.answer ?? state.answer,
        usage: event.usage ?? state.usage,
        endedAt: Date.now(),
        nodes: state.nodes.map((node) =>
          node.status === 'running' ? { ...node, status: 'done', endedAt: Date.now() } : node,
        ),
      }

    case 'run.error':
      return {
        ...state,
        status: 'error',
        error: event.message,
        endedAt: Date.now(),
        nodes: state.nodes.map((node) =>
          node.status === 'running' ? { ...node, status: 'error', endedAt: Date.now() } : node,
        ),
      }

    default:
      return state
  }
}

/** Aggregate every node's sources, numbered globally, for the source list. */
export function runSources(state: WorkflowRunFields): WorkflowSource[] {
  const seen = new Set<string>()
  const sources: WorkflowSource[] = []
  for (const node of state.nodes) {
    for (const source of node.sources) {
      const key = sourceKey(source)
      if (!key || seen.has(key)) continue
      seen.add(key)
      sources.push(source)
    }
  }
  return sources
}

export function markWorkflowStopped(state: WorkflowRunFields): WorkflowRunFields {
  return {
    ...state,
    status: 'stopped',
    endedAt: Date.now(),
    nodes: state.nodes.map((node) =>
      node.status === 'running' ? { ...node, status: 'done', endedAt: Date.now() } : node,
    ),
  }
}

export function markWorkflowError(state: WorkflowRunFields, message: string): WorkflowRunFields {
  return { ...state, status: 'error', error: message, endedAt: Date.now() }
}

/** Resume a paused workflow after the user answered its host's question. */
export function beginWorkflowResume(
  state: WorkflowRunFields,
  answer: string,
): WorkflowRunFields {
  return {
    ...state,
    status: 'streaming',
    error: undefined,
    endedAt: undefined,
    humanQuestion: state.humanQuestion
      ? { ...state.humanQuestion, answer }
      : state.humanQuestion,
  }
}
