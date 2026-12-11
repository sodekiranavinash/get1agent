import { useEffect, useState } from 'react'
import { FlaskConical, Play, RefreshCw, Trash2 } from 'lucide-react'
import { toast } from 'sonner'

import { Badge } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { Spinner } from '../../components/ui/Spinner'
import { usePageQuery } from '../../hooks/usePageQuery'
import { useApiClient } from '../../lib/api'
import { formatPercent, metricLabel, orderedMetrics } from '../../lib/evals'
import {
  deleteAviEval,
  fetchAviEvalArtifact,
  fetchAviEvalDetail,
  fetchAviEvalRuns,
  startAviEval,
  type AviEvalArtifact,
  type AviEvalCase,
  type AviEvalRun,
} from '../lib/adminAiAssistant'

const RUN_VARIANT: Record<string, 'success' | 'warning' | 'info' | 'default'> = {
  completed: 'success',
  failed: 'warning',
  running: 'info',
  queued: 'default',
}

/**
 * Admin → AI Assistant → Evaluations.
 *
 * The assistant's eval set is committed with the service and the scoring runs
 * in the evaluation worker (RAGAS), so this card is only a trigger and a report:
 * start a run, watch it batch through the set, and read the per-case answers,
 * passages and deterministic checks. Runs are platform-scoped, so every admin
 * sees the same history.
 */
export function AviEvaluationsCard() {
  const api = useApiClient()
  const runs = usePageQuery('admin-ai-assistant-evals', () => fetchAviEvalRuns(api))
  const [starting, setStarting] = useState(false)
  const [openRunId, setOpenRunId] = useState<string | null>(null)
  const [openCaseId, setOpenCaseId] = useState<string | null>(null)

  const active = (runs.data?.items ?? []).some(
    (run) => run.status === 'queued' || run.status === 'running',
  )

  useEffect(() => {
    if (!active) return
    const timer = window.setInterval(() => runs.refetch(), 4000)
    return () => window.clearInterval(timer)
    // `refetch` is stable per query key; the runs object is not.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active, runs.refetch])

  const detail = usePageQuery(
    `admin-ai-assistant-eval:${openRunId ?? 'none'}`,
    () => fetchAviEvalDetail(api, openRunId ?? ''),
    { enabled: openRunId !== null },
  )
  const running = detail.data?.run.status === 'queued' || detail.data?.run.status === 'running'
  useEffect(() => {
    if (!running) return
    const timer = window.setInterval(() => detail.refetch(), 4000)
    return () => window.clearInterval(timer)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [running, detail.refetch])

  const artifact = usePageQuery(
    `admin-ai-assistant-eval-case:${openRunId ?? 'none'}:${openCaseId ?? 'none'}`,
    () => fetchAviEvalArtifact(api, openRunId ?? '', openCaseId ?? ''),
    { enabled: openRunId !== null && openCaseId !== null },
  )

  const start = async () => {
    setStarting(true)
    try {
      const { run } = await startAviEval(api)
      toast.success('AI Assistant evaluation started — it batches through the set')
      setOpenRunId(run.runId)
      setOpenCaseId(null)
      void runs.refetch()
    } catch (error) {
      toast.error(error instanceof Error ? error.message : 'Could not start the evaluation')
    } finally {
      setStarting(false)
    }
  }

  const remove = async (run: AviEvalRun) => {
    if (!window.confirm('Delete this evaluation run and its case results?')) return
    try {
      await deleteAviEval(api, run.runId)
      if (openRunId === run.runId) {
        setOpenRunId(null)
        setOpenCaseId(null)
      }
      void runs.refetch()
    } catch (error) {
      toast.error(error instanceof Error ? error.message : 'Could not delete the run')
    }
  }

  const items = runs.data?.items ?? []
  const cases = detail.data?.cases ?? []

  return (
    <section className="rounded-xl border border-border bg-canvas p-4 lg:col-span-2">
      <header className="mb-3 flex items-start gap-2">
        <span className="mt-0.5 grid size-7 shrink-0 place-items-center rounded-md bg-raised text-accent">
          <FlaskConical className="size-3.5" />
        </span>
        <div className="min-w-0 flex-1">
          <h2 className="text-[13.5px] font-semibold text-foreground">Evaluations</h2>
          <p className="mt-0.5 text-[11.5px] leading-relaxed text-muted">
            The assistant's committed eval set, run end to end and scored with RAGAS (faithfulness,
            answer relevance) plus deterministic <strong>precision / recall / F1</strong> — retrieval
            against the expected page, the answer against an expected answer when one exists — and
            the contract checks: does it cite the right page, carry the documented facts, and refuse
            what it must refuse.
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          <Button
            size="sm"
            variant="secondary"
            onClick={() => void runs.refetch()}
            disabled={runs.isPending}
          >
            <RefreshCw className="size-3.5" /> Refresh
          </Button>
          <Button size="sm" onClick={() => void start()} disabled={starting || active}>
            {starting ? <Spinner className="size-3.5" /> : <Play className="size-3.5" />}
            {active ? 'Running…' : 'Run evaluation'}
          </Button>
        </div>
      </header>

      {runs.isPending ? (
        <p className="flex items-center gap-2 text-[12.5px] text-muted">
          <Spinner className="size-3.5" /> Loading evaluation history…
        </p>
      ) : runs.error ? (
        <p className="text-[12px] text-warning">{String(runs.error)}</p>
      ) : items.length === 0 ? (
        <p className="text-[12px] text-muted">
          No evaluations yet. A run takes a few minutes — it batches through every case so no single
          invocation approaches its timeout.
        </p>
      ) : (
        <div className="space-y-2">
          {items.map((run) => {
            const selected = run.runId === openRunId
            const metrics = orderedMetrics(run.metrics ?? {})
            return (
              <div
                key={run.runId}
                className={`rounded-lg border px-3 py-2 transition-colors ${
                  selected ? 'border-accent/40 bg-accent/5' : 'border-border bg-raised/40'
                }`}
              >
                <div className="flex flex-wrap items-center gap-2">
                  <Badge variant={RUN_VARIANT[String(run.status)] ?? 'default'} dot>
                    {run.status ?? 'queued'}
                  </Badge>
                  <span className="text-[12px] text-muted">
                    {run.completedCount ?? 0}/{run.caseCount || '—'} scored
                    {run.failedCount ? ` · ${run.failedCount} failed` : ''}
                    {run.skippedCount ? ` · ${run.skippedCount} skipped` : ''}
                  </span>
                  {metrics.map((name) => (
                    <span
                      key={name}
                      className="rounded border border-border bg-canvas px-1.5 py-0.5 text-[10.5px] text-muted"
                    >
                      {metricLabel(name)}{' '}
                      <span className="font-medium tabular-nums text-foreground">
                        {formatPercent(run.metrics?.[name])}
                      </span>
                    </span>
                  ))}
                  <span className="ml-auto flex items-center gap-2">
                    <span className="hidden text-[10.5px] text-subtle sm:inline">
                      {run.startedBy ? `by ${run.startedBy}` : ''}
                      {run.createdAt ? ` · ${run.createdAt.slice(0, 16).replace('T', ' ')}` : ''}
                    </span>
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => {
                        setOpenRunId(selected ? null : run.runId)
                        setOpenCaseId(null)
                      }}
                    >
                      {selected ? 'Hide' : 'Open'}
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      aria-label="Delete run"
                      onClick={() => void remove(run)}
                    >
                      <Trash2 className="size-3.5" />
                    </Button>
                  </span>
                </div>
                {run.error ? (
                  <p className="mt-1 text-[11.5px] text-warning">{run.error}</p>
                ) : null}
                {run.warning ? (
                  <p className="mt-1 text-[11.5px] text-warning">{run.warning}</p>
                ) : null}

                {selected ? (
                  <div className="mt-2 grid gap-2 lg:grid-cols-2">
                    <div className="overflow-hidden rounded-md border border-border">
                      <div className="border-b border-border bg-canvas px-2 py-1.5 text-[10.5px] font-semibold text-muted">
                        Cases ({cases.length})
                      </div>
                      <div className="scrollbar-thin max-h-64 divide-y divide-border overflow-y-auto">
                        {detail.isPending && cases.length === 0 ? (
                          <p className="flex items-center gap-2 px-2 py-3 text-[11.5px] text-muted">
                            <Spinner className="size-3" /> Loading cases…
                          </p>
                        ) : detail.error ? (
                          <p className="px-2 py-3 text-[11.5px] text-warning">
                            {String(detail.error)}
                          </p>
                        ) : cases.length === 0 ? (
                          <p className="px-2 py-3 text-[11.5px] text-muted">No case results yet.</p>
                        ) : (
                          cases.map((item) => (
                            <CaseRow
                              key={item.caseId}
                              item={item}
                              selected={item.caseId === openCaseId}
                              onOpen={() =>
                                setOpenCaseId(openCaseId === item.caseId ? null : item.caseId)
                              }
                            />
                          ))
                        )}
                      </div>
                    </div>

                    <div className="rounded-md border border-border bg-canvas p-2">
                      {artifact.isPending && openCaseId ? (
                        <p className="flex items-center gap-2 text-[11.5px] text-muted">
                          <Spinner className="size-3" /> Loading case…
                        </p>
                      ) : artifact.error ? (
                        <p className="text-[11.5px] text-warning">{String(artifact.error)}</p>
                      ) : artifact.data?.artifact ? (
                        <ArtifactView artifact={artifact.data.artifact} />
                      ) : (
                        <p className="text-[11.5px] text-subtle">
                          Select a case to read the answer, the passages it used and any metric that
                          could not be scored.
                        </p>
                      )}
                    </div>
                  </div>
                ) : null}
              </div>
            )
          })}
        </div>
      )}
    </section>
  )
}

function CaseRow({
  item,
  selected,
  onOpen,
}: {
  item: AviEvalCase
  selected: boolean
  onOpen: () => void
}) {
  const metrics = item.metrics ?? {}
  const failedMetrics = Object.keys(item.metricErrors ?? {})
  // One glance per case: retrieval F1 when the case has a ground-truth page,
  // otherwise the generator score.
  const primary =
    metrics.retrieval_f1 ?? metrics.answer_f1 ?? metrics.faithfulness ?? null
  return (
    <button
      type="button"
      onClick={onOpen}
      className={`flex w-full items-center gap-2 px-2 py-1.5 text-left transition-colors hover:bg-raised/50 ${
        selected ? 'bg-raised/60' : ''
      }`}
    >
      <span
        className={`size-1.5 shrink-0 rounded-full ${
          item.status === 'ok' ? 'bg-accent' : 'bg-warning'
        }`}
      />
      <span className="min-w-0 flex-1 truncate text-[11.5px] text-foreground">
        {item.question || item.caseId}
      </span>
      {failedMetrics.length > 0 ? (
        <span
          className="shrink-0 text-[10px] text-warning"
          title={`Not scored: ${failedMetrics.join(', ')}`}
        >
          !
        </span>
      ) : null}
      <span className="shrink-0 text-[10px] text-subtle">{item.kind}</span>
      {item.checks?.passed === true ? (
        <span className="shrink-0 text-[10px] text-accent">pass</span>
      ) : item.checks?.passed === false ? (
        <span className="shrink-0 text-[10px] text-warning">fail</span>
      ) : null}
      {primary !== null ? (
        <span className="shrink-0 text-[10.5px] tabular-nums text-muted">
          {formatPercent(primary)}
        </span>
      ) : null}
    </button>
  )
}

function ArtifactView({ artifact }: { artifact: AviEvalArtifact }) {
  const errors = Object.entries(artifact.errors ?? {})
  const metrics = orderedMetrics(artifact.metrics ?? {})
  return (
    <div className="scrollbar-thin max-h-64 space-y-2 overflow-y-auto text-[11.5px]">
      <div className="flex flex-wrap gap-1">
        {metrics.map((name) => (
          <span
            key={name}
            className="rounded border border-border bg-surface px-1.5 py-0.5 text-[10.5px] text-muted"
          >
            {metricLabel(name)}{' '}
            <span className="font-medium tabular-nums text-foreground">
              {formatPercent(artifact.metrics?.[name])}
            </span>
          </span>
        ))}
      </div>
      <p className="whitespace-pre-wrap text-foreground">{artifact.answer || '—'}</p>
      <div className="flex flex-wrap gap-2 text-[10.5px] text-muted">
        {artifact.intent?.kind ? <span>classifier: {artifact.intent.kind}</span> : null}
        {artifact.latencyMs ? <span>{artifact.latencyMs} ms</span> : null}
        {artifact.expectRefusal ? <span>expected: refusal</span> : null}
        {artifact.expectedRoute ? <span>expected page: {artifact.expectedRoute}</span> : null}
        {artifact.checks?.routes?.length ? (
          <span>cited: {artifact.checks.routes.slice(0, 4).join(', ')}</span>
        ) : null}
      </div>
      {errors.length > 0 ? (
        <ul className="space-y-0.5">
          {errors.map(([name, reason]) => (
            <li key={name} className="text-[10.5px] text-warning">
              {metricLabel(name)} — {reason}
            </li>
          ))}
        </ul>
      ) : null}
      {(artifact.contexts ?? []).length > 0 ? (
        <div>
          <p className="mb-1 text-[10.5px] font-semibold text-muted">Passages</p>
          <ul className="space-y-1">
            {(artifact.contexts ?? []).slice(0, 4).map((context, index) => (
              <li key={index} className="rounded border border-border bg-surface/60 p-1.5">
                <p className="mb-0.5 text-[10px] text-subtle">
                  {context.title || context.route || 'Passage'}
                </p>
                <p className="line-clamp-2 text-muted">{context.content}</p>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  )
}
