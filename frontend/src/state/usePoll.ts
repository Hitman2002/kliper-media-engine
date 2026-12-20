import { useCallback, useEffect, useRef, useState } from 'react';
import { errorMessage } from '../api/errors';

export interface Poll<T> {
  data: T | undefined;
  error: string | undefined;
  /** True when the last refresh failed, so `data` may no longer be current. */
  stale: boolean;
  updatedAt: number | undefined;
  refresh: () => void;
  /** Apply a value the server just returned, without waiting for the next poll. */
  mutate: (change: (data: T) => T) => void;
}

/** Sequential polling: the next request is scheduled only after the previous one ends. */
export function usePoll<T>(
  load: (signal: AbortSignal) => Promise<T>,
  intervalMs: number,
  onError?: (error: unknown) => void,
): Poll<T> {
  const [state, setState] = useState<Omit<Poll<T>, 'refresh' | 'mutate'>>({
    data: undefined,
    error: undefined,
    stale: false,
    updatedAt: undefined,
  });
  const [tick, setTick] = useState(0);
  const errorRef = useRef(onError);
  errorRef.current = onError;

  useEffect(() => {
    const controller = new AbortController();
    let timer: number | undefined;
    const run = async () => {
      try {
        const data = await load(controller.signal);
        if (controller.signal.aborted) return;
        setState({ data, error: undefined, stale: false, updatedAt: Date.now() });
      } catch (error) {
        if (controller.signal.aborted) return;
        errorRef.current?.(error);
        setState((s) => ({ ...s, error: errorMessage(error), stale: true }));
      }
      timer = window.setTimeout(run, intervalMs);
    };
    void run();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [load, intervalMs, tick]);

  const refresh = useCallback(() => setTick((n) => n + 1), []);
  const mutate = useCallback((change: (data: T) => T) => {
    setState((s) => (s.data === undefined ? s : { ...s, data: change(s.data) }));
  }, []);
  return { ...state, refresh, mutate };
}
