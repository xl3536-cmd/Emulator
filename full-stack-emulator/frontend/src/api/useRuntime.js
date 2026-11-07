import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from './client'
import { createRuntimePoller } from './runtimePoller'

export default function useRuntime(initialState) {
  const [runtime, setRuntime] = useState(initialState)
  const [connection, setConnection] = useState({ lastUpdated: null, error: '', now: Date.now() })
  const poller = useRef(null)

  useEffect(() => {
    let cancelled = false
    let timer
    const owner = createRuntimePoller({
      request: (signal) => api.getRuntime(signal),
      onData: (data) => {
        setRuntime(data)
        setConnection({ lastUpdated: Date.now(), now: Date.now(), error: '' })
      },
      onError: (error) => setConnection((previous) => ({ ...previous, error: error.message || 'Backend unavailable' })),
    })
    poller.current = owner
    const poll = async () => {
      await owner.refresh()
      if (!cancelled) timer = setTimeout(poll, 1000)
    }
    poll()
    const ageTimer = setInterval(() => setConnection((previous) => ({ ...previous, now: Date.now() })), 1000)
    return () => {
      cancelled = true
      clearTimeout(timer)
      clearInterval(ageTimer)
      owner.dispose()
      if (poller.current === owner) poller.current = null
    }
  }, [])

  const refresh = useCallback(() => poller.current?.refresh() ?? Promise.resolve(), [])
  const stale = !connection.lastUpdated || connection.now - connection.lastUpdated > 5000 || Boolean(connection.error)
  return { runtime, refresh, connection: { ...connection, stale } }
}
