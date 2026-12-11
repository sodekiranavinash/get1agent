import { motion } from 'framer-motion'
import { ErrorState } from '../components/ui/ErrorState'
import { PageHeader } from '../components/ui/PageHeader'
import { PageShell } from '../components/ui/PageShell'
import { CompareTab } from '../components/evals/CompareTab'
import { EvaluationsSkeleton, useEvalsPageData } from './EvaluationsPage'
import { fadeUp, stagger } from '../lib/motion'

/**
 * **Compare** — diff two completed runs by metric.
 *
 * This is deliberately not a run: the two runs already exist (a different
 * model, prompt or mode), so comparison reads their aggregates and shows the
 * delta. A/B testing — where one run scores two models on the same context —
 * is its own page.
 */
export function ComparePage() {
  const { data, isPending, isError, error, refetch } = useEvalsPageData()

  if (isPending) return <EvaluationsSkeleton />

  if (isError) {
    return (
      <PageShell>
        <div className="flex min-h-[60vh] items-center justify-center">
          <ErrorState title="Couldn't load runs" error={error} onRetry={() => refetch()} />
        </div>
      </PageShell>
    )
  }

  return (
    <PageShell>
      <PageHeader
        title="Compare runs"
        description="Diff two evaluation runs metric by metric — baseline against candidate, with the change each metric moved."
        badge="Evaluate"
        badgeVariant="info"
      />
      <motion.div variants={stagger} initial="hidden" animate="show">
        <motion.div variants={fadeUp}>
          <CompareTab runs={data?.runs ?? []} />
        </motion.div>
      </motion.div>
    </PageShell>
  )
}
