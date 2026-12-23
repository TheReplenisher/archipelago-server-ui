import { useCallback, useEffect, useRef, useState } from 'react'

/** Runs `load` now, again on the returned reload(), and, while `ms` is set, `ms` after each
 * run has ended. Waiting for the end matters: on a fixed interval, an answer slower than
 * the interval would be cut off by the next request every time, and never arrive.
 *
 * `load` handles its own errors, and drops its answer if the signal is aborted. */
export function usePolled(load: (signal: AbortSignal) => Promise<unknown>, ms: number | null) {
  const latest = useRef(load)
  const [version, setVersion] = useState(0)
  const [finished, setFinished] = useState(0)

  useEffect(() => {
    latest.current = load
  })

  useEffect(() => {
    const controller = new AbortController()
    void latest.current(controller.signal).finally(() => {
      if (!controller.signal.aborted) setFinished((n) => n + 1)
    })
    return () => controller.abort()
  }, [version])

  useEffect(() => {
    if (ms === null || finished === 0) return
    const timer = setTimeout(() => setVersion((v) => v + 1), ms)
    return () => clearTimeout(timer)
  }, [finished, ms])

  return useCallback(() => setVersion((v) => v + 1), [])
}
