import { useEffect, useMemo, useState } from 'react'
import { Copy, RefreshCw } from 'lucide-react'
import { Badge } from '../ui/Badge'
import { Button } from '../ui/Button'
import { Dialog } from '../ui/Dialog'
import { Spinner } from '../ui/Spinner'
import { useApiClient } from '../../lib/api'
import { usePageQuery } from '../../hooks/usePageQuery'
import {
  EVAL_MODELS,
  METRIC_ORDER,
  evalModelLabel,
  formatPercent,
  metricLabel,
  runQueryKey,
  type EvalCaseResult,
  type EvalRun,
} from '../../lib/evals'

type RunPayload = { run: EvalRun; cases: EvalCaseResult[] }

/** The two namespaced models of an A/B run, in A/B order. */
function abModels(run: EvalRun | undefined): [string, string] {
  const [a, b] = run?.config?.models ?? []
  return [a ?? EVAL_MODELS[0].id, b ?? EVAL_MODELS[1].id]
}

/** Strip the `a.`/`b.` prefix so the two scorecards line up. */
function baseMetrics(metrics: Record<string, number>, namespace: 'a' | 'b'): Record<string, number> {
  const out: Record<string, number> = {}
  for (const [name, value] of Object.entries(metrics ?? {})) {
    if (name.startsWith(`${namespace}.`)) out[name.slice(2)] = value
    else if (!name.startsWith('a.') && !name.startsWith('b.')) out[name] = value
  }
  return out
}

/**
 * The A/B report: one retrieval, two models, scored with RAGAS on identical
 * context. Every metric appears for both models with the delta and a verdict,
 * the per-question table says who won each question, and the whole report can
 * be copied as Markdown.
 */
export function AbReportDialog({
  runId,
  onOpenChange,
}: {
  runId: string | null
  onOpenChange: (open: boolean) => void
}) {
  const api = useApiClient()
  const { data, isPending, refetch } = usePageQuery<RunPayload>(
    runQueryKey(runId ?? 'none'),
    async () => {
      const [run, cases] = await Promise.all([
        api.get<{ run: EvalRun }>(`/v1/evals/runs/${runId}`),
        api.get<{ cases: EvalCaseResult[] }>(`/v1/evals/runs/${runId}/cases`),
      ])
      return { run: run.run, cases: cases.cases }
    },
    { enabled: runId !== null },
  )

  const run = data?.run
  const running = run?.status === 'queued' || run?.status === 'running'

  useEffect(() => {
    if (!runId || !running) return
    const timer = window.setInterval(() => refetch(), 4000)
    return () => window.clearInterval(timer)
  }, [runId, running, refetch])

  const [modelA, modelB] = abModels(run)
  const scoresA = useMemo(() => baseMetrics(run?.metrics ?? {}, 'a'), [run])
  const scoresB = useMemo(() => baseMetrics(run?.metrics ?? {}, 'b'), [run])

  const rows = useMemo(() => {
    const names = new Set<string>([...Object.keys(scoresA), ...Object.keys(scoresB)])
    const rank = (name: string): number => {
      const index = METRIC_ORDER.indexOf(name as (typeof METRIC_ORDER)[number])
      return index === -1 ? METRIC_ORDER.length : index
    }
    return Array.from(names).sort((left, right) => rank(left) - rank(right))
  }, [scoresA, scoresB])

  const primary = rows.find((name) => name === 'faithfulness') ?? rows[0]
  const verdict = useMemo(() => {
    let a = 0
    let b = 0
    for (const name of rows) {
      const left = scoresA[name]
      const right = scoresB[name]
      if (left === undefined || right === undefined) continue
      if (right > left) b += 1
      else if (left > right) a += 1
    }
    return { a, b }
  }, [rows, scoresA, scoresB])

  const [copied, setCopied] = useState(false)

  function copyReport() {
    if (!run) return
    const lines: string[] = [
      `# A/B report · ${run.datasetName}`,
      '',
      `Model A: ${evalModelLabel(modelA)}`,
      `Model B: ${evalModelLabel(modelB)}`,
      `Cases: ${run.completedCount}/${run.caseCount} scored${run.failedCount ? `, ${run.failedCount} failed` : ''}`,
      '',
      '| Metric | A | B | Δ (B − A) | Better |',
      '| --- | --- | --- | --- | --- |',
    ]
    for (const name of rows) {
      const left = scoresA[name]
      const right = scoresB[name]
      const delta = left !== undefined && right !== undefined ? right - left : undefined
      lines.push(
        `| ${metricLabel(name)} | ${formatPercent(left)} | ${formatPercent(right)} | ${
          delta === undefined ? '—' : `${delta > 0 ? '+' : ''}${Math.round(delta * 100)}%`
        } | ${delta === undefined ? '—' : delta > 0 ? 'B' : delta < 0 ? 'A' : 'tie'} |`,
      )
    }
    const cases = data?.cases ?? []
    if (cases.length) {
      lines.push('', '## Per question', '', '| Question | A | B | Better |', '| --- | --- | --- | --- |')
      for (const item of cases) {
        const left = primary ? caseMetric(item, primary, 'a') : undefined
        const right = primary ? caseMetric(item, primary, 'b') : undefined
        const better =
          left === undefined || right === undefined ? '—' : right > left ? 'B' : left > right ? 'A' : 'tie'
        lines.push(
          `| ${(item.query || '').replace(/\|/g, '\\|').slice(0, 120)} | ${formatPercent(left)} | ${formatPercent(
            right,
          )} | ${better} |`,
        )
      }
    }
    const text = lines.join('\n')
    void navigator.clipboard?.writeText(text).then(
      () => {
        setCopied(true)
        window.setTimeout(() => setCopied(false), 2000)
      },
      () => setCopied(false),
    )
  }

  return (
    <Dialog
      open={runId !== null}
      onOpenChange={onOpenChange}
      size="2xl"
      title={run ? `A/B report · ${run.datasetName}` : 'A/B report'}
      description={run ? `${evalModelLabel(modelA)} vs ${evalModelLabel(modelB)} · same questions, same retrieved context` : undefined}
      footer={
        <>
          <Button
            variant="outline"
            size="sm"
            onClick={() => refetch()}
            icon={<RefreshCw className="size-3.5" />}
          >
            Refresh
          </Button>
          <Button
            variant="outline"
            size="sm"
            onClick={copyReport}
            disabled={!run || running}
            icon={<Copy className="size-3.5" />}
          >
            {copied ? 'Copied' : 'Copy report'}
          </Button>
        </>
      }
    >
      {isPending && !run ? (
        <div className="flex items-center gap-2 py-8 text-[13px] text-muted">
          <Spinner size="sm" /> Loading report…
        </div>
      ) : !run ? (
        <p className="py-8 text-center text-[13px] text-muted">Run not found.</p>
      ) : (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant={run.status === 'completed' ? 'success' : run.status === 'failed' ? 'warning' : 'info'} dot>
              {run.status}
            </Badge>
            <span className="text-[12.5px] text-muted">
              {run.completedCount}/{run.caseCount} scored
              {run.failedCount ? ` · ${run.failedCount} failed` : ''}
              {run.skippedCount ? ` · ${run.skippedCount} skipped` : ''}
            </span>
            {running ? <Spinner size="xs" /> : null}
          </div>

          {run.error ? <p className="text-[12.5px] text-warning">{run.error}</p> : null}

          <div className="grid gap-3 sm:grid-cols-2">
            <ModelCard label="Model A" model={modelA} wins={verdict.a} highlight={verdict.a > verdict.b} />
            <ModelCard label="Model B" model={modelB} wins={verdict.b} highlight={verdict.b > verdict.a} />
          </div>

          <div className="overflow-x-auto rounded-lg border border-border">
            <table className="w-full min-w-[560px] text-left">
              <thead>
                <tr className="border-b border-border bg-raised/40 text-[11px] font-semibold text-muted">
                  <th className="px-4 py-2.5">Metric</th>
                  <th className="px-4 py-2.5">A</th>
                  <th className="px-4 py-2.5">B</th>
                  <th className="px-4 py-2.5">Δ (B − A)</th>
                  <th className="px-4 py-2.5">Better</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {rows.length === 0 ? (
                  <tr>
                    <td colSpan={5} className="px-4 py-6 text-center text-[13px] text-muted">
                      {running ? 'Scoring…' : 'No metrics yet.'}
                    </td>
                  </tr>
                ) : (
                  rows.map((name) => {
                    const left = scoresA[name]
                    const right = scoresB[name]
                    const delta = left !== undefined && right !== undefined ? right - left : undefined
                    return (
                      <tr key={name}>
                        <td className="px-4 py-2.5 text-[13px] text-foreground">{metricLabel(name)}</td>
                        <td className="px-4 py-2.5 text-[13px] tabular-nums text-muted">{formatPercent(left)}</td>
                        <td className="px-4 py-2.5 text-[13px] tabular-nums text-muted">{formatPercent(right)}</td>
                        <td
                          className={`px-4 py-2.5 text-[13px] tabular-nums ${
                            delta === undefined
                              ? 'text-subtle'
                              : delta > 0
                                ? 'text-success'
                                : delta < 0
                                  ? 'text-warning'
                                  : 'text-muted'
                          }`}
                        >
                          {delta === undefined ? '—' : `${delta > 0 ? '+' : ''}${Math.round(delta * 100)}%`}
                        </td>
                        <td className="px-4 py-2.5 text-[12.5px] text-muted">
                          {delta === undefined ? '—' : delta > 0 ? 'B' : delta < 0 ? 'A' : 'tie'}
                        </td>
                      </tr>
                    )
                  })
                )}
              </tbody>
            </table>
          </div>

          <div className="overflow-hidden rounded-lg border border-border">
            <div className="border-b border-border bg-raised/40 px-3 py-2 text-[11px] font-semibold text-muted">
              Per question{primary ? ` · ${metricLabel(primary)}` : ''}
            </div>
            <div className="max-h-[36vh] divide-y divide-border overflow-y-auto">
              {(data?.cases ?? []).map((item) => {
                const left = primary ? caseMetric(item, primary, 'a') : undefined
                const right = primary ? caseMetric(item, primary, 'b') : undefined
                const better =
                  left === undefined || right === undefined ? '—' : right > left ? 'B' : left > right ? 'A' : 'tie'
                return (
                  <div key={item.caseId} className="flex items-center gap-3 px-3 py-2">
                    <p className="min-w-0 flex-1 truncate text-[12.5px] text-foreground">
                      {item.query || '(empty query)'}
                    </p>
                    <span className="text-[12px] tabular-nums text-muted">A {formatPercent(left)}</span>
                    <span className="text-[12px] tabular-nums text-muted">B {formatPercent(right)}</span>
                    <span
                      className={`w-8 text-right text-[12px] font-medium ${
                        better === 'B' ? 'text-success' : better === 'A' ? 'text-warning' : 'text-subtle'
                      }`}
                    >
                      {better}
                    </span>
                  </div>
                )
              })}
              {(data?.cases ?? []).length === 0 ? (
                <p className="px-3 py-6 text-center text-[12.5px] text-muted">No case results yet.</p>
              ) : null}
            </div>
          </div>
        </div>
      )}
    </Dialog>
  )
}

function caseMetric(item: EvalCaseResult, base: string, namespace: 'a' | 'b'): number | undefined {
  return item.metrics?.[`${namespace}.${base}`] ?? item.metrics?.[base]
}

function ModelCard({
  label,
  model,
  wins,
  highlight,
}: {
  label: string
  model: string
  wins: number
  highlight: boolean
}) {
  return (
    <div
      className={`rounded-lg border p-3 ${
        highlight ? 'border-success/40 bg-success/5' : 'border-border bg-canvas/40'
      }`}
    >
      <p className="text-[11px] font-semibold text-muted">{label}</p>
      <p className="text-[13px] text-foreground">{evalModelLabel(model)}</p>
      <p className="mt-1 text-[12px] text-muted">
        Wins {wins} metric{wins === 1 ? '' : 's'}
      </p>
    </div>
  )
}
