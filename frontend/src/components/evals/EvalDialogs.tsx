import { useState } from 'react'
import { Plus, Trash2 } from 'lucide-react'
import { Button } from '../ui/Button'
import { Dialog } from '../ui/Dialog'
import { Spinner } from '../ui/Spinner'
import { SimpleSelect } from '../ui/SimpleSelect'
import { ApiError, useApiClient } from '../../lib/api'
import type { KnowledgeBase } from '../../lib/knowledgeBases'
import {
  EVAL_MODELS,
  RAGAS_GENERATOR_METRICS,
  RAGAS_RETRIEVER_METRICS,
  metricLabel,
  type EvalDataset,
  type EvalRun,
  type EvalRunMode,
  type ExpectedToolCall,
} from '../../lib/evals'

const INPUT_CLASS =
  'w-full rounded-md border border-border-strong bg-canvas px-3 py-2 text-[13px] text-foreground outline-none transition-colors placeholder:text-subtle focus:border-accent/50 focus:ring-2 focus:ring-accent/25'

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message
  return error instanceof Error ? error.message : 'Something went wrong'
}

export function NewDatasetDialog({
  open,
  onOpenChange,
  onCreated,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  onCreated: () => void
}) {
  const api = useApiClient()
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function submit() {
    if (!name.trim()) {
      setError('Name is required')
      return
    }
    setBusy(true)
    setError('')
    try {
      await api.post('/v1/evals/datasets', { name: name.trim(), description: description.trim() })
      setName('')
      setDescription('')
      onCreated()
      onOpenChange(false)
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title="New dataset"
      description="A golden set of questions — with expected sources, answers and tool calls — every test surface scores against."
      footer={
        <>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button onClick={submit} disabled={busy} icon={busy ? <Spinner size="xs" /> : <Plus className="size-3.5" />}>
            Create dataset
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <label className="block space-y-1">
          <span className="text-[11px] font-semibold text-muted">Name</span>
          <input
            className={INPUT_CLASS}
            value={name}
            placeholder="support-faq"
            onChange={(event) => setName(event.target.value)}
          />
        </label>
        <label className="block space-y-1">
          <span className="text-[11px] font-semibold text-muted">Description</span>
          <textarea
            className={`${INPUT_CLASS} min-h-[72px]`}
            value={description}
            placeholder="What this dataset covers"
            onChange={(event) => setDescription(event.target.value)}
          />
        </label>
        {error ? <p className="text-[12.5px] text-warning">{error}</p> : null}
      </div>
    </Dialog>
  )
}

export function AddCasesDialog({
  dataset,
  onOpenChange,
  onAdded,
}: {
  dataset: EvalDataset | null
  onOpenChange: (open: boolean) => void
  onAdded: () => void
}) {
  const api = useApiClient()
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const placeholder = `[
  {
    "query": "What is the refund window?",
    "expectedOutput": "30 days",
    "expectedSources": [{ "documentId": "<doc id>", "page": 3 }]
  },
  {
    "query": "Check the exchange rate and tell me the total",
    "expectedOutput": "The total is 4,250 rupees.",
    "expectedToolCalls": [
      { "name": "http-fetch", "args": { "url": "https://api.example/rates" } },
      { "name": "code-interpreter", "args": { "code": "4250" }, "result": "4250" }
    ]
  }
]`

  async function submit() {
    if (!dataset) return
    let parsed: unknown
    try {
      parsed = JSON.parse(text)
    } catch {
      setError('Cases must be valid JSON (an array of objects).')
      return
    }
    if (!Array.isArray(parsed) || parsed.length === 0) {
      setError('Provide a non-empty JSON array of cases.')
      return
    }
    setBusy(true)
    setError('')
    try {
      await api.post(`/v1/evals/datasets/${dataset.datasetId}/cases`, { cases: parsed })
      setText('')
      onAdded()
      onOpenChange(false)
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog
      open={dataset !== null}
      onOpenChange={onOpenChange}
      size="xl"
      title={`Add cases${dataset ? ` · ${dataset.name}` : ''}`}
      description="Paste a JSON array of cases. `query` is required; expectedOutput unlocks RAGAS correctness/retrieval metrics, expectedSources the retrieval checks, and expectedToolCalls the code-scored agent metrics."
      footer={
        <>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button onClick={submit} disabled={busy} icon={busy ? <Spinner size="xs" /> : null}>
            Add cases
          </Button>
        </>
      }
    >
      <textarea
        className={`${INPUT_CLASS} min-h-[280px] font-mono text-[12px]`}
        value={text}
        placeholder={placeholder}
        onChange={(event) => setText(event.target.value)}
      />
      {error ? <p className="mt-2 text-[12.5px] text-warning">{error}</p> : null}
    </Dialog>
  )
}

type ToolCallDraft = { name: string; args: string; result: string }

const EMPTY_CALL: ToolCallDraft = { name: '', args: '', result: '' }

/**
 * Add one question by hand — the agent-test surface's "add a question" path.
 * Expected tool calls are entered as rows (name, arguments JSON, result text),
 * which is exactly what the code scorer compares a run against.
 */
export function NewCaseDialog({
  dataset,
  onOpenChange,
  onAdded,
}: {
  dataset: EvalDataset | null
  onOpenChange: (open: boolean) => void
  onAdded: () => void
}) {
  const api = useApiClient()
  const [query, setQuery] = useState('')
  const [expectedOutput, setExpectedOutput] = useState('')
  const [calls, setCalls] = useState<ToolCallDraft[]>([{ ...EMPTY_CALL }])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  function reset() {
    setQuery('')
    setExpectedOutput('')
    setCalls([{ ...EMPTY_CALL }])
  }

  function updateCall(index: number, patch: Partial<ToolCallDraft>) {
    setCalls((current) => current.map((call, i) => (i === index ? { ...call, ...patch } : call)))
  }

  async function submit() {
    if (!dataset) return
    if (!query.trim()) {
      setError('A question is required.')
      return
    }
    const expectedToolCalls: ExpectedToolCall[] = []
    for (const call of calls) {
      const name = call.name.trim()
      if (!name) continue
      const entry: ExpectedToolCall = { name }
      if (call.args.trim()) {
        try {
          const parsed = JSON.parse(call.args)
          if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
            setError(`Arguments for "${name}" must be a JSON object.`)
            return
          }
          entry.args = parsed as Record<string, unknown>
        } catch {
          setError(`Arguments for "${name}" are not valid JSON.`)
          return
        }
      }
      if (call.result.trim()) entry.result = call.result.trim()
      expectedToolCalls.push(entry)
    }
    setBusy(true)
    setError('')
    try {
      await api.post(`/v1/evals/datasets/${dataset.datasetId}/cases`, {
        cases: [
          {
            query: query.trim(),
            expectedOutput: expectedOutput.trim(),
            ...(expectedToolCalls.length ? { expectedToolCalls } : {}),
          },
        ],
      })
      reset()
      onAdded()
      onOpenChange(false)
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog
      open={dataset !== null}
      onOpenChange={onOpenChange}
      size="xl"
      title={`Add a question${dataset ? ` · ${dataset.name}` : ''}`}
      description="Ask the agent this question, and list the tool calls (with arguments and expected results) a correct run must make. Scoring is code-only — no LLM judge."
      footer={
        <>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button onClick={submit} disabled={busy} icon={busy ? <Spinner size="xs" /> : <Plus className="size-3.5" />}>
            Add question
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <label className="block space-y-1">
          <span className="text-[11px] font-semibold text-muted">Question</span>
          <textarea
            className={`${INPUT_CLASS} min-h-[68px]`}
            value={query}
            placeholder="What is the refund window for annual plans?"
            onChange={(event) => setQuery(event.target.value)}
          />
        </label>
        <label className="block space-y-1">
          <span className="text-[11px] font-semibold text-muted">Expected answer (optional)</span>
          <textarea
            className={`${INPUT_CLASS} min-h-[60px]`}
            value={expectedOutput}
            placeholder="Scores answer correctness (token F1) against this."
            onChange={(event) => setExpectedOutput(event.target.value)}
          />
        </label>

        <div className="space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-semibold text-muted">Expected tool calls</span>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => setCalls((current) => [...current, { ...EMPTY_CALL }])}
              icon={<Plus className="size-3.5" />}
            >
              Add call
            </Button>
          </div>
          <div className="space-y-2">
            {calls.map((call, index) => (
              <div key={index} className="grid gap-2 rounded-md border border-border bg-canvas/40 p-2 sm:grid-cols-[160px_1fr_1fr_auto]">
                <input
                  className={INPUT_CLASS}
                  value={call.name}
                  placeholder="tool name"
                  onChange={(event) => updateCall(index, { name: event.target.value })}
                />
                <input
                  className={`${INPUT_CLASS} font-mono text-[12px]`}
                  value={call.args}
                  placeholder='args JSON, e.g. {"url":"…"}'
                  onChange={(event) => updateCall(index, { args: event.target.value })}
                />
                <input
                  className={INPUT_CLASS}
                  value={call.result}
                  placeholder="result must contain…"
                  onChange={(event) => updateCall(index, { result: event.target.value })}
                />
                <Button
                  variant="ghost"
                  size="sm"
                  aria-label="Remove call"
                  onClick={() => setCalls((current) => current.filter((_, i) => i !== index))}
                  icon={<Trash2 className="size-3.5" />}
                >
                  {null}
                </Button>
              </div>
            ))}
          </div>
          <p className="text-[11.5px] text-subtle">
            Argument and result checks are forgiving: expected arguments must be present on the actual call, and the
            expected result must appear in the actual result. Order is not scored.
          </p>
        </div>

        {error ? <p className="text-[12.5px] text-warning">{error}</p> : null}
      </div>
    </Dialog>
  )
}

export type RunSurface = 'ragas' | 'agent' | 'ab'

/**
 * One dialog for the three run surfaces — the surface decides which controls
 * appear, and every surface posts the same `POST /v1/evals/runs` payload.
 */
export function NewRunDialog({
  open,
  surface,
  datasets,
  initialDatasetId,
  knowledgeBases,
  agents,
  onOpenChange,
  onStarted,
}: {
  open: boolean
  surface: RunSurface
  datasets: EvalDataset[]
  initialDatasetId?: string
  knowledgeBases: KnowledgeBase[]
  agents: { agentId: string; name: string }[]
  onOpenChange: (open: boolean) => void
  onStarted: (run: EvalRun) => void
}) {
  const api = useApiClient()
  const [datasetId, setDatasetId] = useState(initialDatasetId ?? '')
  const [selected, setSelected] = useState<string[]>([])
  const [agentId, setAgentId] = useState('')
  const [mode, setMode] = useState<EvalRunMode>('rag')
  const [rerank, setRerank] = useState(false)
  const [modelA, setModelA] = useState<string>(EVAL_MODELS[0].id)
  const [modelB, setModelB] = useState<string>(EVAL_MODELS[1].id)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  function toggle(name: string) {
    setSelected((current) =>
      current.includes(name) ? current.filter((entry) => entry !== name) : [...current, name],
    )
  }

  async function submit() {
    if (!datasetId) {
      setError('Select a dataset.')
      return
    }
    if (surface === 'agent') {
      if (!agentId) {
        setError('Select an agent.')
        return
      }
    } else if (selected.length === 0) {
      setError('Select at least one knowledge base.')
      return
    }
    if (surface === 'ab' && modelA === modelB) {
      setError('Pick two different models.')
      return
    }

    const config: Record<string, unknown> =
      surface === 'agent'
        ? { task: 'agent', mode: 'code', agentId }
        : surface === 'ab'
          ? { task: 'rag', mode: 'ab', models: [modelA, modelB], rerank }
          : { task: 'rag', mode, rerank }

    setBusy(true)
    setError('')
    try {
      const response = await api.post<{ run: EvalRun }>('/v1/evals/runs', {
        datasetId,
        knowledgeBaseNames: surface === 'agent' ? [] : selected,
        config,
      })
      onStarted(response.run)
      onOpenChange(false)
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  const dataset = datasets.find((entry) => entry.datasetId === datasetId)
  const title =
    surface === 'agent'
      ? 'New agent test'
      : surface === 'ab'
        ? 'New A/B test'
        : 'New RAGAS evaluation'
  const description =
    surface === 'agent'
      ? 'Run the agent on every question in the dataset and score its tool calls (name, arguments, result) and answer with code — no LLM judge.'
      : surface === 'ab'
        ? 'Retrieve once per question, answer with both models, and score each answer with RAGAS so the report can compare them on identical context.'
        : 'Retrieve with the real knowledge search, generate an answer, and score both sides with RAGAS.'

  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      size="lg"
      title={`${title}${dataset ? ` · ${dataset.name}` : ''}`}
      description={description}
      footer={
        <>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button onClick={submit} disabled={busy} icon={busy ? <Spinner size="xs" /> : null}>
            Start run
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <label className="block space-y-1">
          <span className="text-[11px] font-semibold text-muted">Dataset</span>
          <SimpleSelect
            value={datasetId}
            onValueChange={setDatasetId}
            placeholder="Select a dataset…"
            options={[
              { value: '', label: 'Select a dataset…' },
              ...datasets.map((entry) => ({
                value: entry.datasetId,
                label:
                  typeof entry.caseCount === 'number'
                    ? `${entry.name} · ${entry.caseCount} cases`
                    : entry.name,
              })),
            ]}
          />
        </label>

        {surface === 'agent' ? (
          <label className="block space-y-1">
            <span className="text-[11px] font-semibold text-muted">Agent</span>
            <SimpleSelect
              value={agentId}
              onValueChange={setAgentId}
              placeholder="Select an agent…"
              options={[
                { value: '', label: 'Select an agent…' },
                ...agents.map((agent) => ({
                  value: agent.agentId,
                  label: agent.name,
                })),
              ]}
            />
            {agents.length === 0 ? (
              <span className="text-[12px] text-warning">No agents yet.</span>
            ) : (
              <span className="text-[11.5px] text-subtle">
                Only questions carrying expected tool calls produce tool metrics; expected answers add answer
                correctness.
              </span>
            )}
          </label>
        ) : (
          <>
            <div className="space-y-2">
              <span className="text-[11px] font-semibold text-muted">Knowledge bases</span>
              {knowledgeBases.length === 0 ? (
                <p className="text-[12.5px] text-warning">No knowledge bases yet.</p>
              ) : (
                <div className="flex flex-wrap gap-2">
                  {knowledgeBases.map((kb) => {
                    const active = selected.includes(kb.name)
                    return (
                      <button
                        key={kb.name}
                        type="button"
                        onClick={() => toggle(kb.name)}
                        className={`rounded-md border px-2.5 py-1.5 text-[12.5px] transition-colors ${
                          active
                            ? 'border-accent/50 bg-accent/10 text-accent'
                            : 'border-border-strong bg-canvas text-muted hover:text-foreground'
                        }`}
                      >
                        {kb.name}
                      </button>
                    )
                  })}
                </div>
              )}
            </div>

            {surface === 'ab' ? (
              <div className="grid gap-3 sm:grid-cols-2">
                <label className="space-y-1">
                  <span className="text-[11px] font-semibold text-muted">Model A</span>
                  <SimpleSelect
                    value={modelA}
                    onValueChange={setModelA}
                    options={EVAL_MODELS.map((model) => ({ value: model.id, label: model.label }))}
                  />
                </label>
                <label className="space-y-1">
                  <span className="text-[11px] font-semibold text-muted">Model B</span>
                  <SimpleSelect
                    value={modelB}
                    onValueChange={setModelB}
                    options={EVAL_MODELS.map((model) => ({ value: model.id, label: model.label }))}
                  />
                </label>
              </div>
            ) : (
              <label className="block space-y-1">
                <span className="text-[11px] font-semibold text-muted">Mode</span>
                <SimpleSelect
                  value={mode}
                  onValueChange={(value) => setMode(value as EvalRunMode)}
                  options={[
                    { value: 'rag', label: 'RAGAS · retriever + generator' },
                    { value: 'retrieval', label: 'RAGAS · retriever only' },
                  ]}
                />
              </label>
            )}

            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={rerank}
                onChange={(event) => setRerank(event.target.checked)}
              />
              <span className="text-[13px] text-foreground">Rerank results before scoring</span>
            </label>
          </>
        )}

        {surface === 'ragas' ? (
          <div className="rounded-md border border-border bg-canvas/40 p-3 text-[11.5px] text-muted">
            <p className="mb-1 text-[11px] font-semibold text-muted">Scored by RAGAS</p>
            <p>
              Retriever: {RAGAS_RETRIEVER_METRICS.map(metricLabel).join(', ')} (needs an expected answer)
            </p>
            <p>Generator: {RAGAS_GENERATOR_METRICS.map(metricLabel).join(', ')}</p>
          </div>
        ) : null}

        {error ? <p className="text-[12.5px] text-warning">{error}</p> : null}
      </div>
    </Dialog>
  )
}
