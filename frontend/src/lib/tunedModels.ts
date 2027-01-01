import { useCallback, useMemo } from 'react'
import { useApiClient } from './api'
import { usePageQuery } from '../hooks/usePageQuery'
import { fetchTuningOverview, warmFamily, type TuningOverview } from './fineTuning'

/**
 * The caller's tuned models, shaped for a model picker.
 *
 * A tuned model is only offered once its **base family is warm**: an adapter
 * inference component borrows its base's compute, so with zero copies it cannot
 * answer at all. Warmth is per family and shared, so one warm-up unlocks every
 * tune on that base.
 *
 * The same `fine-tuning` query key is used by the Fine-tuning page, so opening a
 * picker reuses whatever that page already fetched instead of refetching.
 */

export type TunedModelOption = {
  id: string
  label: string
  family: string
  baseId: string
  warm: boolean
}

export type TunedModels = {
  models: TunedModelOption[]
  warmModels: TunedModelOption[]
  coldModels: TunedModelOption[]
  coldFamilies: string[]
  loading: boolean
  warmUp: (family: string) => Promise<void>
  refresh: () => void
}

export function useTunedModels(): TunedModels {
  const api = useApiClient()
  const { data, refetch } = usePageQuery<TuningOverview>('fine-tuning', () =>
    fetchTuningOverview(api),
  )

  const models = useMemo<TunedModelOption[]>(() => {
    if (!data) return []
    return (data.jobs ?? [])
      .filter((job) => job.status === 'ready')
      .map((job) => ({
        id: `tuned:${job.tuneId}`,
        label: job.name,
        family: job.family,
        baseId: job.baseId,
        warm: Boolean(data.warm?.[job.family]?.warm),
      }))
  }, [data])

  const warmModels = useMemo(() => models.filter((model) => model.warm), [models])
  const coldModels = useMemo(() => models.filter((model) => !model.warm), [models])
  // One warm-up unlocks every tune on that base, so offer the families.
  const coldFamilies = useMemo(
    () => Array.from(new Set(coldModels.map((model) => model.family))),
    [coldModels],
  )

  const warmUp = useCallback(
    async (family: string) => {
      await warmFamily(api, family, 'warm')
      refetch()
    },
    [api, refetch],
  )

  return {
    models,
    warmModels,
    coldModels,
    coldFamilies,
    loading: data === undefined,
    warmUp,
    refresh: refetch,
  }
}

/** `tuned:tune_abc` -> the tune id, or `null` for a platform/Vault model. */
export function tunedIdOf(modelId: string | null | undefined): string | null {
  const raw = String(modelId ?? '').trim()
  return raw.toLowerCase().startsWith('tuned:') ? raw.slice(6).trim() : null
}
