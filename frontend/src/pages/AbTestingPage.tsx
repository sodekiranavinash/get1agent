import { useState } from 'react'
import { motion } from 'framer-motion'
import { BarChart3, Plus, Trash2 } from 'lucide-react'
import { Badge } from '../components/ui/Badge'
import { Button } from '../components/ui/Button'
import { Card } from '../components/ui/Card'
import { ErrorState } from '../components/ui/ErrorState'
import { PageHeader } from '../components/ui/PageHeader'
import { PageShell } from '../components/ui/PageShell'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '../components/ui/tabs'
import { useApiClient } from '../lib/api'
import { formatRelative } from '../lib/knowledgeBases'
import { invalidateQuery } from '../lib/query'
import {
  EVALS_QUERY_KEY,
  evalModelLabel,
  formatPercent,
  metricLabel,
  orderedMetrics,
  type EvalDataset,
  type EvalRun,
} from '../lib/evals'
import { NewRunDialog } from '../components/evals/EvalDialogs'
import { AbReportDialog } from '../components/evals/AbReportDialog'
import { EvaluationsSkeleton, useEvalsPageData } from './EvaluationsPage'
import { fadeUp, stagger } from '../lib/motion'

const RUN_VARIANT: Record<EvalRun['status'], 'success' | 'warning' | 'info' | 'default'> = {
  completed: 'success',
  failed: 'warning',
  running: 'info',
  queued: 'default',
}

/**
 * **A/B testing** — two generator models, the same questions, the same
 * retrieved context. Each answer is scored with RAGAS and the scorecards are
 * stored under `a.*` / `b.*`, so one run *is* the comparison; the report reads
 * both and names the winner per metric and per question.
 */
export function AbTestingPage() {
  const api = useApiClient()
  const { data, isPending, isError, error, refetch } = useEvalsPageData()

  const [tab, setTab] = useState('runs')
  const [runDialogOpen, setRunDialogOpen] = useState(false)
  const [runDatasetId, setRunDatasetId] = useState<string | undefined>(undefined)
  const [reportRunId, setReportRunId] = useState<string | null>(null)

  if (isPending) return <EvaluationsSkeleton />

  if (isError) {
    return (
      <PageShell>
        <div className="flex min-h-[60vh] items-center justify-center">
          <ErrorState title="Couldn't load A/B tests" error={error} onRetry={() => refetch()} />
        </div>
      </PageShell>
    )
  }

  const datasets = data?.datasets ?? []
  const kbs = data?.kbs ?? []
  const runs = (data?.runs ?? []).filter((run) => run.config?.mode === 'ab')

  function refresh() {
    invalidateQuery(EVALS_QUERY_KEY)
    refetch()
  }

  async function remove(run: EvalRun) {
    if (!window.confirm(`Delete this A/B run of "${run.datasetName}"?`)) return
    try {
      await api.delete(`/v1/evals/runs/${run.runId}`)
    } finally {
      refresh()
    }
  }

  return (
    <PageShell>
      <PageHeader
        title="A/B testing"
        description="Compare two generator models on the same golden questions and the same retrieved context — every RAGAS metric reported per model, with a winner."
        badge="Evaluate"
        badgeVariant="info"
        action={{
          label: 'New A/B test',
          icon: <Plus className="size-3.5" />,
          onClick: () => {
            setRunDatasetId(datasets[0]?.datasetId)
            setRunDialogOpen(true)
          },
        }}
      />

      <motion.div variants={stagger} initial="hidden" animate="show" className="space-y-3">
        <motion.div variants={fadeUp}>
          <Tabs value={tab} onValueChange={setTab}>
            <TabsList>
              <TabsTrigger value="runs">A/B runs</TabsTrigger>
              <TabsTrigger value="datasets">Datasets</TabsTrigger>
            </TabsList>

            <TabsContent value="runs">
              {runs.length === 0 ? (
                <Card className="p-10 text-center">
                  <BarChart3 className="mx-auto size-6 text-subtle" strokeWidth={1.5} />
                  <p className="mt-3 text-[13px] text-muted">
                    No A/B runs yet. Start one to compare two models on identical context.
                  </p>
                </Card>
              ) : (
                <Card padding="none" className="overflow-hidden">
                  <div className="divide-y divide-border">
                    {runs.map((run) => {
                      const [modelA, modelB] = run.config?.models ?? []
                      const metrics = orderedMetrics(run.metrics ?? {})
                      const lead = metrics.find((name) => name.startsWith('a.') && name.endsWith('faithfulness'))
                      const leadBase = lead?.slice(2) ?? 'faithfulness'
                      const scoreA = run.metrics?.[`a.${leadBase}`]
                      const scoreB = run.metrics?.[`b.${leadBase}`]
                      return (
                        <div
                          key={run.runId}
                          onClick={() => setReportRunId(run.runId)}
                          className="flex cursor-pointer flex-wrap items-center gap-3 px-4 py-3 transition-colors hover:bg-raised/30"
                        >
                          <div className="min-w-0 flex-1">
                            <p className="truncate text-[13px] font-medium text-foreground">
                              {run.datasetName}
                            </p>
                            <p className="truncate text-xs text-muted">
                              {evalModelLabel(modelA)} vs {evalModelLabel(modelB)}
                              {run.knowledgeBaseNames?.length
                                ? ` · ${run.knowledgeBaseNames.join(', ')}`
                                : ''}
                            </p>
                          </div>
                          <div className="hidden items-center gap-1.5 md:flex">
                            <span className="rounded border border-border bg-canvas px-2 py-1 text-[11px] text-muted">
                              {metricLabel(leadBase)} A{' '}
                              <span className="font-medium tabular-nums text-foreground">{formatPercent(scoreA)}</span>
                            </span>
                            <span className="rounded border border-border bg-canvas px-2 py-1 text-[11px] text-muted">
                              {metricLabel(leadBase)} B{' '}
                              <span className="font-medium tabular-nums text-foreground">{formatPercent(scoreB)}</span>
                            </span>
                          </div>
                          <span className="text-xs text-muted">
                            {run.completedCount}/{run.caseCount}
                          </span>
                          <Badge variant={RUN_VARIANT[run.status]} dot>
                            {run.status}
                          </Badge>
                          <span className="hidden w-24 text-right text-xs text-subtle sm:block">
                            {formatRelative(run.createdAt)}
                          </span>
                          <Button
                            variant="ghost"
                            size="sm"
                            aria-label="Delete A/B run"
                            onClick={(event) => {
                              event.stopPropagation()
                              void remove(run)
                            }}
                            icon={<Trash2 className="size-3.5" />}
                          >
                            {null}
                          </Button>
                        </div>
                      )
                    })}
                  </div>
                </Card>
              )}
            </TabsContent>

            <TabsContent value="datasets">
              <DatasetsSummary datasets={datasets} />
            </TabsContent>
          </Tabs>
        </motion.div>
      </motion.div>

      <NewRunDialog
        key={`ab-${runDatasetId ?? 'none'}`}
        surface="ab"
        open={runDialogOpen}
        datasets={datasets}
        initialDatasetId={runDatasetId}
        knowledgeBases={kbs}
        agents={[]}
        onOpenChange={setRunDialogOpen}
        onStarted={(run) => {
          refresh()
          setTab('runs')
          setReportRunId(run.runId)
        }}
      />
      <AbReportDialog
        key={reportRunId ?? 'none'}
        runId={reportRunId}
        onOpenChange={(open) => !open && setReportRunId(null)}
      />
    </PageShell>
  )
}

function DatasetsSummary({ datasets }: { datasets: EvalDataset[] }) {
  if (datasets.length === 0) {
    return (
      <Card className="p-8 text-center text-[13px] text-muted">
        No datasets yet. Create one on the Evaluations page, then start an A/B test.
      </Card>
    )
  }
  return (
    <Card padding="none" className="overflow-hidden">
      <div className="divide-y divide-border">
        {datasets.map((dataset) => (
          <div key={dataset.datasetId} className="flex items-center gap-3 px-4 py-3">
            <div className="min-w-0 flex-1">
              <p className="truncate text-[13px] font-medium text-foreground">{dataset.name}</p>
              {dataset.description ? (
                <p className="truncate text-xs text-muted">{dataset.description}</p>
              ) : null}
            </div>
            <span className="text-xs text-muted">
              {typeof dataset.caseCount === 'number' ? `${dataset.caseCount} cases` : '—'}
            </span>
          </div>
        ))}
      </div>
    </Card>
  )
}
