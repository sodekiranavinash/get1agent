import { useState } from 'react'
import { motion } from 'framer-motion'
import { Plus } from 'lucide-react'
import { ErrorState } from '../components/ui/ErrorState'
import { PageHeader } from '../components/ui/PageHeader'
import { PageShell } from '../components/ui/PageShell'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '../components/ui/tabs'
import { invalidateQuery } from '../lib/query'
import { EVALS_QUERY_KEY, datasetQueryKey, datasetRunsQueryKey, type EvalDataset } from '../lib/evals'
import { RunsTab } from '../components/evals/RunsTab'
import { RunDetailDialog } from '../components/evals/RunDetailDialog'
import { DatasetsTab } from '../components/evals/DatasetsTab'
import { DatasetDetailDialog } from '../components/evals/DatasetDetailDialog'
import { AddCasesDialog, NewCaseDialog, NewDatasetDialog, NewRunDialog } from '../components/evals/EvalDialogs'
import { EvaluationsSkeleton, useEvalsPageData } from './EvaluationsPage'
import { fadeUp, stagger } from '../lib/motion'

/**
 * **Agent tests** — the judge-free testing framework.
 *
 * A question (or a whole golden dataset) is run through a saved agent, and the
 * run is scored **in code** against the expectations stored on the case:
 *
 * - the tool calls it made (name, arguments, expected result) → tool recall,
 *   precision, F1 (argument- and result-aware, order-insensitive) plus RAGAS'
 *   deterministic `ToolCallAccuracy` / `ToolCallF1`;
 * - its answer against the expected answer (token F1) → answer correctness.
 *
 * No model judges anything, so a result is repeatable and free.
 */
export function AgentTestsPage() {
  const { data, isPending, isError, error, refetch } = useEvalsPageData()

  const [tab, setTab] = useState('datasets')
  const [newDatasetOpen, setNewDatasetOpen] = useState(false)
  const [addCasesDataset, setAddCasesDataset] = useState<EvalDataset | null>(null)
  const [addQuestionDataset, setAddQuestionDataset] = useState<EvalDataset | null>(null)
  const [runDialogOpen, setRunDialogOpen] = useState(false)
  const [runDatasetId, setRunDatasetId] = useState<string | undefined>(undefined)
  const [openRunId, setOpenRunId] = useState<string | null>(null)
  const [detailDataset, setDetailDataset] = useState<EvalDataset | null>(null)

  function refresh() {
    invalidateQuery(EVALS_QUERY_KEY)
    if (detailDataset) {
      invalidateQuery(datasetQueryKey(detailDataset.datasetId))
      invalidateQuery(datasetRunsQueryKey(detailDataset.datasetId))
    }
    refetch()
  }

  if (isPending) return <EvaluationsSkeleton />

  if (isError) {
    return (
      <PageShell>
        <div className="flex min-h-[60vh] items-center justify-center">
          <ErrorState title="Couldn't load agent tests" error={error} onRetry={() => refetch()} />
        </div>
      </PageShell>
    )
  }

  const datasets = data?.datasets ?? []
  const runs = data?.runs ?? []
  const agents = data?.agents ?? []
  const agentRuns = runs.filter((run) => run.config?.mode === 'code')

  const action =
    tab === 'datasets'
      ? { label: 'New dataset', icon: <Plus className="size-3.5" />, onClick: () => setNewDatasetOpen(true) }
      : {
          label: 'New agent test',
          icon: <Plus className="size-3.5" />,
          onClick: () => {
            setRunDatasetId(datasets[0]?.datasetId)
            setRunDialogOpen(true)
          },
        }

  return (
    <PageShell>
      <PageHeader
        title="Agent tests"
        description="Run a saved agent against questions with expected tool calls and answers, and score the run entirely in code — no LLM judge."
        badge="Evaluate"
        badgeVariant="info"
        action={action}
      />

      <motion.div variants={stagger} initial="hidden" animate="show" className="space-y-3">
        <motion.div variants={fadeUp}>
          <Tabs value={tab} onValueChange={setTab}>
            <TabsList>
              <TabsTrigger value="datasets">Questions</TabsTrigger>
              <TabsTrigger value="runs">Runs</TabsTrigger>
            </TabsList>

            <TabsContent value="datasets">
              <div className="space-y-3">
                <ScoringCard />
                <DatasetsTab
                  datasets={datasets}
                  onRefresh={refresh}
                  onOpen={(dataset) => {
                    invalidateQuery(datasetQueryKey(dataset.datasetId))
                    invalidateQuery(datasetRunsQueryKey(dataset.datasetId))
                    setDetailDataset(dataset)
                  }}
                  onAddCases={(dataset) => setAddQuestionDataset(dataset)}
                  onRun={(dataset) => {
                    setRunDatasetId(dataset.datasetId)
                    setRunDialogOpen(true)
                  }}
                />
              </div>
            </TabsContent>

            <TabsContent value="runs">
              <RunsTab runs={agentRuns} onOpen={setOpenRunId} onRefresh={refresh} />
            </TabsContent>
          </Tabs>
        </motion.div>
      </motion.div>

      <NewDatasetDialog open={newDatasetOpen} onOpenChange={setNewDatasetOpen} onCreated={refresh} />
      <NewCaseDialog
        dataset={addQuestionDataset}
        onOpenChange={(open) => {
          if (!open) setAddQuestionDataset(null)
        }}
        onAdded={refresh}
      />
      <AddCasesDialog
        dataset={addCasesDataset}
        onOpenChange={(open) => {
          if (!open) setAddCasesDataset(null)
        }}
        onAdded={refresh}
      />
      <NewRunDialog
        key={`agent-${runDatasetId ?? 'none'}`}
        surface="agent"
        open={runDialogOpen}
        datasets={datasets}
        initialDatasetId={runDatasetId}
        knowledgeBases={[]}
        agents={agents}
        onOpenChange={setRunDialogOpen}
        onStarted={(run) => {
          refresh()
          setTab('runs')
          setOpenRunId(run.runId)
        }}
      />
      <RunDetailDialog
        key={openRunId ?? 'none'}
        runId={openRunId}
        onOpenChange={(open) => !open && setOpenRunId(null)}
      />
      <DatasetDetailDialog
        key={detailDataset?.datasetId ?? 'none'}
        dataset={detailDataset}
        runLabel="Run agent test"
        onOpenChange={(open) => !open && setDetailDataset(null)}
        onRun={(dataset) => {
          setDetailDataset(null)
          setRunDatasetId(dataset.datasetId)
          setRunDialogOpen(true)
        }}
        onAddQuestion={(dataset) => {
          setDetailDataset(null)
          setAddQuestionDataset(dataset)
        }}
        onAddCases={(dataset) => {
          setDetailDataset(null)
          setAddCasesDataset(dataset)
        }}
      />
    </PageShell>
  )
}

function ScoringCard() {
  return (
    <div className="rounded-lg border border-border bg-canvas/40 p-4">
      <p className="mb-2 text-[11px] font-semibold text-muted">How a run is scored (code only)</p>
      <div className="grid gap-3 text-[12px] text-muted sm:grid-cols-2">
        <div>
          <p className="text-foreground">Expected tool calls</p>
          <p>
            Tool recall, precision and F1 over the calls the agent made. Expected arguments must be present on the
            actual call, an expected result must appear in the actual result, and order never matters.
          </p>
          <p className="mt-1 text-subtle">RAGAS also adds its deterministic tool call accuracy and tool call F1.</p>
        </div>
        <div>
          <p className="text-foreground">Expected answer</p>
          <p>
            Answer correctness is token-level F1 against the expected answer. A question without one still scores its
            tool calls.
          </p>
          <p className="mt-1 text-subtle">Nothing here calls a model to judge another model's output.</p>
        </div>
      </div>
    </div>
  )
}
