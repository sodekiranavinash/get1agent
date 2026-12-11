/**
 * Tool-call bookkeeping shared by the single-agent and workflow reducers.
 *
 * The runtime streams a tool call in pieces and the first `tool.start` can
 * arrive **before** the provider's `toolUseId` is known, so the client has to
 * create the row with a local id. The next frame carries the real id and must
 * claim that row: creating a second one leaves a phantom "running" call behind,
 * which is what made a swarm's three handoffs render as six identical rows.
 */

const LOCAL_ID_PREFIX = 'local-'

/** The fields of a tool row these helpers need (both reducers' shapes fit). */
export type ToolRow = {
  id: string
  name: string
  status: 'running' | 'success' | 'error'
}

/** A placeholder id for a tool call the runtime has not identified yet. */
export function newLocalToolId(): string {
  return `${LOCAL_ID_PREFIX}${crypto.randomUUID()}`
}

export function isLocalToolId(id: string): boolean {
  return id.startsWith(LOCAL_ID_PREFIX)
}

/**
 * The existing row a `tool.start` belongs to, or `undefined` to create one.
 *
 * A real id claims its exact row. Otherwise it adopts the placeholder that the
 * id-less first frame created for the same tool — the same call, not a new one.
 */
export function claimToolRow<T extends ToolRow>(
  tools: readonly T[],
  name: string | undefined,
  toolUseId?: string,
): T | undefined {
  if (toolUseId) {
    const exact = tools.find((tool) => tool.id === toolUseId)
    if (exact) return exact
  }
  return [...tools]
    .reverse()
    .find(
      (tool) =>
        tool.status === 'running' &&
        tool.name === name &&
        (!toolUseId || isLocalToolId(tool.id)),
    )
}

/**
 * The row a `tool.result` closes: its exact row, else the still-running
 * placeholder it belongs to (so an adopted call is resolved, not orphaned).
 */
export function claimResultRow<T extends ToolRow>(
  tools: readonly T[],
  toolUseId?: string,
): T | undefined {
  if (toolUseId) {
    const exact = tools.find((tool) => tool.id === toolUseId)
    if (exact) return exact
  }
  return [...tools].reverse().find((tool) => tool.status === 'running')
}
