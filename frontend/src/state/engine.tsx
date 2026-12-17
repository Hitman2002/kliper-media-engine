/** Shared data of a connected UI: channel list, mock stream statistics and lifecycle tracking. */
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { ApiError } from '../api/errors';
import type { ExtrasApi, StreamStats } from '../api/extras';
import { HttpControlApi } from '../api/http';
import { MockControlApi } from '../api/mock/control';
import { MockExtrasApi } from '../api/mock/extras';
import type { Channel, ControlApi, LifecycleAction } from '../api/types';
import * as lifecycle from '../domain/lifecycle';
import type { Session } from './session';
import { usePoll, type Poll } from './usePoll';

const CHANNEL_POLL_MS = 4000;
const OPERATION_POLL_MS = 1500;

export interface Engine {
  /** `demo`: everything is invented. `api`: control data is real, extras are unavailable. */
  demo: boolean;
  api: ControlApi;
  /** Always a mock. In API mode only screens marked MOCK may use it. */
  mock: ExtrasApi;
  channels: Poll<Channel[]>;
  /** Put a channel returned by a write into the list, then refresh. */
  adopt: (channel: Channel) => void;
  /** Stream statistics exist only in demo mode. */
  stats: Map<number, StreamStats> | undefined;
  operations: Record<string, lifecycle.Tracked>;
  request: (channel: Channel, action: LifecycleAction) => void;
  resend: (channelId: string) => void;
  dismiss: (channelId: string) => void;
  disconnect: () => void;
}

const Context = createContext<Engine | null>(null);

export function useEngine(): Engine {
  const engine = useContext(Context);
  if (!engine) throw new Error('EngineProvider missing');
  return engine;
}

type Operations = Record<string, lifecycle.Tracked>;

function restore(key: string): Operations {
  try {
    const saved = JSON.parse(sessionStorage.getItem(key) ?? '{}') as Operations;
    // A request still in flight when the page closed has no known outcome.
    for (const item of Object.values(saved)) {
      if (item.phase === 'submitting') {
        item.phase = 'unknown';
        item.message = 'Stranica je ponovo učitana pre odgovora.';
      }
    }
    return saved;
  } catch {
    return {};
  }
}

export function EngineProvider({
  session,
  onDisconnect,
  api: injected,
  children,
}: {
  session: Session;
  onDisconnect: (reason?: string) => void;
  api?: ControlApi;
  children: ReactNode;
}) {
  const demo = session.mode === 'demo';
  const [api] = useState<ControlApi>(
    () =>
      injected ??
      (session.mode === 'demo' ? new MockControlApi() : new HttpControlApi(session.token)),
  );
  const [mock] = useState<ExtrasApi>(() => new MockExtrasApi());

  const onError = useCallback(
    (error: unknown) => {
      if (error instanceof ApiError && error.status === 401) onDisconnect(error.message);
    },
    [onDisconnect],
  );
  const loadChannels = useCallback((signal: AbortSignal) => api.listChannels(signal), [api]);
  const channels = usePoll(loadChannels, CHANNEL_POLL_MS, onError);
  const loadStats = useCallback(
    () => (demo ? mock.streamStats() : Promise.resolve(undefined)),
    [demo, mock],
  );
  const stats = usePoll(loadStats, CHANNEL_POLL_MS).data;

  const storageKey = `kliper.operations.${session.mode}`;
  const [operations, setOperations] = useState<Operations>(() =>
    demo ? {} : restore(storageKey),
  );
  const current = useRef(operations);
  current.current = operations;
  useEffect(() => {
    if (!demo) sessionStorage.setItem(storageKey, JSON.stringify(operations));
  }, [demo, operations, storageKey]);

  const put = useCallback((id: string, value: lifecycle.Tracked | undefined) => {
    const next = { ...current.current };
    if (value) next[id] = value;
    else delete next[id];
    current.current = next;
    setOperations(next);
  }, []);

  const send = useCallback(
    async (id: string, item: Pick<lifecycle.Tracked, 'action' | 'key' | 'revision'>) => {
      put(id, { ...item, phase: 'submitting' });
      const result = await lifecycle.submit(api, id, item);
      // A newer request (Stop over a queued Start) must not be overwritten by an older answer.
      if (current.current[id]?.key === item.key) put(id, result);
      channels.refresh();
    },
    [api, put, channels.refresh],
  );

  const request = useCallback(
    (channel: Channel, action: LifecycleAction) => {
      if (!lifecycle.canRequest(action, current.current[channel.id])) return;
      void send(channel.id, { action, key: crypto.randomUUID(), revision: channel.revision });
    },
    [send],
  );
  const resend = useCallback(
    (id: string) => {
      const item = current.current[id];
      if (item?.phase === 'unknown') void send(id, item);
    },
    [send],
  );
  const dismiss = useCallback((id: string) => put(id, undefined), [put]);

  const pending = Object.values(operations).some((o) => o.phase === 'accepted');
  useEffect(() => {
    if (!pending) return;
    let cancelled = false;
    let timer: number;
    const run = async () => {
      for (const [id, item] of Object.entries(current.current)) {
        const updated = await lifecycle.poll(api, item);
        if (cancelled) return;
        if (updated !== item && current.current[id]?.key === item.key) {
          put(id, updated);
          if (updated.phase === 'finished') channels.refresh();
        }
      }
      timer = window.setTimeout(run, OPERATION_POLL_MS);
    };
    timer = window.setTimeout(run, OPERATION_POLL_MS);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [api, pending, put, channels.refresh]);

  const adopt = useCallback(
    (saved: Channel) => {
      channels.mutate((list) =>
        [...list.filter((c) => c.id !== saved.id), saved].sort((a, b) => a.slot - b.slot),
      );
      channels.refresh();
    },
    [channels.mutate, channels.refresh],
  );

  const value = useMemo<Engine>(
    () => ({
      demo,
      api,
      mock,
      channels,
      adopt,
      stats,
      operations,
      request,
      resend,
      dismiss,
      disconnect: () => onDisconnect(),
    }),
    [demo, api, mock, channels, adopt, stats, operations, request, resend, dismiss, onDisconnect],
  );
  return <Context.Provider value={value}>{children}</Context.Provider>;
}
