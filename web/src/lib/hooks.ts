import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api";

export function useApi<T = any>(path: string | null, pollMs = 0) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const ref = useRef(path);
  ref.current = path;
  const load = useCallback(async () => {
    const p = ref.current;
    if (!p) return;
    try {
      const d = await api<T>(p);
      if (ref.current === p) { setData(d); setError(null); }
    } catch (e: any) { setError(e?.message ?? String(e)); }
  }, []);
  useEffect(() => {
    setData(null);
    load();
    if (!pollMs) return;
    const t = setInterval(load, pollMs);
    return () => clearInterval(t);
  }, [path, pollMs, load]);
  return { data, error, reload: load };
}

export function useLocal<T>(key: string, init: T): [T, (v: T) => void] {
  const [v, setV] = useState<T>(() => {
    try { const s = localStorage.getItem(key); return s ? (JSON.parse(s) as T) : init; } catch { return init; }
  });
  return [v, (n: T) => { setV(n); try { localStorage.setItem(key, JSON.stringify(n)); } catch { /* */ } }];
}
