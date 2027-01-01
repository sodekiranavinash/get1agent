import { useState, type ReactNode } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import {
  Brain,
  Braces,
  Check,
  ChevronRight,
  HelpCircle,
  Loader2,
  Network,
  Paperclip,
  Search,
  Sparkles,
  Square,
  Terminal,
  Wrench,
  XCircle,
  Zap,
} from 'lucide-react'
import type {
  AgentAttachmentRef,
  AgentMemoryRef,
  AgentSkillRef,
  AgentToolCache,
  AgentToolGraph,
  AgentUsage,
} from '../../lib/agentRun'
import {
  formatDuration,
  formatUsage,
  type ChatPlan,
  type ChatPlanTodo,
  type ChatSubQuery,
  type ChatToolCall,
  type ChatToolStatus,
  type ChatTurnStatus,
} from '../../lib/chat'
import { HumanPrompt } from './HumanPrompt'

/** Answer a paused human-in-the-loop question from its step in the timeline. */
type AnswerHandler = (questionId: string, answer: string) => void

const EASE = [0.22, 1, 0.36, 1] as const

type Tone = { text: string; soft: string }

const TONES: Record<'info' | 'success' | 'warning' | 'danger' | 'neutral', Tone> = {
  info: { text: 'text-info', soft: 'bg-info-soft' },
  success: { text: 'text-success', soft: 'bg-success-soft' },
  warning: { text: 'text-warning', soft: 'bg-warning-soft' },
  danger: { text: 'text-rose', soft: 'bg-rose-soft' },
  neutral: { text: 'text-muted', soft: 'bg-raised' },
}

const TURN_META: Record<
  ChatTurnStatus,
  { label: string; tone: Tone; spin?: boolean; icon: typeof Loader2 }
> = {
  streaming: { label: 'Working', tone: TONES.info, spin: true, icon: Loader2 },
  done: { label: 'Completed', tone: TONES.success, icon: Check },
  error: { label: 'Failed', tone: TONES.danger, icon: XCircle },
  stopped: { label: 'Stopped', tone: TONES.warning, icon: Square },
  awaiting_input: { label: 'Waiting for you', tone: TONES.warning, icon: HelpCircle },
}

const TOOL_META: Record<
  ChatToolStatus,
  { label: string; tone: Tone; spin?: boolean; icon: typeof Loader2 }
> = {
  running: { label: 'Running', tone: TONES.info, spin: true, icon: Loader2 },
  success: { label: 'Done', tone: TONES.success, icon: Check },
  error: { label: 'Failed', tone: TONES.danger, icon: XCircle },
}

/** Smooth height dropdown used for every collapsible level. */
function Collapse({ open, children }: { open: boolean; children: ReactNode }) {
  return (
    <AnimatePresence initial={false}>
      {open ? (
        <motion.div
          key="content"
          initial={{ height: 0, opacity: 0 }}
          animate={{ height: 'auto', opacity: 1 }}
          exit={{ height: 0, opacity: 0 }}
          transition={{ duration: 0.2, ease: EASE }}
          className="overflow-hidden"
        >
          {children}
        </motion.div>
      ) : null}
    </AnimatePresence>
  )
}

function Chevron({ open }: { open: boolean }) {
  return (
    <ChevronRight
      className={`size-3.5 shrink-0 text-subtle transition-transform duration-200 ${
        open ? 'rotate-90' : ''
      }`}
    />
  )
}

function StatusPill({
  tone,
  icon: Icon,
  label,
  spin,
}: {
  tone: Tone
  icon: typeof Loader2
  label: string
  spin?: boolean
}) {
  return (
    <span
      className={`inline-flex shrink-0 items-center gap-1 rounded-full px-1.5 py-0.5 text-[10px] font-semibold ${tone.soft} ${tone.text}`}
    >
      <Icon className={`size-2.5 ${spin ? 'animate-spin' : ''}`} />
      {label}
    </span>
  )
}

function CacheBadge({ cache }: { cache: AgentToolCache }) {
  const backend = cache.backend || 'cache'
  const kind = cache.kind === 'semantic' ? 'Semantic cache' : 'Exact cache'
  const match =
    typeof cache.similarity === 'number'
      ? ` · ${(cache.similarity * 100).toFixed(1)}% match`
      : ''
  return (
    <span
      title={`${kind} hit via ${backend}${match}`}
      className="inline-flex shrink-0 items-center gap-1 rounded-full bg-success-soft px-1.5 py-0.5 text-[10px] font-semibold text-success"
    >
      <Zap className="size-2.5" />
      {backend}
    </span>
  )
}

function TodoMarker({ todo, index }: { todo: ChatPlanTodo; index: number }) {
  if (todo.status === 'active') {
    return (
      <span className="relative flex size-5 items-center justify-center rounded-full bg-info text-white">
        <span className="absolute inset-0 animate-ping rounded-full bg-info/30" />
        <Loader2 className="relative size-3 animate-spin" />
      </span>
    )
  }
  if (todo.status === 'done') {
    return (
      <span className="flex size-5 items-center justify-center rounded-full bg-success-soft text-success ring-1 ring-inset ring-success/30">
        <Check className="size-3" strokeWidth={3} />
      </span>
    )
  }
  if (todo.status === 'error') {
    return (
      <span className="flex size-5 items-center justify-center rounded-full bg-rose-soft text-rose ring-1 ring-inset ring-rose/30">
        <XCircle className="size-3" />
      </span>
    )
  }
  return (
    <span className="flex size-5 items-center justify-center rounded-full border border-border bg-surface text-[10px] font-semibold text-subtle tabular-nums">
      {index + 1}
    </span>
  )
}

function ToolField({
  label,
  icon: Icon,
  children,
}: {
  label: string
  icon: typeof Terminal
  children: ReactNode
}) {
  return (
    <div>
      <div className="mb-1 flex items-center gap-1.5 text-[10px] font-semibold tracking-[0.1em] text-subtle uppercase">
        <Icon className="size-3" />
        {label}
      </div>
      {children}
    </div>
  )
}

function GraphBadge({ graph }: { graph: AgentToolGraph }) {
  const label = graph.fallback ? 'graph → hybrid' : 'graph'
  const detail = graph.fallback
    ? `The knowledge graph had no match${graph.reason ? ` (${graph.reason})` : ''}; hybrid search answered.`
    : 'Answered through the knowledge graph.'
  return (
    <span
      title={detail}
      className="inline-flex shrink-0 items-center gap-1 rounded-full bg-info-soft px-1.5 py-0.5 text-[10px] font-semibold text-info"
    >
      <Network className="size-2.5" />
      {label}
    </span>
  )
}

/**
 * How a graph knowledge base produced its passages: the strategy that answered
 * (the graph itself, or the hybrid legs as its fallback) and the relationships
 * the traversal walked, so a graph hit never looks like a plain hybrid hit.
 */
function GraphTrace({ graph }: { graph: AgentToolGraph }) {
  const relationships = graph.relationships ?? []
  const counts = [
    typeof graph.seeds === 'number' ? `${graph.seeds} seeds` : '',
    typeof graph.nodes === 'number' ? `${graph.nodes} nodes` : '',
    typeof graph.parents === 'number' ? `${graph.parents} passages` : '',
  ]
    .filter(Boolean)
    .join(' · ')
  const reason = graph.reason ? ` (${graph.reason})` : ''
  return (
    <ToolField
      label={graph.fallback ? 'Graph · hybrid fallback' : 'Knowledge graph'}
      icon={Network}
    >
      <div className="space-y-1.5 rounded-md border border-border/60 bg-surface/70 p-2.5">
        <p className="text-[11px] leading-relaxed text-subtle">
          {graph.fallback
            ? `The graph had nothing for this question${reason}, so hybrid search answered it.`
            : 'These passages were reached through the knowledge graph.'}
          {counts ? ` ${counts}.` : ''}
        </p>
        {relationships.length > 0 ? (
          <ul className="space-y-0.5">
            {relationships.map((relationship, index) => (
              <li
                key={`${relationship.subject}-${relationship.predicate}-${relationship.object}-${index}`}
                className="font-mono text-[11px] leading-relaxed break-words"
              >
                <span className="text-foreground">{relationship.subject}</span>
                <span className="text-subtle"> → </span>
                <span className="text-accent">{relationship.predicate.replace(/_/g, ' ')}</span>
                <span className="text-subtle"> → </span>
                <span className="text-foreground">{relationship.object}</span>
                {typeof relationship.hop === 'number' && relationship.hop > 0 ? (
                  <span className="text-subtle"> · hop {relationship.hop}</span>
                ) : null}
              </li>
            ))}
          </ul>
        ) : null}
      </div>
    </ToolField>
  )
}

function ToolCall({ tool, onAnswer }: { tool: ChatToolCall; onAnswer?: AnswerHandler }) {
  // Collapse automatically when the call finishes; a manual toggle wins.
  const [override, setOverride] = useState<boolean | null>(null)

  // The synthetic `ask_user` step is the human-in-the-loop question: rendered as
  // the question card (interactive while pending, settled once answered).
  if (tool.question) {
    const question = tool.question
    return (
      <HumanPrompt
        question={question}
        disabled={tool.status !== 'running'}
        onSubmit={(answer) => onAnswer?.(question.questionId, answer)}
      />
    )
  }

  const meta = TOOL_META[tool.status]
  const open = override ?? tool.status !== 'success'

  const hasInput = Boolean(tool.input)
  const hasOutput = Boolean(tool.output)

  return (
    <div className="overflow-hidden rounded-lg border border-border/70 bg-canvas/40 transition-colors hover:border-border-strong/60">
      <button
        type="button"
        onClick={() => setOverride(!open)}
        className="flex w-full items-center gap-2 px-2.5 py-2 text-left transition-colors hover:bg-raised/40"
      >
        <span className="flex size-5 shrink-0 items-center justify-center rounded-md bg-raised text-muted">
          <Wrench className="size-3" />
        </span>
        <span className="min-w-0 flex-1 truncate font-mono text-[11.5px] text-foreground">
          {tool.name}
        </span>
        {tool.graph ? <GraphBadge graph={tool.graph} /> : null}
        {tool.cache?.hit ? <CacheBadge cache={tool.cache} /> : null}
        <StatusPill tone={meta.tone} icon={meta.icon} label={meta.label} spin={meta.spin} />
        <Chevron open={open} />
      </button>

      <Collapse open={open}>
        <div className="space-y-2.5 border-t border-border/60 px-2.5 py-2.5">
          <ToolField label="Arguments" icon={Braces}>
            {hasInput ? (
              <pre className="scrollbar-thin max-h-80 overflow-auto rounded-md border border-border/60 bg-surface/70 p-2.5 font-mono text-[11px] leading-relaxed whitespace-pre-wrap break-words text-muted">
                {tool.input}
              </pre>
            ) : (
              <p className="text-[11px] text-subtle">
                {tool.status === 'running' ? 'Building arguments…' : 'No arguments'}
              </p>
            )}
          </ToolField>

          {tool.graph ? <GraphTrace graph={tool.graph} /> : null}

          <ToolField label="Response" icon={Terminal}>
            {hasOutput ? (
              <pre className="scrollbar-thin max-h-[420px] overflow-auto rounded-md border border-border/60 bg-surface/70 p-2.5 font-mono text-[11px] leading-relaxed whitespace-pre-wrap break-words text-muted">
                {tool.output}
              </pre>
            ) : (
              <p className="text-[11px] text-subtle">
                {tool.status === 'running' ? 'Waiting for output…' : 'No output'}
              </p>
            )}
          </ToolField>
        </div>
      </Collapse>
    </div>
  )
}

/** Only steps that actually invoked a tool are shown in the run timeline. */
function involvesToolCall(todo: ChatPlanTodo): boolean {
  return todo.tools.length > 0
}

function TodoRow({
  todo,
  index,
  last,
  onAnswer,
}: {
  todo: ChatPlanTodo
  index: number
  last: boolean
  onAnswer?: AnswerHandler
}) {
  return (
    <li className="relative flex gap-3">
      <div className="relative flex w-5 shrink-0 justify-center">
        {!last ? (
          <span className="absolute top-5 bottom-0 w-px bg-border" aria-hidden="true" />
        ) : null}
        <TodoMarker todo={todo} index={index} />
      </div>

      <div className={`min-w-0 flex-1 ${last ? '' : 'pb-3.5'}`}>
        <p
          className={`pt-0.5 text-[12px] leading-snug font-medium ${
            todo.status === 'pending' ? 'text-muted' : 'text-foreground'
          }`}
        >
          {todo.title}
        </p>

        {todo.tools.length > 0 ? (
          <div className="mt-2 space-y-1.5">
            {todo.tools.map((tool) => (
              <ToolCall key={tool.id} tool={tool} onAnswer={onAnswer} />
            ))}
          </div>
        ) : null}
      </div>
    </li>
  )
}

/**
 * A sub-query is a labelled group of tool steps. It is deliberately styled
 * differently from the numbered todo rows so the two levels never blur.
 */
function SubQueryGroup({
  subQuery,
  onAnswer,
}: {
  subQuery: ChatSubQuery
  onAnswer?: AnswerHandler
}) {
  const visible = subQuery.todos.filter(involvesToolCall)
  const done = visible.filter((todo) => todo.status === 'done').length
  // Only the group currently being worked on is expanded; the rest stay closed.
  const active = visible.some((todo) => todo.status === 'active')
  const [override, setOverride] = useState<boolean | null>(null)
  const open = override ?? active
  const last = visible.length - 1

  return (
    <section className="overflow-hidden rounded-lg border border-border/70 bg-surface/60">
      <button
        type="button"
        onClick={() => setOverride(!open)}
        className="flex w-full items-center gap-2.5 px-3 py-2 text-left transition-colors hover:bg-raised/50"
      >
        <span className="flex size-5 shrink-0 items-center justify-center rounded-md bg-info-soft text-info">
          <Search className="size-3" />
        </span>
        <span className="min-w-0 flex-1 truncate text-[12px] font-semibold text-foreground">
          {subQuery.query || 'Search'}
        </span>
        <span className="shrink-0 rounded-full bg-raised px-1.5 py-0.5 text-[10px] font-semibold text-muted tabular-nums">
          {done}/{visible.length}
        </span>
        <Chevron open={open} />
      </button>

      <Collapse open={open}>
        {visible.length > 0 ? (
          <ol className="border-t border-border/60 px-3 py-3">
            {visible.map((todo, index) => (
              <TodoRow
                key={todo.id}
                todo={todo}
                index={index}
                last={index === last}
                onAnswer={onAnswer}
              />
            ))}
          </ol>
        ) : null}
      </Collapse>
    </section>
  )
}

export function RunTimeline({
  plan,
  planning,
  tuningWarming,
  skills = [],
  memory = [],
  attachments = [],
  status,
  startedAt,
  endedAt,
  usage,
  answer = '',
  onAnswer,
}: {
  plan: ChatPlan | null
  planning: boolean
  /** Present while a tuned model's base family is being warmed for this run. */
  tuningWarming?: { family: string; name?: string; etaSeconds?: number }
  /** Skills folded into the system prompt for this run (not tools). */
  skills?: AgentSkillRef[]
  /** Long-term memory records injected into this run's model calls. */
  memory?: AgentMemoryRef[]
  /** Storage files attached to this run. */
  attachments?: AgentAttachmentRef[]
  status: ChatTurnStatus
  startedAt: number
  endedAt?: number
  usage?: AgentUsage
  answer?: string
  /** Answer a human-in-the-loop question shown in the timeline. */
  onAnswer?: AnswerHandler
}) {
  const meta = TURN_META[status]
  const duration = formatDuration(startedAt, endedAt)
  const tokens = formatUsage(usage)
  // Open while the run streams, and while a human-in-the-loop question is
  // pending (so the card is visible); collapse once the answer starts arriving
  // or the run settles. A manual toggle wins.
  const [override, setOverride] = useState<boolean | null>(null)
  const open =
    override ?? ((status === 'streaming' && !answer) || status === 'awaiting_input')

  if (
    !plan &&
    !planning &&
    !tuningWarming &&
    skills.length === 0 &&
    memory.length === 0 &&
    attachments.length === 0
  )
    return null

  const subQueries = (plan?.subQueries ?? [])
    .map((subQuery) => ({ ...subQuery, todos: subQuery.todos.filter(involvesToolCall) }))
    .filter((subQuery) => subQuery.todos.length > 0)
  const todos = subQueries.flatMap((subQuery) => subQuery.todos)
  const doneCount = todos.filter((todo) => todo.status === 'done').length
  const label = tuningWarming
    ? `Warming ${tuningWarming.name ?? tuningWarming.family}…`
    : planning && !plan
      ? 'Planning'
      : meta.label

  return (
    <div className="overflow-hidden rounded-xl border border-border bg-surface">
      <button
        type="button"
        onClick={() => setOverride(!open)}
        className="flex w-full items-center gap-2.5 px-3.5 py-2.5 text-left transition-colors hover:bg-raised/40"
      >
        <meta.icon
          className={`size-3.5 shrink-0 ${meta.tone.text} ${meta.spin ? 'animate-spin' : ''}`}
        />
        <span className="text-[12.5px] font-semibold text-foreground">{label}</span>
        {todos.length > 0 ? (
          <span className="rounded-full bg-raised px-1.5 py-0.5 text-[10px] font-semibold text-muted tabular-nums">
            {doneCount}/{todos.length}
          </span>
        ) : null}
        {skills.length > 0 ? (
          <span
            className="inline-flex items-center gap-1 rounded-full bg-violet-soft px-1.5 py-0.5 text-[10px] font-semibold text-violet"
            title={skills.map((skill) => skill.name).join(', ')}
          >
            <Sparkles className="size-2.5" />
            {skills.length} {skills.length === 1 ? 'skill' : 'skills'}
          </span>
        ) : null}
        {memory.length > 0 ? (
          <span
            className="inline-flex items-center gap-1 rounded-full bg-raised px-1.5 py-0.5 text-[10px] font-semibold text-muted"
            title="Long-term memory injected into this run's model calls"
          >
            <Brain className="size-2.5" />
            {memory.length} {memory.length === 1 ? 'memory' : 'memories'}
          </span>
        ) : null}
        <span className="ml-auto flex items-center gap-2 text-[10.5px] text-subtle">
          {duration ? <span className="tabular-nums">{duration}</span> : null}
          {tokens ? <span className="tabular-nums">{tokens}</span> : null}
        </span>
        <Chevron open={open} />
      </button>

      {subQueries.length > 0 ||
      skills.length > 0 ||
      memory.length > 0 ||
      attachments.length > 0 ? (
        <Collapse open={open}>
          <div className="space-y-2 border-t border-border/70 bg-canvas/30 p-2.5">
            {memory.length > 0 ? (
              <div className="flex flex-wrap items-center gap-1.5 rounded-lg border border-border/70 bg-surface/60 px-2.5 py-2">
                <span className="inline-flex items-center gap-1 text-[10px] font-semibold tracking-[0.1em] text-subtle uppercase">
                  <Brain className="size-3" />
                  Memory
                </span>
                {memory.map((entry, index) => (
                  <span
                    key={`${index}-${entry.text.slice(0, 24)}`}
                    title={
                      entry.score != null
                        ? `${Math.round(entry.score * 100)}% match · ${entry.text}`
                        : entry.text
                    }
                    className="max-w-[22rem] truncate rounded-full border border-border bg-raised px-2 py-0.5 text-[10.5px] text-muted"
                  >
                    {entry.text}
                  </span>
                ))}
              </div>
            ) : null}
            {skills.length > 0 ? (
              <div className="flex flex-wrap items-center gap-1.5 rounded-lg border border-border/70 bg-surface/60 px-2.5 py-2">
                <span className="inline-flex items-center gap-1 text-[10px] font-semibold tracking-[0.1em] text-subtle uppercase">
                  <Sparkles className="size-3" />
                  Skills
                </span>
                {skills.map((skill) => (
                  <span
                    key={skill.id ?? skill.name}
                    className="inline-flex items-center rounded-full border border-violet/25 bg-violet-soft px-2 py-0.5 text-[10.5px] font-medium text-violet"
                  >
                    {skill.name}
                  </span>
                ))}
              </div>
            ) : null}
            {attachments.length > 0 ? (
              <div className="flex flex-wrap items-center gap-1.5 rounded-lg border border-border/70 bg-surface/60 px-2.5 py-2">
                <span className="inline-flex items-center gap-1 text-[10px] font-semibold tracking-[0.1em] text-subtle uppercase">
                  <Paperclip className="size-3" />
                  Files
                </span>
                {attachments.map((file) => (
                  <span
                    key={file.id ?? file.fileName}
                    className="inline-flex items-center rounded-full border border-info/25 bg-info-soft px-2 py-0.5 text-[10.5px] font-medium text-info"
                  >
                    {file.fileName}
                  </span>
                ))}
              </div>
            ) : null}
            {subQueries.map((subQuery) => (
              <SubQueryGroup key={subQuery.id} subQuery={subQuery} onAnswer={onAnswer} />
            ))}
          </div>
        </Collapse>
      ) : null}
    </div>
  )
}
