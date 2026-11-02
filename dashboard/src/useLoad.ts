import { useCallback, useEffect, useRef, useState } from "react";

export const POLL_MS = 2000;

export interface Loaded<T> {
  data: T | null;
  error: string | null;
  reload: () => void;
}

/** Load data, and load it again every two seconds while keepFresh says so. */
export function useLoad<T>(
  load: () => Promise<T>,
  keepFresh: (data: T) => boolean,
  key: string,
): Loaded<T> {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const latest = useRef({ load, keepFresh });

  useEffect(() => {
    latest.current = { load, keepFresh };
  });

  useEffect(() => {
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const run = async () => {
      try {
        const result = await latest.current.load();
        if (stopped) return;
        setData(result);
        setError(null);
        if (latest.current.keepFresh(result)) {
          timer = setTimeout(() => void run(), POLL_MS);
        }
      } catch (problem) {
        if (!stopped) setError(String(problem));
      }
    };
    void run();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [key, tick]);

  const reload = useCallback(() => {
    setTick((n) => n + 1);
  }, []);
  return { data, error, reload };
}
