export type AnalysisActionResult = { status: 'done' | 'skipped' | 'failed'; message?: string }

// Start sequentially to avoid a burst of model loading; stop independently so a
// slow task cannot delay the stop request for every other camera.
export async function runAnalysisBatch(
  ids: readonly string[],
  perform: (id: string) => Promise<AnalysisActionResult>,
  parallel = false,
) {
  const run = async (id: string) => {
    try { return { id, ...await perform(id) } }
    catch (error) { return { id, status: 'failed' as const, message: error instanceof Error ? error.message : '操作失败' } }
  }
  const uniqueIds = [...new Set(ids)]
  const results: ({ id: string } & AnalysisActionResult)[] = []
  if (parallel) results.push(...await Promise.all(uniqueIds.map(run)))
  else for (const id of uniqueIds) results.push(await run(id))
  return {
    done: results.filter(result => result.status === 'done'),
    skipped: results.filter(result => result.status === 'skipped'),
    failed: results.filter(result => result.status === 'failed'),
  }
}
