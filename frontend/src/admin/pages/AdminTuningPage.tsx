import { useCallback, useEffect, useMemo, useState } from 'react'
import { Loader2, RotateCcw, Save, SlidersHorizontal, UserRound } from 'lucide-react'
import { toast } from 'sonner'
import { Badge } from '../../components/ui/Badge'
import { Button } from '../../components/ui/Button'
import { Card } from '../../components/ui/Card'
import { ErrorState } from '../../components/ui/ErrorState'
import { PageHeader } from '../../components/ui/PageHeader'
import { PageShell } from '../../components/ui/PageShell'
import { SimpleSelect } from '../../components/ui/SimpleSelect'
import { Skeleton } from '../../components/ui/Skeleton'
import { useApiClient } from '../../lib/api'
import { fetchAdminUsers, type AdminUser } from '../lib/adminUsers'
import {
  LIMIT_META,
  fetchTuningPlatform,
  fetchUserTuning,
  limitKeys,
  resetTuningPlatform,
  saveTuningPlatform,
  saveUserTuning,
  type TuningPlatformResponse,
  type UserTuningResponse,
} from '../lib/adminTuning'

function errorMessage(error: unknown): string {
  return error instanceof Error && error.message
    ? error.message
    : 'Something went wrong. Please try again.'
}

function toDraft(values: Record<string, number>): Record<string, string> {
  return Object.fromEntries(Object.entries(values).map(([key, value]) => [key, String(value)]))
}

export function AdminTuningPage() {
  const api = useApiClient()
  const [platform, setPlatform] = useState<TuningPlatformResponse | null>(null)
  const [draft, setDraft] = useState<Record<string, string>>({})
  const [users, setUsers] = useState<AdminUser[]>([])
  const [userId, setUserId] = useState('')
  const [user, setUser] = useState<UserTuningResponse | null>(null)
  const [userDraft, setUserDraft] = useState<Record<string, string>>({})
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const loadPlatform = useCallback(async () => {
    const next = await fetchTuningPlatform(api)
    setPlatform(next)
    setDraft(toDraft(next.limits))
  }, [api])

  useEffect(() => {
    let cancelled = false
    ;(async () => {
      try {
        const [nextPlatform, nextUsers] = await Promise.all([
          fetchTuningPlatform(api),
          fetchAdminUsers(api).catch(() => ({ users: [] as AdminUser[] })),
        ])
        if (cancelled) return
        setPlatform(nextPlatform)
        setDraft(toDraft(nextPlatform.limits))
        setUsers(nextUsers.users)
        setUserId((current) => current || nextUsers.users[0]?.userId || '')
        setError(null)
      } catch (err) {
        if (!cancelled) setError(errorMessage(err))
      } finally {
        if (!cancelled) setLoading(false)
      }
    })()
    return () => {
      cancelled = true
    }
  }, [api])

  useEffect(() => {
    if (!userId) {
      setUser(null)
      return
    }
    let cancelled = false
    fetchUserTuning(api, userId)
      .then((next) => {
        if (cancelled) return
        setUser(next)
        setUserDraft(toDraft(next.overrides))
      })
      .catch((err) => {
        if (!cancelled) toast.error(errorMessage(err))
      })
    return () => {
      cancelled = true
    }
  }, [api, userId])

  const keys = useMemo(
    () => (platform ? limitKeys(platform.limits) : []),
    [platform],
  )

  const savePlatform = async () => {
    if (!platform) return
    setSaving(true)
    try {
      const changed: Record<string, number> = {}
      for (const key of keys) {
        const raw = draft[key]?.trim()
        if (!raw) continue
        const value = Number(raw)
        if (!Number.isFinite(value)) continue
        if (value !== platform.limits[key]) changed[key] = Math.trunc(value)
      }
      if (Object.keys(changed).length === 0) {
        toast.info('No changes')
        return
      }
      const next = await saveTuningPlatform(api, changed)
      setPlatform(next)
      setDraft(toDraft(next.limits))
      toast.success('Saved for all users without an override')
    } catch (err) {
      toast.error(errorMessage(err))
    } finally {
      setSaving(false)
    }
  }

  const resetPlatform = async () => {
    setSaving(true)
    try {
      const next = await resetTuningPlatform(api)
      setPlatform(next)
      setDraft(toDraft(next.limits))
      toast.success('Reset to the built-in defaults')
    } catch (err) {
      toast.error(errorMessage(err))
    } finally {
      setSaving(false)
    }
  }

  const saveUser = async () => {
    if (!user) return
    setSaving(true)
    try {
      const payload: Record<string, number | null> = {}
      for (const key of keys) {
        const raw = userDraft[key]
        if (raw === undefined) continue
        const trimmed = raw.trim()
        if (!trimmed) {
          // Empty means "clear the override" — only send it when one exists.
          if (user.overrides[key] !== undefined) payload[key] = null
          continue
        }
        const value = Number(trimmed)
        if (!Number.isFinite(value)) continue
        if (value !== user.overrides[key]) payload[key] = Math.trunc(value)
      }
      if (Object.keys(payload).length === 0) {
        toast.info('No changes')
        return
      }
      const next = await saveUserTuning(api, user.userId, payload)
      setUser(next)
      setUserDraft(toDraft(next.overrides))
      toast.success('Override saved')
    } catch (err) {
      toast.error(errorMessage(err))
    } finally {
      setSaving(false)
    }
  }

  if (loading) {
    return (
      <PageShell>
        <div className="mb-5 space-y-2">
          <Skeleton className="h-6 w-52" />
          <Skeleton className="h-4 w-96 max-w-full" />
        </div>
        <Skeleton className="h-72 w-full rounded-lg" />
      </PageShell>
    )
  }
  if (error || !platform) {
    return (
      <PageShell>
        <ErrorState
          error={new Error(error ?? 'Could not load fine-tuning limits')}
          title="Could not load fine-tuning limits"
          onRetry={() => void loadPlatform()}
        />
      </PageShell>
    )
  }

  const userOptions = users.map((item) => ({
    value: item.userId,
    label: item.fullName || item.email || item.userId,
    hint: item.email,
  }))

  return (
    <PageShell>
      <PageHeader
        title="Fine-tuning limits"
        description="Defaults for every user, plus a per-account override when someone needs more — or less. The API reads these on every request, so changes apply immediately."
        action={{ label: 'Save defaults', icon: <Save className="h-4 w-4" />, onClick: () => void savePlatform(), disabled: saving }}
        secondaryAction={{ label: 'Reset', icon: <RotateCcw className="h-4 w-4" />, onClick: () => void resetPlatform(), disabled: saving }}
      />

      <div className="space-y-4">
        <Card padding="none">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-4 py-3">
            <div>
              <h2 className="flex items-center gap-2 text-sm font-semibold text-foreground">
                <SlidersHorizontal className="h-4 w-4 text-muted" /> Platform defaults
              </h2>
              <p className="mt-0.5 text-[12px] text-muted">
                Applied to every user without an override.
                {platform.updatedAt ? ` Last changed ${platform.updatedAt}.` : ''}
              </p>
            </div>
            <Badge variant="default">{keys.length} limits</Badge>
          </div>
          <LimitGrid
            keys={keys}
            draft={draft}
            baseline={platform.limits}
            bounds={platform.bounds}
            onChange={(key, value) => setDraft((prev) => ({ ...prev, [key]: value }))}
            overridden={() => false}
          />
        </Card>

        <Card padding="none">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-4 py-3">
            <div>
              <h2 className="flex items-center gap-2 text-sm font-semibold text-foreground">
                <UserRound className="h-4 w-4 text-muted" /> Per-user override
              </h2>
              <p className="mt-0.5 text-[12px] text-muted">
                Empty a field to fall back to the platform default.
              </p>
            </div>
            <div className="w-64">
              <SimpleSelect
                value={userId}
                onValueChange={setUserId}
                options={userOptions}
                placeholder="Pick a user"
                size="sm"
              />
            </div>
          </div>

          {!user ? (
            <div className="px-4 py-8 text-center text-[13px] text-muted">
              Pick a user to see and change their limits.
            </div>
          ) : (
            <>
              <div className="grid gap-3 border-b border-border px-4 py-3 sm:grid-cols-4">
                <Stat label="Trainings" value={`${user.usage.trainingsThisMonth} / ${user.limits.maxTrainingsPerMonth}`} />
                <Stat label="Warm minutes" value={`${user.usage.warmMinutesThisMonth} / ${user.limits.maxWarmMinutesPerMonth}`} />
                <Stat label="Tuned tokens" value={`${user.usage.tunedTokensThisMonth} / ${user.limits.maxTunedTokensPerMonth}`} />
                <Stat label="Tuned models" value={String(user.jobs?.filter((job) => job.status === 'ready').length ?? 0)} />
              </div>
              <LimitGrid
                keys={keys}
                draft={userDraft}
                baseline={user.limits}
                bounds={platform.bounds}
                onChange={(key, value) => setUserDraft((prev) => ({ ...prev, [key]: value }))}
                overridden={(key) => user.overrides[key] !== undefined}
              />
              <div className="flex items-center justify-between gap-3 border-t border-border px-4 py-3">
                <p className="text-[11px] text-muted">
                  {user.limits.overrides?.length
                    ? `${user.limits.overrides.length} override(s) in force`
                    : 'No overrides — this user follows the platform defaults'}
                </p>
                <Button
                  icon={saving ? <Loader2 className="h-4 w-4 animate-spin" /> : <Save className="h-4 w-4" />}
                  onClick={() => void saveUser()}
                  disabled={saving}
                >
                  Save override
                </Button>
              </div>
            </>
          )}
        </Card>
      </div>
    </PageShell>
  )
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <p className="text-[11px] text-muted">{label}</p>
      <p className="text-sm font-semibold text-foreground">{value}</p>
    </div>
  )
}

function LimitGrid({
  keys,
  draft,
  baseline,
  bounds,
  onChange,
  overridden,
}: {
  keys: string[]
  draft: Record<string, string>
  baseline: Record<string, number>
  bounds: Record<string, { min: number; max: number | null }>
  onChange: (key: string, value: string) => void
  overridden: (key: string) => boolean
}) {
  return (
    <div className="grid gap-x-6 gap-y-3 px-4 py-4 sm:grid-cols-2 lg:grid-cols-3">
      {keys.map((key) => {
        const meta = LIMIT_META[key]
        const bound = bounds[key]
        return (
          <label key={key} className="block">
            <span className="flex items-center gap-1.5 text-[12px] font-medium text-foreground">
              {meta?.label ?? key}
              {overridden(key) ? <Badge variant="accent">custom</Badge> : null}
            </span>
            <input
              type="number"
              inputMode="numeric"
              value={draft[key] ?? ''}
              min={bound?.min}
              max={bound?.max ?? undefined}
              placeholder={String(baseline[key] ?? '')}
              onChange={(event) => onChange(key, event.target.value)}
              className="mt-1 h-8 w-full rounded-md border border-border bg-surface px-2 text-[13px] text-foreground outline-none focus:border-accent"
            />
            <span className="mt-1 block text-[11px] leading-snug text-muted">
              {meta?.hint}
              {bound ? ` (${bound.min}–${bound.max ?? '∞'})` : ''}
            </span>
          </label>
        )
      })}
    </div>
  )
}
