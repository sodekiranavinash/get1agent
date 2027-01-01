import { useEffect, useMemo, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import {
  ArrowLeftRight,
  ArrowLeft,
  Bot,
  FlaskConical,
  Flame,
  Loader2,
  Snowflake,
  Sparkles,
} from 'lucide-react'
import { Badge } from '../components/ui/Badge'
import { Button } from '../components/ui/Button'
import { Card } from '../components/ui/Card'
import { PageHeader } from '../components/ui/PageHeader'
import { PageShell } from '../components/ui/PageShell'
import { SimpleSelect } from '../components/ui/SimpleSelect'
import { Skeleton } from '../components/ui/Skeleton'
import { usePageQuery } from '../hooks/usePageQuery'
import { useApiClient } from '../lib/api'
import {
  compareTuned,
  fetchTuningOverview,
  formatDuration,
  warmFamily,
  warmRemainingSeconds,
  type TuneCompareResult,
  type TuningOverview,
  type WarmState,
} from '../lib/fineTuning'
import { invalidateQuery } from '../lib/query'

function errorMessage(error: unknown): string {
  return error instanceof Error && error.message
    ? error.message
    : 'Something went wrong. Please try again.'
}

function CompareSkeleton() {
  return (
    <PageShell>
      <div className="mb-5 space-y-2">
        <Skeleton className="h-6 w-64" />
        <Skeleton className="h-4 w-[32rem] max-w-full" />
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <Skeleton className="h-72 w-full rounded-lg" />
        <Skeleton className="h-72 w-full rounded-lg" />
      </div>
    </PageShell>
  )
}

function WarmBanner({
  state,
  family,
  label,
  busy,
  onWarm,
  onCool,
}: {
  state?: WarmState
  family: string
  label: string
  busy: boolean
  onWarm: () => void
  onCool: () => void
}) {
  const warm = Boolean(state?.warm)
  const remaining = warmRemainingSeconds(state)
  return (
    <Card>
      <div className="flex flex-wrap items-center gap-3 px-4 py-3">
        <span
          className={`flex size-8 shrink-0 items-center justify-center rounded-lg ${
            warm ? 'bg-success-soft text-success' : 'bg-raised text-subtle'
          }`}
        >
          {warm ? <Sparkles className="size-4" /> : <Snowflake className="size-4" />}
        </span>
        <div className="min-w-0 flex-1">
          <p className="text-[13px] font-medium text-foreground">
            {label}
            <span className="ml-1.5 text-[11.5px] font-normal capitalize text-muted">
              · {family} family
            </span>
          </p>
          <p className="mt-0.5 text-[11.5px] text-muted">
            {warm
              ? `GPU warm · ${formatDuration(remaining)} left · first question after warming can take 1–2 min to start`
              : 'GPU asleep · $0/h. Warm it up before comparing answers.'}
          </p>
        </div>
        {warm ? (
          <Button
            size="sm"
            variant="ghost"
            icon={<Snowflake className="h-3.5 w-3.5" />}
            disabled={busy}
            onClick={onCool}
          >
            Cool
          </Button>
        ) : (
          <Button
            size="sm"
            variant="outline"
            icon={busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Flame className="h-3.5 w-3.5" />}
            disabled={busy}
            onClick={onWarm}
          >
            Warm up
          </Button>
        )}
      </div>
    </Card>
  )
}

function AnswerCard({
  title,
  subtitle,
  badge,
  side,
  variant,
}: {
  title: string
  subtitle: string
  badge: string
  side: TuneCompareResult['base']
  variant: 'base' | 'tuned'
}) {
  const tokens = side.usage?.totalTokens
  return (
    <Card className={variant === 'tuned' ? 'ring-1 ring-accent/25' : undefined}>
      <div className="flex items-start gap-3 border-b border-border px-4 py-3">
        <span
          className={`mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-lg ${
            variant === 'tuned'
              ? 'bg-accent-soft text-accent'
              : 'bg-raised text-muted'
          }`}
        >
          {variant === 'tuned' ? (
            <Sparkles className="size-4" />
          ) : (
            <Bot className="size-4" />
          )}
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="truncate text-[13px] font-semibold text-foreground">{title}</h2>
            <Badge variant={variant === 'tuned' ? 'accent' : 'default'}>{badge}</Badge>
          </div>
          <p className="mt-0.5 truncate text-[11.5px] text-muted">{subtitle}</p>
        </div>
      </div>
      <div className="px-4 py-3.5">
        <p className="whitespace-pre-wrap text-[13px] leading-relaxed text-foreground">
          {side.answer || 'No answer returned.'}
        </p>
      </div>
      <div className="flex items-center gap-3 border-t border-border px-4 py-2 text-[11px] text-subtle">
        <span>{side.latencyMs} ms</span>
        {tokens ? <span>{tokens.toLocaleString()} tokens</span> : null}
      </div>
    </Card>
  )
}

export function FineTuningComparePage() {
  const api = useApiClient()
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const { data: overview, isPending, refetch } = usePageQuery<TuningOverview>('fine-tuning', () =>
    fetchTuningOverview(api),
  )
  const [tuneId, setTuneId] = useState('')
  const [question, setQuestion] = useState('')
  const [busyWarm, setBusyWarm] = useState(false)
  const [comparing, setComparing] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [result, setResult] = useState<TuneCompareResult | null>(null)
  const [, tick] = useState(0)

  const readyJobs = useMemo(
    () => (overview?.jobs ?? []).filter((job) => job.status === 'ready'),
    [overview],
  )

  useEffect(() => {
    if (isPending) return
    const requested = params.get('tune') ?? ''
    if (requested && readyJobs.some((job) => job.tuneId === requested)) {
      setTuneId(requested)
      return
    }
    if (!tuneId || !readyJobs.some((job) => job.tuneId === tuneId)) {
      setTuneId(readyJobs[0]?.tuneId ?? '')
    }
  }, [isPending, params, readyJobs, tuneId])

  const anyWarm = useMemo(
    () => Object.values(overview?.warm ?? {}).some((state) => state.warm),
    [overview],
  )
  useEffect(() => {
    if (!anyWarm) return
    const timer = window.setInterval(() => tick((n) => n + 1), 1000)
    return () => window.clearInterval(timer)
  }, [anyWarm])

  const selected = readyJobs.find((job) => job.tuneId === tuneId) ?? null
  const base = selected
    ? overview?.bases.find((entry) => entry.id === selected.baseId)
    : undefined
  const warm = selected ? overview?.warm[selected.family] : undefined
  const baseLabel = base?.label ?? selected?.baseId ?? ''
  const family = selected?.family ?? ''

  const refresh = async () => {
    await invalidateQuery('fine-tuning')
    await refetch()
  }

  const onWarm = async (action: 'warm' | 'cool') => {
    if (!family) return
    setBusyWarm(true)
    setError(null)
    try {
      await warmFamily(api, family, action)
      await refresh()
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusyWarm(false)
    }
  }

  const onCompare = async () => {
    if (!selected || !question.trim()) return
    setComparing(true)
    setError(null)
    setResult(null)
    try {
      const next = await compareTuned(api, {
        tuneId: selected.tuneId,
        question: question.trim(),
      })
      setResult(next)
      await refresh()
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setComparing(false)
    }
  }

  if (isPending) return <CompareSkeleton />

  if (!overview) {
    return (
      <PageShell>
        <PageHeader
          title="Compare tuned vs base"
          description="Ask one question to your tuned adapter and the untouched base model side by side."
        />
        <Card className="p-5 text-sm text-muted">Could not load fine-tuning data.</Card>
      </PageShell>
    )
  }

  return (
    <PageShell>
      <PageHeader
        title="Compare tuned vs base"
        description="Ask the same question to your trained adapter and the untouched base model. Both run on the same GPU endpoint with identical decoding settings, so the difference you see is your fine-tune."
        badge="Fine-tuning"
        badgeVariant="info"
        secondaryAction={{
          label: 'Fine-tuning',
          icon: <ArrowLeft className="size-4" />,
          onClick: () => navigate('/fine-tuning'),
        }}
      />

      {readyJobs.length === 0 ? (
        <Card>
          <div className="px-4 py-12 text-center">
            <FlaskConical className="mx-auto size-8 text-muted" />
            <p className="mt-3 text-sm font-medium text-foreground">
              No trained models yet
            </p>
            <p className="mx-auto mt-1 max-w-md text-[13px] text-muted">
              Train a LoRA adapter first, then come back here to ask the same
              question to the base model and your tuned adapter side by side.
            </p>
            <Link to="/fine-tuning" className="mt-4 inline-flex">
              <Button icon={<FlaskConical className="size-4" />}>Go to Fine-tuning</Button>
            </Link>
          </div>
        </Card>
      ) : (
        <div className="space-y-4">
          <Card>
            <div className="grid gap-4 p-4 lg:grid-cols-[1fr_1.1fr]">
              <div>
                <label className="block">
                  <span className="text-[12px] font-medium text-foreground">
                    Tuned model
                  </span>
                  <div className="mt-1">
                    <SimpleSelect
                      value={tuneId}
                      onValueChange={(value) => {
                        setTuneId(value)
                        setResult(null)
                        setError(null)
                      }}
                      options={readyJobs.map((job) => ({
                        value: job.tuneId,
                        label: job.name,
                        hint: job.family,
                      }))}
                    />
                  </div>
                </label>
                {selected ? (
                  <p className="mt-2 text-[11.5px] leading-relaxed text-muted">
                    Comparing <span className="font-medium text-foreground">{selected.name}</span>{' '}
                    against <span className="font-medium text-foreground">{baseLabel}</span>{' '}
                    ({base?.modelId ?? selected.baseId}) without the adapter.
                  </p>
                ) : null}
              </div>
              <label className="block">
                <span className="text-[12px] font-medium text-foreground">
                  Your question
                </span>
                <textarea
                  value={question}
                  onChange={(event) => setQuestion(event.target.value)}
                  rows={4}
                  maxLength={4000}
                  placeholder="e.g. How do we handle a damaged delivery, and what should I tell the customer?"
                  className="mt-1 w-full resize-y rounded-md border border-border-strong bg-canvas px-2.5 py-2 text-[12.5px] leading-relaxed text-foreground outline-none placeholder:text-subtle focus-visible:border-accent/50 focus-visible:ring-2 focus-visible:ring-accent/25"
                />
              </label>
            </div>
            <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border px-4 py-3">
              <p className="text-[11.5px] text-subtle">
                Temperature 0 · same prompt · only your adapter differs.
              </p>
              <Button
                icon={
                  comparing ? (
                    <Loader2 className="size-4 animate-spin" />
                  ) : (
                    <ArrowLeftRight className="size-4" />
                  )
                }
                disabled={!selected || !question.trim() || comparing}
                onClick={() => void onCompare()}
              >
                {comparing ? 'Comparing…' : 'Compare answers'}
              </Button>
            </div>
          </Card>

          {family ? (
            <WarmBanner
              state={warm}
              family={family}
              label={baseLabel}
              busy={busyWarm}
              onWarm={() => void onWarm('warm')}
              onCool={() => void onWarm('cool')}
            />
          ) : null}

          {error ? (
            <Card className="border-warning/30 bg-warning-soft/40">
              <p className="px-4 py-3 text-[12.5px] text-warning">{error}</p>
            </Card>
          ) : null}

          {result ? (
            <>
              <div className="rounded-lg border border-border bg-canvas/40 px-4 py-2.5 text-[12px] text-muted">
                <span className="font-medium text-foreground">Question:</span>{' '}
                {result.question}
              </div>
              <div className="grid gap-4 lg:grid-cols-2">
                <AnswerCard
                  title="Base model"
                  subtitle={`${result.baseLabel} · ${result.baseModelId}`}
                  badge="Before fine-tuning"
                  side={result.base}
                  variant="base"
                />
                <AnswerCard
                  title={result.name}
                  subtitle={`${result.baseLabel} + your LoRA adapter`}
                  badge="After fine-tuning"
                  side={result.tuned}
                  variant="tuned"
                />
              </div>
            </>
          ) : null}
        </div>
      )}
    </PageShell>
  )
}
