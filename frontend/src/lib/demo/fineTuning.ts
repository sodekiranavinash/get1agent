import type { Tune, TuningLimits, TuningOverview } from '../fineTuning'

/**
 * Read-only demo fixtures for Fine-tuning.
 *
 * Two tunes on purpose: one `ready` and warm (so the pickers can offer it and a
 * visitor can see what a finished adapter looks like), one `training` with a
 * partial stage timeline (so the pipeline is visible even though the demo cannot
 * start a real GPU job). Writes are rejected client-side like every other demo
 * action, so "New fine-tune" shows the read-only message.
 */

const LIMITS: TuningLimits = {
  maxTrainingsPerMonth: 3,
  maxConcurrentTrainings: 1,
  maxActiveAdapters: 5,
  maxUploadBytes: 10 * 1024 * 1024,
  maxTrainTokens: 2_500_000,
  maxTrainSteps: 800,
  maxPairs: 4_000,
  maxEpochs: 2,
  maxWarmMinutesPerMonth: 300,
  maxWarmSessionMinutes: 60,
  maxWarmIdleMinutes: 10,
  maxTunedTokensPerMonth: 2_000_000,
  maxTunedRequestsPerDay: 5_000,
  platformConcurrentTrainings: 5,
  overrides: [],
}

const day = 24 * 60 * 60 * 1000
const ago = (ms: number) => new Date(Date.now() - ms).toISOString()
const ahead = (ms: number) => new Date(Date.now() + ms).toISOString()

const STEPS = [
  { step: 'Extract & chunk', detail: '512-token chunks, 64 overlap' },
  { step: 'Synthesise pairs', detail: 'teacher model, best-of-3' },
  { step: 'Judge & dedupe', detail: 'unsupported answers dropped' },
  { step: 'QLoRA training', detail: 'r=16, 1 epoch, budgeted steps' },
  { step: 'Package adapter', detail: 'adapter.tar.gz, never merged' },
  { step: 'Register', detail: 'adapter inference component' },
  { step: 'Evaluate', detail: 'base vs tuned, 20 held-out' },
]

export const demoFineTuningJobs: Tune[] = [
  {
    tuneId: 'tune_demo0000000001',
    name: 'Support voice',
    status: 'ready',
    stage: 'ready',
    baseId: 'qwen3-4b',
    family: 'qwen',
    tier: 'small',
    preset: 'standard',
    epochs: 1,
    dataset: { fileName: 'support-handbook.md', bytes: 4_300_000, tokens: 1_000_000 },
    estimate: {
      preset: 'standard',
      tokens: 1_000_000,
      epochs: 1,
      steps: 31,
      minutes: 14.7,
      costUsd: 0.31,
      credits: 47,
      instanceType: 'ml.g6.xlarge',
      spot: true,
    },
    metrics: {
      formatAdherence: 0.96,
      toolCallOk: 0.95,
      baseScore: 0.54,
      tunedScore: 0.87,
    },
    createdAt: ago(2 * day),
    updatedAt: ago(2 * day),
  },
  {
    tuneId: 'tune_demo0000000002',
    name: 'Invoice policy',
    status: 'training',
    stage: 'training',
    baseId: 'llama-32-3b',
    family: 'llama',
    tier: 'small',
    preset: 'quick',
    epochs: 1,
    dataset: { fileName: 'invoice-policy.pdf', bytes: 1_900_000, tokens: 250_000 },
    estimate: {
      preset: 'quick',
      tokens: 250_000,
      epochs: 1,
      steps: 8,
      minutes: 10.4,
      costUsd: 0.2,
      credits: 30,
      instanceType: 'ml.g6.xlarge',
      spot: false,
    },
    metrics: {},
    createdAt: ago(6 * 60 * 1000),
    updatedAt: ago(60 * 1000),
  },
]

export const demoFineTuning: TuningOverview = {
  bases: [
    {
      id: 'qwen3-4b',
      family: 'qwen',
      label: 'Qwen3 4B Instruct',
      modelId: 'Qwen/Qwen3-4B-Instruct-2507',
      params: 4,
      tier: 'small',
      licence: 'Apache-2.0',
      toolParser: 'hermes',
      contextLimit: 262_144,
      instanceType: 'ml.g6.xlarge',
      verified: true,
      warm: true,
    },
    {
      id: 'llama-32-3b',
      family: 'llama',
      label: 'Llama 3.2 3B Instruct',
      modelId: 'meta-llama/Llama-3.2-3B-Instruct',
      params: 3.2,
      tier: 'small',
      licence: 'Llama 3.2 Community',
      toolParser: 'llama3_json',
      contextLimit: 131_072,
      instanceType: 'ml.g6.xlarge',
      verified: true,
      warm: false,
    },
    {
      id: 'phi-4-mini',
      family: 'phi',
      label: 'Phi-4 mini Instruct',
      modelId: 'microsoft/Phi-4-mini-instruct',
      params: 3.8,
      tier: 'small',
      licence: 'MIT',
      toolParser: 'hermes',
      contextLimit: 131_072,
      instanceType: 'ml.g6.xlarge',
      verified: false,
      warm: false,
    },
    {
      id: 'qwen3-8b',
      family: 'qwen',
      label: 'Qwen3 8B',
      modelId: 'Qwen/Qwen3-8B',
      params: 8.2,
      tier: 'quality',
      licence: 'Apache-2.0',
      toolParser: 'hermes',
      contextLimit: 131_072,
      instanceType: 'ml.g5.2xlarge',
      verified: false,
      warm: true,
    },
  ],
  presets: [
    { id: 'quick', label: 'Quick', tokens: 250_000, steps: 150, spot: false, default: false },
    { id: 'standard', label: 'Standard', tokens: 1_000_000, steps: 400, spot: true, default: true },
    { id: 'thorough', label: 'Thorough', tokens: 2_500_000, steps: 800, spot: true, default: false },
  ],
  limits: LIMITS,
  usage: {
    month: new Date().toISOString().slice(0, 7),
    day: new Date().toISOString().slice(0, 10),
    trainingsThisMonth: 2,
    warmMinutesThisMonth: 74,
    tunedTokensThisMonth: 41_200,
    requestsToday: 18,
    trainingsRemaining: 1,
    warmMinutesRemaining: 226,
    tunedTokensRemaining: 1_958_800,
  },
  warm: {
    qwen: {
      family: 'qwen',
      warm: true,
      copies: 1,
      warmUntil: ahead(24 * 60 * 1000),
      warmMinutesMonth: 62,
    },
    llama: { family: 'llama', warm: false, copies: 0, warmUntil: null },
    phi: { family: 'phi', warm: false, copies: 0, warmUntil: null },
    mistral: { family: 'mistral', warm: false, copies: 0, warmUntil: null },
  },
  jobs: demoFineTuningJobs.map((job) => ({
    tuneId: job.tuneId,
    name: job.name,
    family: job.family,
    baseId: job.baseId,
    status: job.status,
  })),
  serverTime: new Date().toISOString(),
}

/** The stage timeline the detail dialog / landing preview shows. */
export const demoFineTuningSteps = STEPS
