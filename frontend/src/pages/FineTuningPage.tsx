import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  ArrowLeftRight,
  Brain,
  Flame,
  FlaskConical,
  Loader2,
  Power,
  Snowflake,
  Sparkles,
  Trash2,
  Upload,
} from 'lucide-react'
import { toast } from 'sonner'
import { Badge } from '../components/ui/Badge'
import { Button } from '../components/ui/Button'
import { Card } from '../components/ui/Card'
import { ConfirmDialog } from '../components/ui/ConfirmDialog'
import { Dialog } from '../components/ui/Dialog'
import { PageHeader } from '../components/ui/PageHeader'
import { PageShell } from '../components/ui/PageShell'
import { SimpleSelect } from '../components/ui/SimpleSelect'
import { Skeleton } from '../components/ui/Skeleton'
import { useApiClient, type ApiClient } from '../lib/api'
import { uploadToPresignedUrl, formatRelative } from '../lib/knowledgeBases'
import { invalidateQuery } from '../lib/query'
import {
  ACTIVE_TUNE_STATUSES,
  createTune,
  deleteTune,
  estimateTune,
  fetchTuneJobs,
  fetchTuningOverview,
  formatBytes,
  formatDuration,
  presignTuneDataset,
  TUNE_STAGES,
  stageIndex,
  tuneStatusVariant,
  warmFamily,
  warmRemainingSeconds,
  type Tune,
  type TuneEstimate,
  type TuningOverview,
  type WarmState,
} from '../lib/fineTuning'

const MAX_UPLOAD_BYTES = 10 * 1024 * 1024
const ACCEPTED = '.pdf,.docx,.txt,.md,.jsonl'

function errorMessage(error: unknown): string {
  return error instanceof Error && error.message
    ? error.message
    : 'Something went wrong. Please try again.'
}

function PageSkeleton() {
  return (
    <PageShell>
      <div className="mb-5 space-y-2">
        <Skeleton className="h-6 w-44" />
        <Skeleton className="h-4 w-[28rem] max-w-full" />
      </div>
      <div className="grid gap-3 lg:grid-cols-[2fr_1fr]">
        <Skeleton className="h-64 w-full rounded-lg" />
        <Skeleton className="h-64 w-full rounded-lg" />
      </div>
    </PageShell>
  )
}

export function FineTuningPage() {
  const api = useApiClient()
  const navigate = useNavigate()
  const [overview, setOverview] = useState<TuningOverview | null>(null)
  const [jobs, setJobs] = useState<Tune[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [createOpen, setCreateOpen] = useState(false)
  const [deleting, setDeleting] = useState<Tune | null>(null)
  const [busyFamily, setBusyFamily] = useState<string | null>(null)

  const load = useCallback(async () => {
    try {
      const [next, list] = await Promise.all([
        fetchTuningOverview(api),
        fetchTuneJobs(api),
      ])
      setOverview(next)
      setJobs(list.jobs)
      setError(null)
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setLoading(false)
    }
  }, [api])

  useEffect(() => {
    void load()
  }, [load])

  // Tuned models only appear in the pickers while their family is warm, so the
  // countdown has to keep ticking without a network call.
  const [, forceTick] = useState(0)
  const hasWarm = useMemo(
    () => Object.values(overview?.warm ?? {}).some((warm) => warm.warm),
    [overview],
  )
  useEffect(() => {
    if (!hasWarm) return
    const timer = window.setInterval(() => forceTick((n) => n + 1), 1000)
    return () => window.clearInterval(timer)
  }, [hasWarm])

  const refresh = useCallback(async () => {
    await invalidateQuery('fine-tuning')
    await load()
  }, [load])

  const onWarm = async (family: string, action: 'warm' | 'extend' | 'cool') => {
    setBusyFamily(family)
    try {
      await warmFamily(api, family, action)
      await refresh()
      if (action === 'warm') toast.success('Warming up — about 1–2 minutes')
      if (action === 'cool') toast.success('Cooling down — billing stops')
    } catch (err) {
      toast.error(errorMessage(err))
    } finally {
      setBusyFamily(null)
    }
  }

  if (loading) return <PageSkeleton />
  if (error || !overview) {
    return (
      <PageShell>
        <PageHeader title="Fine-tuning" description="Train a private LoRA adapter on your own material." />
        <Card>
          <div className="space-y-3 p-5">
            <p className="text-sm text-warning">{error ?? 'Could not load fine-tuning.'}</p>
            <Button variant="outline" onClick={() => void load()}>
              Retry
            </Button>
          </div>
        </Card>
      </PageShell>
    )
  }

  const { limits, usage, bases, warm } = overview
  const baseById = new Map(bases.map((base) => [base.id, base]))
  const readyCount = jobs.filter((job) => job.status === 'ready').length

  return (
    <PageShell>
      <PageHeader
        title="Fine-tuning"
        description="Train a private LoRA adapter that speaks in your format and voice. It learns behaviour, not facts — attach a knowledge base for those. Models are cold by default and warm on demand."
        badge="Preview"
        badgeVariant="info"
        secondaryAction={{
          label: 'Compare answers',
          icon: <ArrowLeftRight className="h-4 w-4" />,
          onClick: () => navigate('/fine-tuning/compare'),
        }}
        action={{
          label: 'New fine-tune',
          icon: <FlaskConical className="h-4 w-4" />,
          onClick: () => setCreateOpen(true),
          disabled: usage.trainingsRemaining <= 0,
        }}
      />

      <div className="mb-4 grid gap-3 md:grid-cols-3">
        <LimitCard
          label="Training runs"
          used={usage.trainingsThisMonth}
          cap={limits.maxTrainingsPerMonth}
          hint="per month"
        />
        <LimitCard
          label="Active tuned models"
          used={readyCount}
          cap={limits.maxActiveAdapters}
          hint="ready to serve"
        />
        <LimitCard
          label="Warm minutes"
          used={usage.warmMinutesThisMonth}
          cap={limits.maxWarmMinutesPerMonth}
          hint={`${formatDuration(warmRemainingSeconds(Object.values(warm)[0]))} left in this session`}
        />
      </div>

      <div className="grid gap-4 lg:grid-cols-[2fr_1fr]">
        <Card>
          <div className="border-b border-border px-4 py-3">
            <h2 className="text-sm font-semibold text-foreground">Your tuned models</h2>
            <p className="mt-0.5 text-[12px] text-muted">
              Behaviour tuning on a 3–4B base. Each run trains for a fixed
              budget, so a bigger upload buys coverage rather than time.
            </p>
          </div>
          {jobs.length === 0 ? (
            <div className="px-4 py-10 text-center">
              <Brain className="mx-auto h-8 w-8 text-muted" />
              <p className="mt-3 text-sm text-foreground">No tuned models yet</p>
              <p className="mx-auto mt-1 max-w-sm text-[13px] text-muted">
                Upload a document (up to 10 MB) and train an adapter. The first
                run is on us.
              </p>
              <Button className="mt-4" onClick={() => setCreateOpen(true)}>
                New fine-tune
              </Button>
            </div>
          ) : (
            <ul className="divide-y divide-border">
              {jobs.map((job) => (
                <JobRow
                  key={job.tuneId}
                  job={job}
                  warm={warm[job.family]}
                  busy={busyFamily === job.family}
                  onWarm={onWarm}
                  onDelete={() => setDeleting(job)}
                  baseLabel={baseById.get(job.baseId)?.label ?? job.baseId}
                />
              ))}
            </ul>
          )}
        </Card>

        <div className="space-y-4">
          <Card>
            <div className="border-b border-border px-4 py-3">
              <h2 className="text-sm font-semibold text-foreground">Serving</h2>
              <p className="mt-0.5 text-[12px] text-muted">
                One GPU per family, shared by every adapter on that base. Idle
                costs nothing.
              </p>
            </div>
            <ul className="divide-y divide-border">
              {Object.values(warm).map((state) => (
                <FamilyRow
                  key={state.family}
                  state={state}
                  busy={busyFamily === state.family}
                  onWarm={onWarm}
                />
              ))}
            </ul>
          </Card>

          <Card>
            <div className="px-4 py-3">
              <h2 className="text-sm font-semibold text-foreground">How it is priced</h2>
              <dl className="mt-2 space-y-1.5 text-[12px] text-muted">
                <div className="flex justify-between gap-3">
                  <dt>Warm GPU</dt>
                  <dd className="text-foreground">≈ $0.019 / min</dd>
                </div>
                <div className="flex justify-between gap-3">
                  <dt>Typical training run</dt>
                  <dd className="text-foreground">15–20 min · ~$0.34</dd>
                </div>
                <div className="flex justify-between gap-3">
                  <dt>At rest</dt>
                  <dd className="text-foreground">$0</dd>
                </div>
                <div className="flex justify-between gap-3">
                  <dt>Warm session</dt>
                  <dd className="text-foreground">
                    {limits.maxWarmSessionMinutes} min cap
                  </dd>
                </div>
              </dl>
            </div>
          </Card>
        </div>
      </div>

      <CreateTuneDialog
        open={createOpen}
        onOpenChange={setCreateOpen}
        api={api}
        overview={overview}
        onCreated={async () => {
          setCreateOpen(false)
          await refresh()
        }}
      />

      <ConfirmDialog
        open={deleting !== null}
        onOpenChange={(open) => !open && setDeleting(null)}
        title="Delete this tuned model?"
        description="The adapter, its dataset and its evaluation are removed. Agents using it will need a different model."
        confirmLabel="Delete"
        onConfirm={async () => {
          if (!deleting) return
          try {
            await deleteTune(api, deleting.tuneId)
            toast.success('Tuned model deleted')
            setDeleting(null)
            await refresh()
          } catch (err) {
            toast.error(errorMessage(err))
          }
        }}
      />
    </PageShell>
  )
}

function LimitCard({
  label,
  used,
  cap,
  hint,
}: {
  label: string
  used: number
  cap: number
  hint: string
}) {
  const pct = cap > 0 ? Math.min(100, Math.round((used / cap) * 100)) : 0
  return (
    <Card>
      <div className="p-4">
        <div className="flex items-baseline justify-between gap-2">
          <p className="text-[12px] text-muted">{label}</p>
          <p className="text-sm font-semibold text-foreground">
            {used}
            <span className="text-muted"> / {cap}</span>
          </p>
        </div>
        <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-raised">
          <div
            className="h-full rounded-full bg-accent transition-all"
            style={{ width: `${pct}%` }}
          />
        </div>
        <p className="mt-1.5 text-[11px] text-muted">{hint}</p>
      </div>
    </Card>
  )
}

function JobRow({
  job,
  warm,
  busy,
  baseLabel,
  onWarm,
  onDelete,
}: {
  job: Tune
  warm: WarmState | undefined
  busy: boolean
  baseLabel: string
  onWarm: (family: string, action: 'warm' | 'extend' | 'cool') => void
  onDelete: () => void
}) {
  const active = ACTIVE_TUNE_STATUSES.includes(job.status)
  const isWarm = Boolean(warm?.warm)
  const remaining = warmRemainingSeconds(warm)
  return (
    <li className="flex flex-wrap items-center gap-3 px-4 py-3">
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2">
          <p className="truncate text-sm font-medium text-foreground">{job.name}</p>
          <Badge variant={tuneStatusVariant(job.status)} dot>
            {job.status}
          </Badge>
        </div>
        <p className="mt-0.5 truncate text-[12px] text-muted">
          {baseLabel} · {job.preset} · {formatBytes(job.dataset?.bytes)} ·{' '}
          {job.createdAt ? formatRelative(job.createdAt) : '—'}
        </p>
      </div>

      {job.status === 'ready' ? (
        isWarm ? (
          <div className="flex items-center gap-2">
            <Badge variant="success" dot>
              Warm · {formatDuration(remaining)}
            </Badge>
            <Button
              size="sm"
              variant="ghost"
              icon={<Power className="h-3.5 w-3.5" />}
              disabled={busy}
              onClick={() => onWarm(job.family, 'cool')}
            >
              Cool
            </Button>
          </div>
        ) : (
          <Button
            size="sm"
            variant="outline"
            icon={busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Flame className="h-3.5 w-3.5" />}
            disabled={busy}
            onClick={() => onWarm(job.family, 'warm')}
          >
            Warm up
          </Button>
        )
      ) : active ? (
        <div className="w-full sm:w-56">
          <p className="flex items-center gap-1.5 text-[11px] text-muted">
            <Loader2 className="h-3 w-3 animate-spin" />
            {job.stage ?? job.status} · step {Math.min(stageIndex(job.status) + 1, TUNE_STAGES.length)} of{' '}
            {TUNE_STAGES.length}
          </p>
          <div className="mt-1.5 flex gap-1">
            {TUNE_STAGES.map((stage, index) => {
              const state = index < stageIndex(job.status) ? 'done' : index === stageIndex(job.status) ? 'active' : 'todo'
              return (
                <span
                  key={stage}
                  title={stage}
                  className={`h-1 flex-1 rounded-full ${
                    state === 'done'
                      ? 'bg-success'
                      : state === 'active'
                        ? 'animate-pulse bg-accent'
                        : 'bg-raised'
                  }`}
                />
              )
            })}
          </div>
        </div>
      ) : null}

      <Button
        size="sm"
        variant="ghost"
        aria-label={`Delete ${job.name}`}
        onClick={onDelete}
      >
        <Trash2 className="h-3.5 w-3.5" />
      </Button>
    </li>
  )
}

function FamilyRow({
  state,
  busy,
  onWarm,
}: {
  state: WarmState
  busy: boolean
  onWarm: (family: string, action: 'warm' | 'extend' | 'cool') => void
}) {
  const remaining = warmRemainingSeconds(state)
  return (
    <li className="flex items-center gap-3 px-4 py-2.5">
      <div className="min-w-0 flex-1">
        <p className="text-[13px] font-medium capitalize text-foreground">{state.family}</p>
        <p className="text-[11px] text-muted">
          {state.warm
            ? `${state.copies} copy · cools in ${formatDuration(remaining)}`
            : 'asleep · $0/h'}
        </p>
      </div>
      {state.warm ? (
        <div className="flex items-center gap-1">
          <Button
            size="sm"
            variant="ghost"
            disabled={busy}
            onClick={() => onWarm(state.family, 'extend')}
          >
            Extend
          </Button>
          <Button
            size="sm"
            variant="ghost"
            icon={<Snowflake className="h-3.5 w-3.5" />}
            disabled={busy}
            onClick={() => onWarm(state.family, 'cool')}
          >
            Cool
          </Button>
        </div>
      ) : (
        <Button
          size="sm"
          variant="outline"
          icon={busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Flame className="h-3.5 w-3.5" />}
          disabled={busy}
          onClick={() => onWarm(state.family, 'warm')}
        >
          Warm
        </Button>
      )}
    </li>
  )
}

function CreateTuneDialog({
  open,
  onOpenChange,
  api,
  overview,
  onCreated,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  api: ApiClient
  overview: TuningOverview
  onCreated: () => Promise<void>
}) {
  const { bases, presets, limits, usage } = overview
  const [name, setName] = useState('')
  const [baseId, setBaseId] = useState(bases[0]?.id ?? '')
  const [preset, setPreset] = useState(
    presets.find((item) => item.default)?.id ?? presets[0]?.id ?? 'standard',
  )
  const [epochs, setEpochs] = useState(1)
  const [file, setFile] = useState<File | null>(null)
  const [estimate, setEstimate] = useState<TuneEstimate | null>(null)
  const [estimating, setEstimating] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const inputRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    if (!open) {
      setFile(null)
      setEstimate(null)
      setName('')
      setError(null)
      setEpochs(1)
    }
  }, [open])

  useEffect(() => {
    if (!open || !file) return
    let cancelled = false
    setEstimating(true)
    estimateTune(api, { baseId, preset, sizeBytes: file.size, epochs })
      .then((next) => {
        if (!cancelled) setEstimate(next)
      })
      .catch((err) => {
        if (!cancelled) setError(errorMessage(err))
      })
      .finally(() => {
        if (!cancelled) setEstimating(false)
      })
    return () => {
      cancelled = true
    }
  }, [api, baseId, epochs, file, open, preset])

  const tooBig = Boolean(file && file.size > Math.min(limits.maxUploadBytes, MAX_UPLOAD_BYTES))
  const canSubmit =
    Boolean(file) && !tooBig && !submitting && usage.trainingsRemaining > 0 && Boolean(baseId)

  const submit = async () => {
    if (!file || !canSubmit) return
    setSubmitting(true)
    setError(null)
    try {
      const presign = await presignTuneDataset(api, {
        fileName: file.name,
        contentType: file.type || 'application/octet-stream',
        sizeBytes: file.size,
      })
      await uploadToPresignedUrl(presign.uploadUrl, file, presign.contentType)
      await createTune(api, {
        name: name.trim() || file.name.replace(/\.[^.]+$/, ''),
        baseId,
        preset,
        epochs,
        key: presign.key,
        fileName: file.name,
        sizeBytes: file.size,
      })
      toast.success('Queued — training starts shortly')
      await onCreated()
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title="New fine-tune"
      description="One document, one adapter. The run is a fixed budget — you see the time and cost before it starts."
      icon={<Sparkles className="h-4 w-4" />}
      footer={
        <div className="flex items-center justify-between gap-3">
          <p className="text-[12px] text-muted">
            {usage.trainingsRemaining} of {limits.maxTrainingsPerMonth} runs left this month
          </p>
          <div className="flex items-center gap-2">
            <Button variant="ghost" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button onClick={() => void submit()} disabled={!canSubmit}>
              {submitting ? (
                <>
                  <Loader2 className="h-4 w-4 animate-spin" /> Uploading…
                </>
              ) : (
                'Start training'
              )}
            </Button>
          </div>
        </div>
      }
    >
      <div className="space-y-4">
        <label className="block">
          <span className="text-[12px] font-medium text-foreground">Name</span>
          <input
            value={name}
            onChange={(event) => setName(event.target.value)}
            placeholder="Support voice"
            className="mt-1 h-9 w-full rounded-md border border-border bg-surface px-3 text-sm text-foreground outline-none focus:border-accent"
          />
        </label>

        <div className="grid gap-3 sm:grid-cols-2">
          <label className="block">
            <span className="text-[12px] font-medium text-foreground">Base model</span>
            <div className="mt-1">
              <SimpleSelect
                value={baseId}
                onValueChange={setBaseId}
                options={bases.map((base) => ({
                  value: base.id,
                  label: base.label,
                  hint: `${base.tier} · ${base.licence}`,
                }))}
              />
            </div>
          </label>
          <label className="block">
            <span className="text-[12px] font-medium text-foreground">Budget</span>
            <div className="mt-1">
              <SimpleSelect
                value={preset}
                onValueChange={setPreset}
                options={presets.map((item) => ({
                  value: item.id,
                  label: item.label,
                  hint: `${Math.round(item.tokens / 1000)}k tokens`,
                }))}
              />
            </div>
          </label>
        </div>

        <button
          type="button"
          onClick={() => inputRef.current?.click()}
          className="flex w-full flex-col items-center justify-center gap-1.5 rounded-lg border border-dashed border-border-strong bg-raised/40 px-4 py-6 text-center transition-colors hover:border-accent/50"
        >
          <Upload className="h-5 w-5 text-muted" />
          <span className="text-[13px] text-foreground">
            {file ? file.name : 'Choose a document'}
          </span>
          <span className="text-[11px] text-muted">
            PDF, DOCX, TXT, MD or JSONL · up to 10 MB
          </span>
        </button>
        <input
          ref={inputRef}
          type="file"
          accept={ACCEPTED}
          className="hidden"
          onChange={(event) => setFile(event.target.files?.[0] ?? null)}
        />

        <p className="text-[11.5px] text-muted">
          Not sure where to start?{' '}
          <a
            href="/fine-tuning-sample.md"
            download="kestrel-and-clover-playbook.md"
            className="font-medium text-accent underline-offset-2 hover:underline"
          >
            Download a sample training document
          </a>{' '}
          — a 100 KB house-voice playbook built to test your first fine-tune.
        </p>

        {tooBig ? (
          <p className="text-[12px] text-warning">
            That file is larger than 10 MB. Split it, or use the part that
            carries the behaviour you want to teach.
          </p>
        ) : null}

        <div className="rounded-lg border border-border bg-raised/40 p-3">
          {estimating ? (
            <p className="flex items-center gap-2 text-[12px] text-muted">
              <Loader2 className="h-3.5 w-3.5 animate-spin" /> Estimating…
            </p>
          ) : estimate ? (
            <dl className="grid grid-cols-3 gap-2 text-center">
              <div>
                <dt className="text-[11px] text-muted">Time</dt>
                <dd className="text-sm font-semibold text-foreground">
                  ≈ {Math.round(estimate.minutes)} min
                </dd>
              </div>
              <div>
                <dt className="text-[11px] text-muted">Cost</dt>
                <dd className="text-sm font-semibold text-foreground">
                  {estimate.credits} credits
                </dd>
              </div>
              <div>
                <dt className="text-[11px] text-muted">Steps</dt>
                <dd className="text-sm font-semibold text-foreground">
                  {estimate.steps}
                </dd>
              </div>
            </dl>
          ) : (
            <p className="text-[12px] text-muted">
              Pick a document to see the time and cost.
            </p>
          )}
        </div>

        <p className="text-[11px] leading-relaxed text-muted">
          Fine-tuning teaches format, tone and vocabulary — not facts. We also
          index this document into your knowledge bases so answers can cite it.
        </p>

        {error ? <p className="text-[12px] text-warning">{error}</p> : null}
      </div>
    </Dialog>
  )
}
