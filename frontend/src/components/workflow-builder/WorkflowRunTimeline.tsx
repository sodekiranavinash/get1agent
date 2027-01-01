import { useEffect, useMemo, useState, type ReactNode } from 'react'
import {
  ArrowRight,
  Check,
  ChevronRight,
  Circle,
  Crown,
  ListOrdered,
  Loader2,
  Minus,
  Wrench,
  XCircle,
} from 'lucide-react'
import { agentModelLabel } from '../../lib/agents'
import { formatDuration } from '../../lib/chat'
import { cn } from '../../lib/utils'
import {
  isHandoffTool,
  type WorkflowHandoff,
  type WorkflowNodeRun,
  type WorkflowPlanStep,
  type WorkflowRunFields,
  type WorkflowToolCall,
} from '../../lib/workflowRun'
import type { WorkflowMode } from '../../lib/workflows'

const NODE_STATUS: Record<
  WorkflowNodeRun['status'],
  { label: string; tone: string; icon: typeof Loader2; spin?: boolean }
> = {
  // "Waiting" — never "Queued": a node is waiting for the plan (swarm) or for
  // its edges (graph), and a teammate the plan skips becomes "Not needed".
  pending: { label: 'Waiting', tone: 'bg-raised text-subtle', icon: Circle },
  running: { label: 'Running', tone: 'bg-info-soft text-info', icon: Loader2, spin: true },
  done: { label: 'Done', tone: 'bg-success-soft text-success', icon: Check },
  error: { label: 'Failed', tone: 'bg-rose-soft text-rose', icon: XCircle },
  skipped: { label: 'Not needed', tone: 'bg-raised text-subtle', icon: Minus },
}

const STAGE_SUBTITLE: Record<NonNullable<WorkflowNodeRun['stage']>, string> = {
  dispatch: 'Plans and dispatches the work',
  host: 'Leads the team',
  synthesis: 'Combines the results',
}

/** A node's real tool steps — swarm handoffs are transitions, not tools. */
function nodeTools(node: WorkflowNodeRun): WorkflowToolCall[] {
  return node.tools.filter((tool) => !isHandoffTool(tool.name))
}

function StatusPill({ status }: { status: WorkflowNodeRun['status'] }) {
  const meta = NODE_STATUS[status]
  const Icon = meta.icon
  return (
    <span
      className={`inline-flex shrink-0 items-center gap-1 rounded-full px-1.5 py-0.5 text-[10px] font-semibold ${meta.tone}`}
    >
      <Icon className={`size-2.5 ${meta.spin ? 'animate-spin' : ''}`} />
      {meta.label}
    </span>
  )
}

function ToolRow({ tool }: { tool: WorkflowToolCall }) {
  // Open while the call runs, collapsed once it settles (a manual toggle wins).
  const [override, setOverride] = useState<boolean | null>(null)
  const open = override ?? tool.status !== 'success'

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
        {tool.status === 'running' ? (
          <Loader2 className="size-3 shrink-0 animate-spin text-info" />
        ) : tool.status === 'error' ? (
          <XCircle className="size-3 shrink-0 text-rose" />
        ) : (
          <Check className="size-3 shrink-0 text-success" />
        )}
        <ChevronRight
          className={`size-3.5 shrink-0 text-subtle transition-transform duration-200 ${
            open ? 'rotate-90' : ''
          }`}
        />
      </button>

      {open ? (
        <div className="space-y-2.5 border-t border-border/60 px-2.5 py-2.5">
          <div>
            <p className="mb-1 text-[10px] font-semibold tracking-[0.1em] text-subtle uppercase">
              Arguments
            </p>
            {tool.input ? (
              <pre className="scrollbar-thin max-h-56 overflow-auto rounded-md border border-border/60 bg-surface/70 p-2.5 font-mono text-[11px] leading-relaxed break-words whitespace-pre-wrap text-muted">
                {tool.input}
              </pre>
            ) : (
              <p className="text-[11px] text-subtle">
                {tool.status === 'running' ? 'Building arguments…' : 'No arguments'}
              </p>
            )}
          </div>
          <div>
            <p className="mb-1 text-[10px] font-semibold tracking-[0.1em] text-subtle uppercase">
              Response
            </p>
            {tool.output ? (
              <pre className="scrollbar-thin max-h-72 overflow-auto rounded-md border border-border/60 bg-surface/70 p-2.5 font-mono text-[11px] leading-relaxed break-words whitespace-pre-wrap text-muted">
                {tool.output}
              </pre>
            ) : (
              <p className="text-[11px] text-subtle">
                {tool.status === 'running' ? 'Waiting for output…' : 'No output'}
              </p>
            )}
          </div>
        </div>
      ) : null}
    </div>
  )
}

/** Names for the id-based frames, with duplicates disambiguated. */
function buildDisplayNames(nodes: WorkflowNodeRun[]): Map<string, string> {
  const counts = new Map<string, number>()
  for (const node of nodes) {
    counts.set(node.agentName, (counts.get(node.agentName) ?? 0) + 1)
  }
  const seen = new Map<string, number>()
  const names = new Map<string, string>()
  for (const node of nodes) {
    if ((counts.get(node.agentName) ?? 1) <= 1) {
      names.set(node.id, node.agentName)
      continue
    }
    const index = (seen.get(node.agentName) ?? 0) + 1
    seen.set(node.agentName, index)
    names.set(node.id, `${node.agentName} #${index}`)
  }
  return names
}

/** The dot that marks an entry on the run rail. */
function RailDot({ children }: { children: ReactNode }) {
  return (
    <span className="absolute top-2.5 left-0 flex size-4 items-center justify-center rounded-full bg-surface">
      {children}
    </span>
  )
}

/** One transition: who handed the work to whom, and what they were asked. */
function HandoffRow({
  handoff,
  mode,
  nameFor,
}: {
  handoff: WorkflowHandoff
  mode: WorkflowMode
  nameFor: (id: string) => string
}) {
  const from = handoff.from.map(nameFor).join(', ') || 'Host'
  const to = handoff.to.map(nameFor).join(', ')
  const message = (handoff.message || '').trim()
  // The message is the brief the next agent received — the reason for the
  // handoff. Show it, collapsed to two lines, and let it open in full.
  const [open, setOpen] = useState(false)
  return (
    <div className="relative pl-6">
      <RailDot>
        <ArrowRight className="size-2.5 text-subtle" />
      </RailDot>
      <div className="mb-2 min-w-0 rounded-md border border-border/60 bg-raised/40">
        <button
          type="button"
          onClick={() => message && setOpen((value) => !value)}
          disabled={!message}
          aria-expanded={message ? open : undefined}
          className={cn(
            'flex w-full min-w-0 items-center gap-1.5 rounded-md px-2 py-1 text-left',
            message && 'hover:bg-raised/70',
          )}
        >
          <span className="shrink-0 text-[10.5px] font-medium text-foreground">
            {mode === 'swarm' ? 'Step' : `From ${from}`}
          </span>
          {to ? (
            <>
              <ArrowRight className="size-2.5 shrink-0 text-subtle" />
              <span className="shrink-0 text-[10.5px] font-medium text-foreground">{to}</span>
            </>
          ) : null}
          {message ? (
            <ChevronRight
              className={cn(
                'ml-auto size-3 shrink-0 text-subtle transition-transform',
                open && 'rotate-90',
              )}
            />
          ) : null}
        </button>
        {message ? (
          <p
            className={cn(
              'px-2 pb-1.5 text-[10.5px] leading-relaxed whitespace-pre-wrap break-words text-subtle',
              !open && 'line-clamp-2',
            )}
          >
            {message}
          </p>
        ) : null}
      </div>
    </div>
  )
}

function NodeCard({ node, nameFor }: { node: WorkflowNodeRun; nameFor: (id: string) => string }) {
  const isHost = node.role === 'host'
  const tools = nodeTools(node)
  const [open, setOpen] = useState(false)
  const [touched, setTouched] = useState(false)

  useEffect(() => {
    if (node.status === 'error' && !touched) setOpen(true)
  }, [node.status, touched])

  const stageText = node.stage ? STAGE_SUBTITLE[node.stage] : null
  const meta = [
    stageText,
    node.model ? agentModelLabel(node.model) : null,
    tools.length > 0 ? `${tools.length} tool call${tools.length === 1 ? '' : 's'}` : null,
  ].filter(Boolean)

  return (
    <div className="relative pl-6">
      <RailDot>
        {node.status === 'running' ? (
          <Loader2 className="size-3 animate-spin text-info" />
        ) : node.status === 'error' ? (
          <XCircle className="size-3 text-rose" />
        ) : node.status === 'done' ? (
          <Check className="size-3 text-success" />
        ) : (
          <Circle className="size-3 text-subtle" />
        )}
      </RailDot>

      <div className="mb-2 overflow-hidden rounded-xl border border-border bg-surface/70">
        <button
          type="button"
          onClick={() => {
            setTouched(true)
            setOpen((value) => !value)
          }}
          className="flex w-full items-start gap-2 px-3 py-2 text-left transition-colors hover:bg-raised/40"
        >
          <span className="min-w-0 flex-1">
            <span className="flex items-center gap-1.5">
              <span className="truncate text-[12.5px] font-semibold text-foreground">
                {nameFor(node.id)}
              </span>
              {isHost ? (
                <span className="inline-flex shrink-0 items-center gap-1 rounded-full bg-accent-soft px-1.5 py-0.5 text-[10px] font-semibold text-accent">
                  <Crown className="size-2.5" /> Host
                </span>
              ) : null}
              <StatusPill status={node.status} />
            </span>
            {meta.length > 0 || (node.startedAt && node.endedAt) ? (
              <span className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[10.5px] text-subtle">
                {meta.map((entry) => (
                  <span key={entry}>{entry}</span>
                ))}
                {node.startedAt && node.endedAt ? (
                  <span className="tabular-nums">
                    {formatDuration(node.startedAt, node.endedAt)}
                  </span>
                ) : null}
              </span>
            ) : null}
          </span>
          {tools.length > 0 ? (
            <ChevronRight
              className={`mt-0.5 size-3.5 shrink-0 text-subtle transition-transform duration-200 ${
                open ? 'rotate-90' : ''
              }`}
            />
          ) : null}
        </button>

        {open && tools.length > 0 ? (
          <div className="space-y-1.5 border-t border-border/60 px-2.5 py-2.5">
            {tools.map((tool) => (
              <ToolRow key={tool.id} tool={tool} />
            ))}
          </div>
        ) : null}
      </div>
    </div>
  )
}

function PlanCard({
  plan,
  status,
  model,
}: {
  plan: WorkflowPlanStep[]
  status: WorkflowRunFields['status']
  model?: string
}) {
  return (
    <div className="rounded-md border border-border/60 bg-raised/30 px-2.5 py-2">
      <div className="flex items-center gap-1.5 text-[10.5px] text-subtle">
        <ListOrdered className="size-3 shrink-0" />
        <span className="font-medium text-foreground">Plan</span>
        <span>
          · {plan.length} step{plan.length === 1 ? '' : 's'}
          {status === 'streaming' ? ' · running in this order' : ' · ran in this order'}
        </span>
        {model ? <span className="ml-auto shrink-0">by {agentModelLabel(model)}</span> : null}
      </div>
      <ol className="mt-1.5 space-y-0.5">
        {plan.map((step, index) => (
          <li
            key={`${step.nodeId}-${index}`}
            className="flex min-w-0 items-baseline gap-1.5 text-[10.5px]"
          >
            <span className="shrink-0 tabular-nums text-subtle">{index + 1}</span>
            <span className="shrink-0 font-medium text-foreground">{step.agentName}</span>
            <span className="min-w-0 flex-1 truncate text-subtle" title={step.task}>
              {step.task}
            </span>
          </li>
        ))}
      </ol>
    </div>
  )
}

type RailItem =
  | { kind: 'node'; at: number; order: number; node: WorkflowNodeRun }
  | { kind: 'handoff'; at: number; order: number; handoff: WorkflowHandoff }

export function WorkflowRunTimeline({ run }: { run: WorkflowRunFields }) {
  const swarm = run.mode === 'swarm'

  // The synthesizer host only produces the final answer — never render it as a
  // step, or it reads as a second "Host". Detect it by stage (new frame) or by
  // its reserved id (older transcripts).
  const steps = useMemo(
    () => run.nodes.filter((node) => node.stage !== 'synthesis' && node.id !== 'host-synth'),
    [run.nodes],
  )
  const names = useMemo(() => buildDisplayNames(steps), [steps])
  const nameFor = (id: string) => names.get(id) ?? id

  // A teammate the plan did not need is reported as skipped, so the header
  // counts what actually ran, not the size of the team.
  const members = steps.filter((node) => node.role !== 'host')
  const ran = members.filter((node) => node.status !== 'skipped').length
  const swarmCount =
    members.length === 0
      ? 'no agents'
      : ran !== members.length
        ? `${ran} of ${members.length} agents`
        : `${members.length} agent${members.length === 1 ? '' : 's'}`

  // One chronological rail: a transition happened *when it happened*, not above
  // whichever card it targets — a hand back to the host belongs in the middle of
  // the run, not at the top.
  const items = useMemo(() => {
    const entries: RailItem[] = []
    steps.forEach((node, index) => {
      entries.push({
        kind: 'node',
        at: node.startedAt ?? Number.MAX_SAFE_INTEGER,
        order: index * 2,
        node,
      })
    })
    run.handoffs.forEach((handoff, index) => {
      entries.push({ kind: 'handoff', at: handoff.at, order: index * 2 + 1, handoff })
    })
    return entries.sort((a, b) => a.at - b.at || a.order - b.order)
  }, [steps, run.handoffs])

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] text-subtle">
        <span
          className={`inline-flex items-center rounded-full px-1.5 py-0.5 text-[10px] font-semibold ${
            swarm ? 'bg-accent-soft text-accent' : 'bg-info-soft text-info'
          }`}
        >
          {swarm ? 'Swarm' : 'Graph'}
        </span>
        <span>
          {swarm
            ? swarmCount
            : `${steps.length} step${steps.length === 1 ? '' : 's'}`}
        </span>
        {run.endedAt ? (
          <span className="tabular-nums">{formatDuration(run.startedAt, run.endedAt)}</span>
        ) : null}
        {run.usage?.totalTokens ? (
          <span className="tabular-nums">{run.usage.totalTokens.toLocaleString()} tokens</span>
        ) : null}
      </div>

      {run.tuningWarming ? (
        <p className="flex items-center gap-2 text-[12px] text-subtle">
          <Loader2 className="size-3.5 animate-spin" /> Warming{' '}
          {run.tuningWarming.name ?? run.tuningWarming.family}…
        </p>
      ) : null}

      {run.plan && run.plan.length > 0 ? (
        <PlanCard plan={run.plan} status={run.status} model={run.planModel} />
      ) : null}

      {items.length === 0 ? (
        <p className="flex items-center gap-2 text-[12px] text-subtle">
          <Loader2 className="size-3.5 animate-spin" /> Starting the workflow…
        </p>
      ) : (
        <div className="relative">
          <span className="absolute top-3 bottom-3 left-[7px] w-px bg-border" />
          {items.map((item) =>
            item.kind === 'handoff' ? (
              <HandoffRow
                key={`handoff-${item.handoff.id}`}
                handoff={item.handoff}
                mode={run.mode}
                nameFor={nameFor}
              />
            ) : (
              <NodeCard key={item.node.id} node={item.node} nameFor={nameFor} />
            ),
          )}
        </div>
      )}

      {run.status === 'error' && run.error ? (
        <p className="flex items-center gap-2 text-[12px] text-rose">
          <XCircle className="size-3.5 shrink-0" /> {run.error}
        </p>
      ) : null}
    </div>
  )
}
