// One request at a time. A refresh during a request discards that response and
// requests another snapshot, so a pre-edit response cannot overwrite new state.
export function createRuntimePoller({ request, onData, onError, timeoutMs = 10000 }) {
  let inFlight = null
  let repeat = false
  let disposed = false
  let controller = null

  async function run() {
    do {
      repeat = false
      controller = new AbortController()
      const timeout = setTimeout(() => controller?.abort(), timeoutMs)
      try {
        const data = await request(controller.signal)
        if (!disposed && !repeat) onData(data)
      } catch (error) {
        if (!disposed && !repeat) onError(error.name === 'AbortError' ? new Error('Runtime request timed out') : error)
      } finally {
        clearTimeout(timeout)
      }
    } while (!disposed && repeat)
  }

  return {
    refresh() {
      if (disposed) return Promise.resolve()
      if (inFlight) { repeat = true; return inFlight }
      inFlight = run().finally(() => { inFlight = null })
      return inFlight
    },
    dispose() { disposed = true; repeat = false; controller?.abort() },
  }
}
