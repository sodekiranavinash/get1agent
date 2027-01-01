import { type ApiClient } from './api'

/**
 * Fine-tuning (LoRA adapters).
 *
 * A user trains a small adapter on one of three base models from a ≤10 MB
 * knowledge file. Training is a SageMaker QLoRA job; serving is vLLM multi-LoRA
 * on a SageMaker endpoint whose base is **warm on demand** — an adapter cannot
 * answer while its base family has zero copies, so warmth is shown per family
 * and a tuned model is only offered in the pickers while its family is warm.
 *
 * Every limit below is resolved server-side as
 * `code default < platform default (admin) < per-user override (admin)`.
 */

export const TUNE_STATUSES = [
  'queued',
  'preparing',
  'training',
  'packaging',
  'registering',
  'evaluating',
  'ready',
  'failed',
  'cancelled',
] as const
export type TuneStatus = (typeof TUNE_STATUSES)[number]

/**
 * The pipeline in order. The UI shows this as a rail so a user can see *where* a
 * run is, not just that it is "training" — a 15-minute wait with no visible
 * progress is what makes people retry and double-spend.
 */
export const TUNE_STAGES = [
  'preparing',
  'training',
  'packaging',
  'registering',
  'evaluating',
] as const
export type TuneStage = (typeof TUNE_STAGES)[number]

/** 0-based position in the rail; `TUNE_STAGES.length` once ready. */
export function stageIndex(status: TuneStatus): number {
  if (status === 'ready') return TUNE_STAGES.length
  const index = (TUNE_STAGES as readonly string[]).indexOf(status)
  return index < 0 ? 0 : index
}

export const ACTIVE_TUNE_STATUSES: readonly TuneStatus[] = [
  'queued',
  'preparing',
  'training',
  'packaging',
  'registering',
  'evaluating',
]

export type TuneBase = {
  id: string
  family: string
  label: string
  modelId: string
  params: number
  tier: 'small' | 'quality'
  licence: string
  toolParser: string
  contextLimit: number
  instanceType: string
  verified: boolean
  /** Whether this base's family currently has at least one serving copy. */
  warm: boolean
}

export type TuningPreset = {
  id: string
  label: string
  tokens: number
  steps: number
  spot: boolean
  default: boolean
}

export type TuningLimits = {
  maxTrainingsPerMonth: number
  maxConcurrentTrainings: number
  maxActiveAdapters: number
  maxUploadBytes: number
  maxTrainTokens: number
  maxTrainSteps: number
  maxPairs: number
  maxEpochs: number
  maxWarmMinutesPerMonth: number
  maxWarmSessionMinutes: number
  maxWarmIdleMinutes: number
  maxTunedTokensPerMonth: number
  maxTunedRequestsPerDay: number
  platformConcurrentTrainings: number
  overrides?: string[]
}

export type TuningUsage = {
  month: string
  day: string
  trainingsThisMonth: number
  warmMinutesThisMonth: number
  tunedTokensThisMonth: number
  requestsToday: number
  trainingsRemaining: number
  warmMinutesRemaining: number
  tunedTokensRemaining: number
}

export type WarmState = {
  family: string
  warm: boolean
  copies: number
  warmUntil: string | null
  sessionStartedAt?: string | null
  lastRequestAt?: string | null
  warmMinutesMonth?: number
}

export type TuneEstimate = {
  preset: string
  requestedPreset?: string
  tokens: number
  acceptedTokens?: number
  droppedTokens?: number
  estimatedPairs?: number
  epochs: number
  steps: number
  minutes: number
  costUsd: number
  credits: number
  instanceType: string
  spot: boolean
  blocked?: string[]
}

export type Tune = {
  tuneId: string
  name: string
  status: TuneStatus
  stage?: string
  baseId: string
  family: string
  tier: 'small' | 'quality'
  preset: string
  epochs: number
  dataset: {
    s3Key?: string
    fileName?: string
    bytes?: number
    tokens?: number
    format?: string
  }
  estimate?: TuneEstimate
  metrics?: Record<string, number>
  createdAt: string
  updatedAt?: string
  error?: string | null
}

export type TuningOverview = {
  bases: TuneBase[]
  presets: TuningPreset[]
  limits: TuningLimits
  usage: TuningUsage
  warm: Record<string, WarmState>
  jobs: Array<{
    tuneId: string
    name: string
    family: string
    baseId: string
    status: TuneStatus
  }>
  serverTime: string
}

export type TuneJobDetail = Tune & {
  events: Array<{ message: string; kind?: string; createdAt: string }>
  warm: WarmState
}

export function fetchTuningOverview(api: ApiClient): Promise<TuningOverview> {
  return api.get<TuningOverview>('/v1/fine-tuning')
}

export type PresignResult = {
  tuneId: string
  key: string
  uploadUrl: string
  contentType: string
  expiresIn: number
}

export function presignTuneDataset(
  api: ApiClient,
  payload: { fileName: string; contentType: string; sizeBytes: number },
): Promise<PresignResult> {
  return api.post<PresignResult>('/v1/fine-tuning/datasets/presign', payload)
}

export function estimateTune(
  api: ApiClient,
  payload: {
    baseId: string
    preset: string
    sizeBytes: number
    epochs?: number
    tokens?: number
  },
): Promise<TuneEstimate> {
  return api.post<TuneEstimate>('/v1/fine-tuning/estimate', payload)
}

export type TuneJobList = {
  jobs: Tune[]
  limits: TuningLimits
  usage: TuningUsage
}

export function fetchTuneJobs(api: ApiClient): Promise<TuneJobList> {
  return api.get<TuneJobList>('/v1/fine-tuning/jobs')
}

export function fetchTuneJob(api: ApiClient, tuneId: string): Promise<TuneJobDetail> {
  return api.get<TuneJobDetail>(`/v1/fine-tuning/jobs/${tuneId}`)
}

export function createTune(
  api: ApiClient,
  payload: {
    name: string
    baseId: string
    preset: string
    epochs: number
    key: string
    fileName: string
    sizeBytes: number
  },
): Promise<Tune> {
  return api.post<Tune>('/v1/fine-tuning/jobs', payload)
}

export function deleteTune(api: ApiClient, tuneId: string): Promise<{ ok: boolean }> {
  return api.delete<{ ok: boolean }>(`/v1/fine-tuning/jobs/${tuneId}`)
}

export function warmFamily(
  api: ApiClient,
  family: string,
  action: 'warm' | 'extend' | 'cool' = 'warm',
  minutes?: number,
): Promise<{ warm: WarmState; limits: TuningLimits; billedMinutes?: number }> {
  return api.post(`/v1/fine-tuning/warm`, { family, action, minutes })
}

export type TuneCompareSide = {
  answer: string
  latencyMs: number
  usage?: {
    promptTokens?: number | null
    completionTokens?: number | null
    totalTokens?: number | null
  }
}

export type TuneCompareResult = {
  ok: boolean
  tuneId: string
  name: string
  baseId: string
  baseLabel: string
  baseModelId: string
  family: string
  question: string
  base: TuneCompareSide
  tuned: TuneCompareSide
}

/** Ask the same question to the base model and the tuned adapter. */
export function compareTuned(
  api: ApiClient,
  payload: { tuneId: string; question: string },
): Promise<TuneCompareResult> {
  return api.post<TuneCompareResult>('/v1/fine-tuning/compare', payload)
}

/** `Warm · 24:31` — the countdown the user watches, from the server's clock. */
export function warmRemainingSeconds(warm: WarmState | undefined): number {
  if (!warm?.warm || !warm.warmUntil) return 0
  const until = new Date(warm.warmUntil).getTime()
  if (!Number.isFinite(until)) return 0
  return Math.max(0, Math.round((until - Date.now()) / 1000))
}

export function formatDuration(seconds: number): string {
  const total = Math.max(0, Math.round(seconds))
  const mins = Math.floor(total / 60)
  const secs = total % 60
  return `${mins}:${String(secs).padStart(2, '0')}`
}

export function formatBytes(bytes: number | undefined): string {
  const value = Number(bytes ?? 0)
  if (value <= 0) return '—'
  if (value < 1024) return `${value} B`
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(0)} KB`
  return `${(value / (1024 * 1024)).toFixed(1)} MB`
}

export function tuneStatusVariant(
  status: TuneStatus,
): 'default' | 'accent' | 'success' | 'warning' | 'info' {
  if (status === 'ready') return 'success'
  if (status === 'failed' || status === 'cancelled') return 'warning'
  if (status === 'queued') return 'default'
  return 'info'
}
