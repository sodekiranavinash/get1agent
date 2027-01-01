/**
 * Shared reducer that turns the runtime's SSE events into UI run state.
 *
 * Both the chat screen and the agent builder consume the same stream, so the
 * plan → todo → tool → answer state machine lives here once and each surface
 * renders it with `RunTimeline`.
 */

import type {
  AgentAttachmentRef,
  AgentMemoryRef,
  AgentPlanTodo,
  AgentRunEvent,
  AgentSkillRef,
  AgentToolCache,
  AgentToolGraph,
  AgentUsage,
  RunContext,
} from './agentRun'
import {
  formatToolInput,
  stringifyToolData,
  type ChatPlan,
  type ChatPlanTodo,
  type ChatQuestion,
  type ChatSource,
  type ChatTodoStatus,
  type ChatToolCall,
  type ChatTurnStatus,
} from './chat'
import { claimResultRow, claimToolRow, newLocalToolId } from './toolCalls'

/** The run fields shared by a chat turn and a builder run. */
export type RunFields = {
  answer: string
  /** The runtime's run id (set from `run.started`); keys run feedback. */
  runId?: string
  plan: ChatPlan | null
  /** True while the planner is working, before the plan arrives. */
  planning: boolean
  /** Present while the run is paused for the user's answer. */
  humanQuestion?: ChatQuestion
  /** Present while a tuned model's base family is being warmed for this run. */
  tuningWarming?: { family: string; name?: string; etaSeconds?: number }
  /** Skills folded into the system prompt for this run (not tools). */
  skills: AgentSkillRef[]
  /** Long-term memory records injected into this run's model calls. */
  memory: AgentMemoryRef[]
  /** Storage files attached to this run (downloaded + extracted server-side). */
  attachments?: AgentAttachmentRef[]
  tools: ChatToolCall[]
  /** Citation sources collected across the run's tool calls. */
  sources: ChatSource[]
  status: ChatTurnStatus
  error?: string
  usage?: AgentUsage
  /** Context-window fill for the conversation (used/limit + full flag). */
  context?: RunContext
  /** AWS (CloudWatch) trace link for this run (signed + expiring when loaded from the API). */
  traceUrl?: string | null
  /** AWS trace id (for attaching run feedback). */
  traceId?: string | null
  startedAt: number
  endedAt?: number
}

export function createRunFields(startedAt = Date.now()): RunFields {
  return {
    answer: '',
    plan: null,
    planning: true,
    skills: [],
    memory: [],
    tools: [],
    sources: [],
    status: 'streaming',
    startedAt,
  }
}

function makeTodo(todo: AgentPlanTodo, fallbackId: string): ChatPlanTodo {
  return {
    id: todo.id || fallbackId,
    title: todo.title,
    tool: todo.tool,
    query: todo.query,
    status: 'pending',
    tools: [],
  }
}

function makePlan(event: {
  understanding?: string
  subQueries?: { id?: string; query?: string; todos?: AgentPlanTodo[] }[]
}): ChatPlan {
  return {
    understanding: event.understanding ?? '',
    subQueries: (event.subQueries ?? []).map((subQuery, index) => ({
      id: subQuery.id || `sq-${index + 1}`,
      query: subQuery.query ?? '',
      todos: (subQuery.todos ?? []).map((todo, todoIndex) =>
        makeTodo(todo, `${index + 1}.${todoIndex + 1}`),
      ),
    })),
  }
}

function fallbackPlan(): ChatPlan {
  return {
    understanding: '',
    subQueries: [
      {
        id: 'sq-1',
        query: '',
        todos: [
          {
            id: 'working',
            title: 'Working on your request',
            status: 'active',
            tools: [],
          },
        ],
      },
    ],
  }
}

/** Apply `fn` to every todo in the plan, returning a fresh plan. */
function mapTodos(plan: ChatPlan, fn: (todo: ChatPlanTodo) => ChatPlanTodo): ChatPlan {
  return {
    ...plan,
    subQueries: plan.subQueries.map((subQuery) => ({
      ...subQuery,
      todos: subQuery.todos.map(fn),
    })),
  }
}

function plannedTools(planned: string | undefined): string[] {
  return (planned ?? '')
    .split(',')
    .map((entry) => entry.trim())
    .filter(Boolean)
}

function toolMatchesOne(name: string, expected: string): boolean {
  const actual = name.toLowerCase()
  const target = expected.toLowerCase()
  if (actual.includes(target) || target.includes(actual)) return true
  const base = actual.split(/[/.]/).filter(Boolean).pop() ?? actual
  return base.includes(target) || target.includes(base)
}

function toolMatches(name: string, planned: string): boolean {
  return plannedTools(planned).some((expected) => toolMatchesOne(name, expected))
}

/**
 * Attach a tool invocation to the right plan step.
 *
 * The plan is ordered, so tool calls are consumed in order: a call stays on the
 * current step while that step still expects it, and the step advances as soon
 * as a call belongs to a later step. This keeps two consecutive steps that use
 * the same tool (e.g. two `web-search` calls) correctly separated.
 */
function attachTool(plan: ChatPlan, tool: ChatToolCall): ChatPlan {
  const subQueries = plan.subQueries.map((subQuery) => ({
    ...subQuery,
    todos: subQuery.todos.map((todo) => ({ ...todo, tools: [...todo.tools] })),
  }))
  const todos = subQueries.flatMap((subQuery) => subQuery.todos)

  const active = todos.find((todo) => todo.status === 'active')
  if (active) {
    const expects = plannedTools(active.tool)
    const used = active.tools.map((entry) => entry.name)
    const remaining = expects.filter(
      (expected) => !used.some((name) => toolMatchesOne(name, expected)),
    )
    const belongsHere =
      expects.length === 0
        ? !todos.some(
            (todo) => todo.status === 'pending' && todo.tool && toolMatches(tool.name, todo.tool),
          )
        : remaining.some((expected) => toolMatchesOne(tool.name, expected))
    if (belongsHere) {
      active.tools.push(tool)
      return { ...plan, subQueries }
    }
    active.status = 'done'
  }

  let target = todos.find(
    (todo) => todo.status === 'pending' && todo.tool && toolMatches(tool.name, todo.tool),
  )
  if (!target) target = todos.find((todo) => todo.status === 'pending')

  if (target) {
    target.status = 'active'
    target.tools.push(tool)
    return { ...plan, subQueries }
  }

  const adhoc: ChatPlanTodo = {
    id: crypto.randomUUID(),
    title: tool.name,
    status: 'active',
    tools: [tool],
  }
  if (subQueries.length > 0) {
    subQueries[subQueries.length - 1].todos.push(adhoc)
  } else {
    subQueries.push({ id: crypto.randomUUID(), query: '', todos: [adhoc] })
  }
  return { ...plan, subQueries }
}

function updateTool(
  plan: ChatPlan | null,
  toolId: string | undefined,
  updater: (tool: ChatToolCall) => ChatToolCall,
): ChatPlan | null {
  if (!plan || !toolId) return plan
  let found = false
  const next = mapTodos(plan, (todo) => {
    if (!todo.tools.some((tool) => tool.id === toolId)) return todo
    found = true
    return {
      ...todo,
      tools: todo.tools.map((tool) => (tool.id === toolId ? updater(tool) : tool)),
    }
  })
  return found ? next : plan
}

function finishTool(
  plan: ChatPlan | null,
  toolId: string | undefined,
  status: ChatToolCall['status'],
  data: string | undefined,
  input?: string,
  sources?: ChatSource[],
  cache?: AgentToolCache,
  graph?: AgentToolGraph,
): ChatPlan | null {
  if (!plan || !toolId) return plan
  let found = false
  const next = mapTodos(plan, (todo) => {
    if (!todo.tools.some((tool) => tool.id === toolId)) return todo
    found = true
    const tools = todo.tools.map((tool) =>
      tool.id === toolId
        ? {
            ...tool,
            status,
            output: data || tool.output,
            input: input || tool.input,
            sources,
            cache: cache ?? tool.cache,
            graph: graph ?? tool.graph,
          }
        : tool,
    )
    // Keep the step active so further tool calls group under it; it is marked
    // done when the model advances to another step or the run completes.
    const todoStatus: ChatTodoStatus = status === 'error' ? 'error' : 'active'
    return { ...todo, tools, status: todoStatus }
  })
  return found ? next : plan
}

function completePlan(plan: ChatPlan | null): ChatPlan | null {
  if (!plan) return plan
  return mapTodos(plan, (todo) =>
    todo.status === 'error' ? todo : { ...todo, status: 'done' as const },
  )
}

function failActive(plan: ChatPlan | null): ChatPlan | null {
  if (!plan) return plan
  return mapTodos(plan, (todo) =>
    todo.status === 'active' ? { ...todo, status: 'error' as const } : todo,
  )
}

function sourceKey(source: ChatSource): string {
  return source.url || `${source.kind}:${source.title}:${source.subtitle ?? ''}`
}

/** Re-key a plan's tool rows when a call's placeholder id is replaced by the real one. */
function renameTool(plan: ChatPlan | null, fromId: string, toId: string): ChatPlan | null {
  if (!plan) return plan
  return mapTodos(plan, (todo) =>
    todo.tools.some((tool) => tool.id === fromId)
      ? { ...todo, tools: todo.tools.map((tool) => (tool.id === fromId ? { ...tool, id: toId } : tool)) }
      : todo,
  )
}

function mergeSources(current: ChatSource[], incoming: ChatSource[]): ChatSource[] {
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

function applyToolStart<T extends RunFields>(
  state: T,
  event: Extract<AgentRunEvent, { type: 'tool.start' }>,
): T {
  const formatted = formatToolInput(event.input)
  const existing = claimToolRow(state.tools, event.name, event.toolUseId)
  if (existing) {
    // The real id replaces the placeholder the id-less frame created — one row,
    // never a second "running" copy of the same call.
    const id = event.toolUseId || existing.id
    const plan = existing.id === id ? state.plan : renameTool(state.plan, existing.id, id)
    return {
      ...state,
      planning: false,
      tools: state.tools.map((tool) =>
        tool.id === existing.id ? { ...tool, id, input: formatted || tool.input } : tool,
      ),
      plan: updateTool(plan, id, (tool) => ({
        ...tool,
        input: formatted || tool.input,
      })),
    }
  }

  const tool: ChatToolCall = {
    id: event.toolUseId || newLocalToolId(),
    name: event.name,
    status: 'running',
    input: formatted,
  }
  return {
    ...state,
    // Text streamed before a tool call is preamble/narration, never the answer.
    answer: '',
    planning: false,
    tools: [...state.tools, tool],
    plan: attachTool(state.plan ?? fallbackPlan(), tool),
  }
}

function applyToolInput<T extends RunFields>(
  state: T,
  event: Extract<AgentRunEvent, { type: 'tool.input' }>,
): T {
  if (!event.toolUseId) return state
  const text = formatToolInput(event.input)
  if (!text) return state
  return {
    ...state,
    tools: state.tools.map((tool) =>
      tool.id === event.toolUseId ? { ...tool, input: text } : tool,
    ),
    plan: updateTool(state.plan, event.toolUseId, (tool) => ({ ...tool, input: text })),
  }
}

function applyToolStream<T extends RunFields>(
  state: T,
  event: Extract<AgentRunEvent, { type: 'tool.stream' }>,
): T {
  if (!event.toolUseId) return state
  const chunk = stringifyToolData(event.data)
  if (!chunk) return state
  const append = (tool: ChatToolCall): ChatToolCall => ({
    ...tool,
    output: (tool.output ?? '') + chunk,
  })
  return {
    ...state,
    tools: state.tools.map((tool) =>
      tool.id === event.toolUseId ? append(tool) : tool,
    ),
    plan: updateTool(state.plan, event.toolUseId, append),
  }
}

function applyToolResult<T extends RunFields>(
  state: T,
  event: Extract<AgentRunEvent, { type: 'tool.result' }>,
): T {
  const status: ChatToolCall['status'] = event.status === 'error' ? 'error' : 'success'
  const formattedInput = event.input ? formatToolInput(event.input) : undefined
  const target = claimResultRow(state.tools, event.toolUseId)
  if (!target) return state
  // A result that names the call resolves (and re-keys) the placeholder row.
  const targetId = event.toolUseId || target.id
  const plan =
    target.id === targetId ? state.plan : renameTool(state.plan, target.id, targetId)

  const incoming: ChatSource[] = (event.sources ?? []).map((source, index) => ({
    ...source,
    id: `${targetId}-${index}`,
  }))
  return {
    ...state,
    tools: state.tools.map((tool) =>
      tool.id === target.id
        ? {
            ...tool,
            id: targetId,
            status,
            output: event.data || tool.output,
            input: formattedInput || tool.input,
            sources: incoming.length > 0 ? incoming : tool.sources,
            cache: event.cache ?? tool.cache,
            graph: event.graph ?? tool.graph,
          }
        : tool,
    ),
    sources: mergeSources(state.sources, incoming),
    plan: finishTool(
      plan,
      targetId,
      status,
      event.data,
      formattedInput,
      incoming,
      event.cache,
      event.graph,
    ),
  }
}

/** Fold one runtime event into the run state. */
export function reduceRunEvent<T extends RunFields>(state: T, event: AgentRunEvent): T {
  switch (event.type) {
    case 'run.started':
      return { ...state, runId: event.runId }
    case 'skills':
      return { ...state, skills: event.skills ?? [] }
    case 'memory':
      return { ...state, memory: event.entries ?? [] }
    case 'attachments':
      return { ...state, attachments: event.files ?? [] }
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
    case 'plan.started':
      return { ...state, planning: true }
    case 'plan':
      return { ...state, planning: false, plan: makePlan(event) }
    case 'text': {
      // Guard the field: a frame without a string `data` would otherwise be
      // concatenated as the literal "undefined" into the answer.
      const text = typeof event.data === 'string' ? event.data : ''
      if (!text) return state
      return { ...state, answer: state.answer + text, planning: false }
    }
    case 'tool.start':
      return applyToolStart(state, event)
    case 'tool.input':
      return applyToolInput(state, event)
    case 'tool.stream':
      return applyToolStream(state, event)
    case 'tool.result':
      return applyToolResult(state, event)
    case 'question': {
      const question: ChatQuestion = {
        questionId: event.questionId,
        question: event.question,
        options: event.options ?? [],
        allowCustom: event.allowCustom ?? true,
        ...(event.answer ? { answer: event.answer } : {}),
      }
      // Represent the question as a synthetic step in the run's tool history, so
      // it sits in chronological order instead of floating in the message.
      const entry: ChatToolCall = {
        id: question.questionId || crypto.randomUUID(),
        // Friendly label if the step is rendered on its own.
        name: 'Question',
        status: question.answer ? 'success' : 'running',
        question,
      }
      const exists = state.tools.some((tool) => tool.id === entry.id)
      const tools = exists
        ? state.tools.map((tool) => (tool.id === entry.id ? { ...tool, ...entry } : tool))
        : [...state.tools, entry]
      const plan = exists
        ? updateTool(state.plan, entry.id, (tool) => ({ ...tool, ...entry }))
        : attachTool(state.plan ?? fallbackPlan(), entry)
      return {
        ...state,
        // Any text streamed before the question is preamble, not the answer.
        answer: '',
        status: 'awaiting_input',
        planning: false,
        humanQuestion: question,
        tools,
        plan,
      }
    }
    case 'run.completed':
      return {
        ...state,
        status: 'done',
        usage: event.usage,
        endedAt: Date.now(),
        planning: false,
        plan: completePlan(state.plan),
      }
    case 'trace':
      return {
        ...state,
        traceUrl: event.traceUrl ?? state.traceUrl,
        traceId: event.traceId ?? state.traceId,
      }
    case 'context':
      return {
        ...state,
        context: {
          usedTokens: event.usedTokens,
          limitTokens: event.limitTokens,
          ratio: event.ratio,
          full: event.full,
          breakdown: event.breakdown,
        },
      }
    case 'run.error':
      return {
        ...state,
        status: 'error',
        error: event.message,
        endedAt: Date.now(),
        planning: false,
        plan: failActive(state.plan),
      }
    default:
      return state
  }
}

/** Mark a run stopped by the user (client-side abort). */
export function markRunStopped<T extends RunFields>(state: T): T {
  return { ...state, status: 'stopped', endedAt: Date.now() }
}

/** Mark a run failed outside the event stream (transport error). */
export function markRunError<T extends RunFields>(state: T, message: string): T {
  return {
    ...state,
    status: 'error',
    error: message,
    endedAt: Date.now(),
    planning: false,
    plan: failActive(state.plan),
  }
}

/** Resume a paused run after the user answered its question. */
export function beginResume<T extends RunFields>(state: T, answer: string): T {
  const humanQuestion = state.humanQuestion
    ? { ...state.humanQuestion, answer }
    : state.humanQuestion
  // Settle the synthetic `ask_user` step in the tool history.
  const answerTool = (tool: ChatToolCall): ChatToolCall =>
    tool.question
      ? { ...tool, status: 'success', question: { ...tool.question, answer } }
      : tool
  return {
    ...state,
    status: 'streaming',
    error: undefined,
    endedAt: undefined,
    humanQuestion,
    tools: state.tools.map(answerTool),
    plan: state.plan
      ? mapTodos(state.plan, (todo) => ({ ...todo, tools: todo.tools.map(answerTool) }))
      : state.plan,
  }
}
