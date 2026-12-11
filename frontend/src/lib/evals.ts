/**
 * Evaluation lab: types, metric vocabulary and query keys.
 *
 * One Lab-store dataset feeds three surfaces:
 *
 * - **RAGAS** (`/evaluations`) — retrieve, generate, and score with the real
 *   `ragas` framework (retriever + generator metrics).
 * - **Agent tests** (`/agent-tests`) — run a saved agent and score it with code
 *   only (tool-call expectations, optional expected answer). No LLM judge.
 * - **A/B** (`/a-b-testing`) — one retrieval, two generator models, every metric
 *   namespaced `a.*` / `b.*` so the report can compare them side by side.
 *
 * `Compare` (`/compare`) is frontend-only: it diffs two completed runs.
 */

export type ExpectedSource = {
  documentId: string
  page?: number | null
}

/** One tool call a case expects an agent to make (name, optional args/result). */
export type ExpectedToolCall = {
  name: string
  /** Arguments that must be present on the actual call (a subset match). */
  args?: Record<string, unknown>
  /** Text the actual tool result must contain. */
  result?: string
}

export type EvalDataset = {
  datasetId: string
  name: string
  description: string
  caseCount?: number | null
  createdAt: string
  updatedAt: string
}

export type EvalCase = {
  caseId: string
  datasetId: string
  query: string
  expectedOutput: string
  expectedSources: ExpectedSource[]
  expectedToolCalls?: ExpectedToolCall[]
  sourceTraceId?: string | null
  metadata: Record<string, unknown>
  createdAt: string
}

export type EvalDatasetRun = {
  id: string
  name: string
  description: string
  createdAt?: string
  metadata?: Record<string, unknown>
}

export type EvalRunMode = 'rag' | 'retrieval' | 'code' | 'ab'
export type EvalTask = 'rag' | 'agent'

export type EvalRunConfig = {
  mode: EvalRunMode
  rerank?: boolean
  task?: EvalTask
  agentId?: string
  /** A/B only: the two models whose answers are compared. */
  models?: string[]
}

export type EvalRun = {
  runId: string
  datasetId: string
  datasetName: string
  knowledgeBaseNames: string[]
  config: EvalRunConfig
  status: 'queued' | 'running' | 'completed' | 'failed'
  caseCount: number
  completedCount: number
  failedCount: number
  skippedCount: number
  metrics: Record<string, number>
  error: string
  createdAt: string
  updatedAt: string
  completedAt?: string
}

export type EvalCaseResult = {
  caseId: string
  query: string
  status: 'ok' | 'error' | 'skipped'
  metrics: Record<string, number>
  error: string
  latencyMs: number
  retrievedCount: number
}

export type EvalToolCall = {
  name: string
  args?: Record<string, unknown>
  result?: string | null
  toolUseId?: string
  status?: string
}

export type EvalAnswerEntry = {
  model?: string
  answer: string
  metrics: Record<string, number>
  error?: string
}

export type EvalArtifact = {
  caseId: string
  query: string
  expectedOutput: string
  expectedSources: ExpectedSource[]
  expectedToolCalls: ExpectedToolCall[]
  status: string
  error: string
  /** Why a metric was not scored (e.g. "needs an expected answer"). */
  note: string
  mode: EvalRunMode
  task: EvalTask
  rerank: boolean
  knowledgeBaseNames: string[]
  contexts: Array<{
    documentId?: string
    page?: number | null
    fileName?: string
    text: string
  }>
  /** A/B: `{a: …, b: …}`; otherwise `{answer: …}`. */
  answers: Record<string, EvalAnswerEntry>
  answer: string
  /** The tool calls the agent actually made (agent tests). */
  toolCalls: EvalToolCall[]
  metrics: Record<string, number>
  /** Per-metric failure reasons (RAGAS keeps going, one metric at a time). */
  metricsErrors: Record<string, string>
  latencyMs: number
  retrieval: {
    chunks?: Array<Record<string, unknown>>
    sources?: Array<Record<string, unknown>>
    tools?: string[]
    meta?: Record<string, unknown>
  }
}

export const EVALS_QUERY_KEY = 'evals'
export const EVAL_DATASET_QUERY_KEY = 'eval-dataset'
export const EVAL_RUN_QUERY_KEY = 'eval-run'

export function datasetQueryKey(datasetId: string): string {
  return `${EVAL_DATASET_QUERY_KEY}:${datasetId}`
}

export function runQueryKey(runId: string): string {
  return `${EVAL_RUN_QUERY_KEY}:${runId}`
}

export function datasetRunsQueryKey(datasetId: string): string {
  return `eval-dataset-runs:${datasetId}`
}

/**
 * The curated Bedrock models an A/B run compares — mirror `EVAL_MODELS` in
 * `backend/services/apis/user-api/src/evals/config.py`.
 */
export const EVAL_MODELS = [
  { id: 'zai.glm-4.7-flash', label: 'GLM 4.7 Flash' },
  { id: 'nvidia.nemotron-nano-3-30b', label: 'Nemotron Nano 3 30B' },
  { id: 'deepseek.v3.2', label: 'DeepSeek V3.2' },
  { id: 'qwen.qwen3-next-80b-a3b', label: 'Qwen3 Next 80B' },
  { id: 'global.amazon.nova-2-lite-v1:0', label: 'Nova 2 Lite' },
] as const

export function evalModelLabel(model: string | undefined): string {
  if (!model) return '—'
  return EVAL_MODELS.find((entry) => entry.id === model)?.label ?? model
}

/** Display order + labels for every metric the runner can produce. */
export const METRIC_LABELS: Record<string, string> = {
  faithfulness: 'Faithfulness',
  answer_relevance: 'Answer relevance',
  answer_correctness: 'Answer correctness',
  context_recall: 'Context recall',
  context_precision: 'Context precision',
  context_f1: 'Context F1',
  retrieval_precision: 'Retrieval precision',
  retrieval_recall: 'Retrieval recall',
  retrieval_f1: 'Retrieval F1',
  answer_precision: 'Answer precision',
  answer_recall: 'Answer recall',
  answer_f1: 'Answer F1',
  route_accuracy: 'Page accuracy',
  fact_coverage: 'Fact coverage',
  refusal_accuracy: 'Refusal accuracy',
  pass_rate: 'Pass rate',
  tool_call_accuracy: 'Tool call accuracy',
  tool_call_f1: 'Tool call F1',
  tool_precision: 'Tool precision',
  tool_recall: 'Tool recall',
  tool_f1: 'Tool F1',
  tool_calls: 'Tool calls',
}

export const METRIC_ORDER = [
  'faithfulness',
  'answer_relevance',
  'answer_correctness',
  'context_recall',
  'context_precision',
  'context_f1',
  'retrieval_precision',
  'retrieval_recall',
  'retrieval_f1',
  'route_accuracy',
  'fact_coverage',
  'answer_precision',
  'answer_recall',
  'answer_f1',
  'refusal_accuracy',
  'pass_rate',
  'tool_call_accuracy',
  'tool_call_f1',
  'tool_precision',
  'tool_recall',
  'tool_f1',
  'tool_calls',
] as const

/** The metric groups RAGAS itself produces, shown as the run's options. */
export const RAGAS_RETRIEVER_METRICS = ['context_recall', 'context_precision', 'context_f1'] as const
export const RAGAS_GENERATOR_METRICS = ['faithfulness', 'answer_relevance'] as const
export const RAGAS_TOOL_METRICS = ['tool_call_accuracy', 'tool_call_f1'] as const

/** Namespaced metrics: `a.faithfulness` reads as "A · Faithfulness". */
function splitNamespace(name: string): { namespace: string; base: string } {
  const match = /^([ab])\.(.+)$/.exec(name)
  return match ? { namespace: match[1], base: match[2] } : { namespace: '', base: name }
}

export function metricLabel(name: string): string {
  const { namespace, base } = splitNamespace(name)
  const label = METRIC_LABELS[base] ?? base.replace(/_/g, ' ')
  return namespace ? `${namespace.toUpperCase()} · ${label}` : label
}

/** Metrics present in an aggregate (skips the `_cases` companion counters). */
export function orderedMetrics(metrics: Record<string, number>): string[] {
  const names = Object.keys(metrics || {}).filter((name) => !name.endsWith('_cases'))
  const rank = (name: string): number => {
    const { namespace, base } = splitNamespace(name)
    const index = (METRIC_ORDER as readonly string[]).indexOf(base)
    // Bare metrics first, then the A/B namespaces, then anything unknown.
    const group = namespace === 'a' ? 1 : namespace === 'b' ? 2 : index === -1 ? 3 : 0
    return group * 1000 + (index === -1 ? 500 : index)
  }
  return names.sort((left, right) => rank(left) - rank(right))
}

export function formatPercent(value: number | undefined): string {
  if (value === undefined || value === null) return '—'
  return `${Math.round(value * 100)}%`
}

export function formatMode(mode: string): string {
  switch (mode) {
    case 'retrieval':
      return 'Retrieval only'
    case 'code':
      return 'Code-scored agent test'
    case 'ab':
      return 'A/B (two models)'
    default:
      return 'RAGAS (answer + generator)'
  }
}

export function formatTask(task?: string): string {
  return task === 'agent' ? 'Agent' : 'RAG'
}

/** True when the run is an A/B comparison (two namespaced scorecards). */
export function isAbRun(run: Pick<EvalRun, 'config'>): boolean {
  return run.config?.mode === 'ab'
}
