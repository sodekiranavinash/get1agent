import type { ApiClient } from '../../lib/api'

/**
 * Admin controls for fine-tuning limits.
 *
 * Two levers over one resolution chain
 * (`code default < platform default < per-user override`):
 *
 * - **platform defaults** apply to every user who has no override,
 * - **per-user overrides** replace a single account's value.
 *
 * The user API resolves limits on every request, so a change here applies
 * immediately — no redeploy, no restart.
 */

export type TuningLimitBounds = { min: number; max: number | null }

export type TuningLimitValues = Record<string, number>

export type TuningPlatformResponse = {
  limits: TuningLimitValues
  /** Only the values an admin has explicitly set (the rest come from code). */
  configured: TuningLimitValues
  defaults: TuningLimitValues
  bounds: Record<string, TuningLimitBounds>
  platformConcurrency: { key: string; value: number; default: number }
  presets: Record<string, { label: string; tokens: number; steps: number }>
  bases: Array<{ id: string; label: string; tier: string; licence: string; verified: boolean }>
  updatedAt: string | null
  updatedBy: string | null
}

export type TuningUsage = {
  month: string
  day: string
  trainingsThisMonth: number
  warmMinutesThisMonth: number
  tunedTokensThisMonth: number
  requestsToday: number
}

export type UserTuningResponse = {
  userId: string
  limits: TuningLimitValues & { overrides: string[] }
  overrides: TuningLimitValues
  usage: TuningUsage
  jobs?: Array<{
    tuneId: string
    name: string
    status: string
    baseId: string
    createdAt: string
  }>
  defaults?: TuningLimitValues
  bounds?: Record<string, TuningLimitBounds>
}

export async function fetchTuningPlatform(api: ApiClient): Promise<TuningPlatformResponse> {
  return api.get<TuningPlatformResponse>('/v1/admin/tuning/limits')
}

/** `limits` may hold only the keys the admin changed. */
export async function saveTuningPlatform(
  api: ApiClient,
  limits: TuningLimitValues,
): Promise<TuningPlatformResponse> {
  return api.post<TuningPlatformResponse>('/v1/admin/tuning/limits', { limits })
}

export async function resetTuningPlatform(
  api: ApiClient,
): Promise<TuningPlatformResponse> {
  return api.delete<TuningPlatformResponse>('/v1/admin/tuning/limits')
}

export async function fetchUserTuning(
  api: ApiClient,
  userId: string,
): Promise<UserTuningResponse> {
  return api.get<UserTuningResponse>(`/v1/admin/users/${userId}/tuning`)
}

/** `null` clears one override so the user falls back to the platform default. */
export async function saveUserTuning(
  api: ApiClient,
  userId: string,
  limits: Record<string, number | null>,
): Promise<UserTuningResponse> {
  return api.post<UserTuningResponse>(`/v1/admin/users/${userId}/tuning`, { limits })
}

/** Human labels and units for the limit keys (shared by both forms). */
export const LIMIT_META: Record<string, { label: string; unit?: string; hint: string }> = {
  maxTrainingsPerMonth: {
    label: 'Training runs per month',
    hint: 'How many tunes one user can start each calendar month.',
  },
  maxConcurrentTrainings: {
    label: 'Concurrent runs per user',
    hint: 'Parallel SageMaker jobs for one account.',
  },
  maxActiveAdapters: {
    label: 'Active tuned models',
    hint: 'How many adapters may be ready at once.',
  },
  maxUploadBytes: {
    label: 'Upload size',
    unit: 'bytes',
    hint: 'Largest training file accepted (10 MB = 10485760).',
  },
  maxTrainTokens: {
    label: 'Training tokens per run',
    hint: 'The budget the upload is subsampled to.',
  },
  maxTrainSteps: {
    label: 'Optimiser steps per run',
    hint: 'Hard ceiling on a run — this is what bounds wall-clock time.',
  },
  maxPairs: {
    label: 'Synthesised pairs',
    hint: 'Cap on accepted instruction/response pairs.',
  },
  maxEpochs: {
    label: 'Epochs',
    hint: 'Maximum passes over the budgeted dataset.',
  },
  maxWarmMinutesPerMonth: {
    label: 'Warm minutes per month',
    hint: 'GPU minutes on tuned models before the allowance is spent.',
  },
  maxWarmSessionMinutes: {
    label: 'Warm session cap',
    hint: 'Longest single warm session; the cap on a forgotten tab.',
  },
  maxWarmIdleMinutes: {
    label: 'Idle cool-down',
    hint: 'Minutes without a request before the family cools.',
  },
  maxTunedTokensPerMonth: {
    label: 'Tuned tokens per month',
    hint: 'Inference tokens across tuned models.',
  },
  maxTunedRequestsPerDay: {
    label: 'Tuned requests per day',
    hint: 'Daily request cap across tuned models.',
  },
}

export function limitKeys(values: Record<string, number>): string[] {
  return Object.keys(LIMIT_META).filter((key) => key in values)
}
