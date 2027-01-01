import { useEffect, useState } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import {
  Check,
  FileText,
  Flame,
  Sparkles,
  Triangle,
  Wand2,
} from 'lucide-react'
import { useInView } from '../../hooks/useInView'
import { useMediaQuery } from '../../hooks/useMediaQuery'

/**
 * Landing preview: fine-tuning.
 *
 * **One thing moves at a time.** A five-step rail advances, and a single focus
 * panel changes with it. Each panel animates exactly one detail — a bar settling,
 * a number counting, a line drawing, a chip locking — so the eye always has one
 * place to be. (An earlier version ran three scenes concurrently and read as
 * noise, which is the failure mode this deliberately avoids.)
 *
 * The story: one document → judged pairs → a budgeted QLoRA run → an adapter
 * registered at zero copies → warm and picked. Cheap because the GPU is asleep,
 * trustworthy because it is scored against its own base.
 */

const STEPS = [
  { id: 'read', label: 'Read document', detail: 'chunked · 9,412' },
  { id: 'pairs', label: 'Judged pairs', detail: 'kept · 1,842' },
  { id: 'train', label: 'QLoRA train', detail: '31 steps · 14.7 min' },
  { id: 'attach', label: 'Register adapter', detail: 'at 0 copies' },
  { id: 'warm', label: 'Warm & pick', detail: '$0.019/min' },
] as const

type StepId = (typeof STEPS)[number]['id']

const STEP_MS = 2500
const HOLD_MS = 1400

export function FineTuningPreview() {
  const { ref, inView } = useInView<HTMLDivElement>({ threshold: 0.3 })
  const reduced = useMediaQuery('(prefers-reduced-motion: reduce)')
  const [index, setIndex] = useState(0)

  useEffect(() => {
    if (!inView || reduced) return
    let cancelled = false
    let timer = 0
    const advance = (current: number) => {
      const delay = current === STEPS.length - 1 ? HOLD_MS : STEP_MS
      timer = window.setTimeout(() => {
        if (cancelled) return
        const next = (current + 1) % STEPS.length
        setIndex(next)
        advance(next)
      }, delay)
    }
    advance(0)
    return () => {
      cancelled = true
      window.clearTimeout(timer)
    }
  }, [inView, reduced])

  const step = STEPS[reduced ? STEPS.length - 1 : index]
  const stepIndex = reduced ? STEPS.length - 1 : index

  return (
    <div
      ref={ref}
      className="relative overflow-hidden rounded-xl border border-border bg-surface"
    >
      <div className="flex items-center justify-between gap-3 border-b border-border px-4 py-2.5">
        <div className="flex min-w-0 items-center gap-2">
          <span className="flex size-6 shrink-0 items-center justify-center rounded-md bg-accent-soft text-accent">
            <Wand2 className="size-3.5" />
          </span>
          <span className="truncate text-[12px] font-semibold text-foreground">
            Support voice
          </span>
          <span className="hidden rounded border border-border px-1.5 py-0.5 font-mono text-[9.5px] text-subtle sm:inline">
            qwen3-4b · r=16
          </span>
        </div>
        <span
          className={`shrink-0 rounded-md border px-1.5 py-0.5 text-[10px] font-medium ${
            stepIndex === STEPS.length - 1
              ? 'border-success/25 bg-success-soft text-success'
              : 'border-info/25 bg-info-soft text-info'
          }`}
        >
          {stepIndex === STEPS.length - 1 ? 'ready · warm' : 'training'}
        </span>
      </div>

      <div className="grid gap-4 px-4 py-4 sm:grid-cols-[156px_1fr]">
        {/* the rail: five steps, one accent line filling down */}
        <ol className="relative hidden sm:block">
          <span
            aria-hidden
            className="absolute top-2 bottom-2 left-[5px] w-px bg-border"
          />
          <motion.span
            aria-hidden
            className="absolute top-2 bottom-2 left-[5px] w-px origin-top bg-accent"
            initial={false}
            animate={{ scaleY: Math.max(0.001, stepIndex / (STEPS.length - 1)) }}
            transition={{ duration: 0.6, ease: 'easeInOut' }}
          />
          <ul className="relative space-y-3.5">
            {STEPS.map((entry, position) => {
              const state =
                position < stepIndex ? 'done' : position === stepIndex ? 'active' : 'todo'
              return (
                <li key={entry.id} className="flex items-start gap-2">
                  <span
                    className={`mt-0.5 flex size-[11px] shrink-0 items-center justify-center rounded-full border ${
                      state === 'done'
                        ? 'border-success bg-success text-white'
                        : state === 'active'
                          ? 'border-accent bg-accent-soft'
                          : 'border-border bg-canvas'
                    }`}
                  >
                    {state === 'done' ? (
                      <Check className="size-2" strokeWidth={3} />
                    ) : state === 'active' ? (
                      <motion.span
                        className="size-1 rounded-full bg-accent"
                        animate={reduced ? undefined : { opacity: [1, 0.3, 1] }}
                        transition={{ duration: 1.4, repeat: Infinity }}
                      />
                    ) : null}
                  </span>
                  <div className="min-w-0">
                    <p
                      className={`text-[11px] leading-tight ${
                        state === 'todo' ? 'text-subtle' : 'text-foreground'
                      }`}
                    >
                      {entry.label}
                    </p>
                    <p className="mt-0.5 text-[9.5px] leading-tight text-subtle">
                      {entry.detail}
                    </p>
                  </div>
                </li>
              )
            })}
          </ul>
        </ol>

        {/* the focus panel: exactly one small animation per step */}
        <div className="relative min-h-[132px]">
          <AnimatePresence mode="wait" initial={false}>
            <motion.div
              key={step.id}
              initial={{ opacity: 0, y: 6 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -6 }}
              transition={{ duration: 0.28, ease: 'easeOut' }}
              className="absolute inset-0 flex flex-col justify-center rounded-lg border border-border bg-canvas px-3 py-2.5"
            >
              <StepFocus id={step.id} run={!reduced && inView} />
            </motion.div>
          </AnimatePresence>
        </div>
      </div>

      <div className="flex items-center justify-between gap-3 border-t border-border px-4 py-2.5">
        <span className="inline-flex items-center gap-1 text-[10.5px] text-muted">
          <Flame className="size-3 text-success" /> warm $0.019/min
          <span className="mx-1 text-subtle">·</span>
          idle $0
        </span>
        <span className="shrink-0 font-mono text-[10px] text-subtle">
          54% → 87%
        </span>
      </div>
    </div>
  )
}

function StepFocus({ id, run }: { id: StepId; run: boolean }) {
  if (id === 'read') {
    return (
      <Row
        icon={<FileText className="size-4 text-warning" />}
        title="support-handbook.pdf"
        caption="4.1 MB · extracted, deduplicated, sampled to budget"
      >
        <div className="mt-2 space-y-1">
          {[92, 76, 58].map((width, index) => (
            <motion.span
              key={width}
              className="block h-1 rounded-full bg-raised"
              initial={{ width: 0 }}
              animate={{ width: `${width}%` }}
              transition={{ duration: 0.5, delay: 0.1 + index * 0.1, ease: 'easeOut' }}
            />
          ))}
        </div>
      </Row>
    )
  }

  if (id === 'pairs') {
    return (
      <Row
        icon={<Sparkles className="size-4 text-accent" />}
        title="teacher → judge"
        caption="answers the passage does not support are dropped"
      >
        <div className="mt-2 flex items-baseline gap-1.5">
          <CountUp to={1842} run={run} className="text-[17px] font-semibold text-foreground" />
          <span className="text-[10px] text-subtle">pairs kept · 96% supported</span>
        </div>
      </Row>
    )
  }

  if (id === 'train') {
    return (
      <Row
        icon={<Triangle className="size-3.5 rotate-90 text-info" />}
        title="loss"
        caption="QLoRA 4-bit · r=16 · fixed budget"
      >
        <svg viewBox="0 0 220 42" className="mt-2 h-10 w-full" preserveAspectRatio="none">
          <motion.path
            d="M2 6 C 22 8, 30 20, 52 22 S 90 30, 116 28 S 160 34, 186 33 S 208 35, 218 34"
            fill="none"
            className="stroke-accent"
            strokeWidth="1.6"
            strokeLinecap="round"
            initial={{ pathLength: 0 }}
            animate={{ pathLength: 1 }}
            transition={{ duration: 1.4, ease: 'easeOut' }}
          />
        </svg>
        <div className="flex items-center justify-between text-[9.5px] text-subtle">
          <span>step 1</span>
          <span className="text-muted">
            step <CountUp to={31} run={run} /> / 31
          </span>
        </div>
      </Row>
    )
  }

  if (id === 'attach') {
    return (
      <Row
        icon={<Wand2 className="size-4 text-accent" />}
        title="adapter → base"
        caption="borrows the base GPU · no endpoint redeploy"
      >
        <div className="relative mt-2 flex h-9 items-center gap-2 rounded-md border border-border bg-surface px-2">
          <span className="font-mono text-[9.5px] text-subtle">qwen3-4b</span>
          <span className="rounded border border-border px-1 py-0.5 font-mono text-[8px] text-subtle">
            base
          </span>
          <motion.span
            className="absolute right-2 flex items-center gap-1 rounded border border-accent/40 bg-accent-soft px-1.5 py-0.5 text-accent"
            initial={{ x: 18, opacity: 0 }}
            animate={{ x: 0, opacity: 1 }}
            transition={{ duration: 0.5, ease: 'easeOut' }}
          >
            <Wand2 className="size-2.5" />
            <span className="font-mono text-[8px]">adapter</span>
          </motion.span>
        </div>
      </Row>
    )
  }

  return (
    <Row
      icon={<Flame className="size-4 text-success" />}
      title="warm · in the picker"
      caption="one warm-up serves every adapter on this base"
    >
      <div className="mt-2 flex items-center justify-between rounded-md border border-border bg-surface px-2 py-1.5">
        <div className="flex items-center gap-1.5">
          <span className="flex size-4 items-center justify-center rounded bg-accent-soft text-accent">
            <Wand2 className="size-2.5" />
          </span>
          <span className="text-[10px] text-foreground">Support voice · tuned</span>
        </div>
        <Check className="size-3 text-success" />
      </div>
    </Row>
  )
}

function Row({
  icon,
  title,
  caption,
  children,
}: {
  icon: React.ReactNode
  title: string
  caption: string
  children?: React.ReactNode
}) {
  return (
    <div>
      <div className="flex items-center gap-1.5">
        {icon}
        <span className="truncate text-[11px] font-medium text-foreground">{title}</span>
      </div>
      <p className="mt-0.5 text-[9.5px] leading-snug text-subtle">{caption}</p>
      {children}
    </div>
  )
}

/** Counts up once per mount — the only "number" motion on the card. */
function CountUp({
  to,
  run,
  className = '',
}: {
  to: number
  run: boolean
  className?: string
}) {
  const [value, setValue] = useState(run ? 0 : to)

  useEffect(() => {
    if (!run) {
      setValue(to)
      return
    }
    let frame = 0
    const start = performance.now()
    const duration = 900
    const tick = (now: number) => {
      const progress = Math.min(1, (now - start) / duration)
      setValue(Math.round(to * (1 - Math.pow(1 - progress, 2))))
      if (progress < 1) frame = requestAnimationFrame(tick)
    }
    frame = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(frame)
  }, [run, to])

  return <span className={className}>{value.toLocaleString()}</span>
}
