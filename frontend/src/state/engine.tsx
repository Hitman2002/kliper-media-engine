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
import type { ExtrasApi } from '../api/extras';
import { HttpMonitoringApi } from '../api/http-monitoring';
import type { ChannelMetrics, MonitoringApi } from '../api/monitoring';
import { UnavailablePlaybackApi, type PlaybackApi } from '../api/playback';
import { HttpControlApi } from '../api/http';
import { MockControlApi } from '../api/mock/control';
import { MockExtrasApi } from '../api/mock/extras';
import { MockMonitoringApi } from '../api/mock/monitoring';
import { MockPlaybackApi, type FixtureFaults } from '../api/mock/playback';
import type { Channel, ControlApi, LifecycleAction } from '../api/types';
import * as lifecycle from '../domain/lifecycle';
import type { Session } from './session';
import { usePoll, type Poll } from './usePoll';

const CHANNEL_POLL_MS = 4000;

/**
 * Fixture tuning from the address bar, so renewal and failure can be watched in a real browser:
 * `?fixture-ttl=<s>` (1–600; under 5 the player refuses the ticket as too short),
 * `?fixture-fail-after=<n>` (every request after the n-th fails), `?fixture-delay=<ms>`,
 * `?fixture-audio=2` (recordings with two selectable audio tracks).
 */
function fixtureOptions(): { ttl?: number; faults: FixtureFaults } {
  const query = new URLSearchParams(window.location.search);
  const number = (name: string) => {
    const raw = query.get(name);
    const value = raw === null ? NaN : Number(raw);
    return Number.isFinite(value) ? value : undefined;
  };
  const ttl = number('fixture-ttl');
  const failAfter = number('fixture-fail-after');
  const delayMs = number('fixture-delay');
  return {
    ttl: ttl === undefined ? undefined : Math.min(600, Math.max(1, ttl)),
    faults: {
      failAfter: failAfter === undefined ? undefined : Math.max(0, Math.floor(failAfter)),
      delayMs: delayMs === undefined ? undefined : Math.min(30_000, Math.max(0, delayMs)),
      twoAudioTracks: query.get('fixture-audio') === '2' ? true : undefined,
    },
  };
}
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
  monitoring: MonitoringApi;
  /** Per-channel readings. In API mode every reading is unavailable until the backend offers it. */
  metrics: Map<number, ChannelMetrics> | undefined;
  /** Issues Proxy playback URLs. Mock in demo mode; unavailable in API mode today. */
  playback: PlaybackApi;
  /** Local test-pattern playback, offered explicitly and always labelled as a fixture. */
  fixtures: PlaybackApi;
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
    // Storage may hold a snapshot written by an older build: rebuild it from known fields only.
    const saved = lifecycle.sanitizeOperations(JSON.parse(sessionStorage.getItem(key) ?? '{}'), 'api');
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
  playback: injectedPlayback,
  fixtures: injectedFixtures,
  children,
}: {
  session: Session;
  onDisconnect: (reason?: string) => void;
  api?: ControlApi;
  playback?: PlaybackApi;
  fixtures?: PlaybackApi;
  children: ReactNode;
}) {
  const demo = session.mode === 'demo';
  const [api] = useState<ControlApi>(
    () =>
      injected ??
      (session.mode === 'demo' ? new MockControlApi() : new HttpControlApi(session.token)),
  );
  const [mock] = useState(() => new MockExtrasApi());
  const [fixtures] = useState<PlaybackApi>(() => {
    if (injectedFixtures) return injectedFixtures;
    // Fault injection is an explicit demo/test facility: API mode ignores the address-bar
    // parameters and exposes no test hook, so a real session can never be made to fail by a link.
    if (!demo) return new MockPlaybackApi();
    const { ttl, faults } = fixtureOptions();
    return new MockPlaybackApi(ttl, Date.now, faults);
  });
  // The test hook and the armed faults live exactly as long as the demo session: leaving demo
  // mode (sign-out, switching to a real API) removes the global and switches the adapter off.
  useEffect(() => {
    if (!demo || !(fixtures instanceof MockPlaybackApi)) return;
    const hooks = window as unknown as { __fixturePlayback?: MockPlaybackApi };
    fixtures.activate();
    hooks.__fixturePlayback = fixtures;
    return () => {
      fixtures.deactivate();
      if (hooks.__fixturePlayback === fixtures) delete hooks.__fixturePlayback;
    };
  }, [demo, fixtures]);
  const [playback] = useState<PlaybackApi>(
    () => injectedPlayback ?? (demo ? fixtures : new UnavailablePlaybackApi()),
  );
  const listRef = useRef<Channel[] | undefined>(undefined);

  const onError = useCallback(
    (error: unknown) => {
      if (error instanceof ApiError && error.status === 401) onDisconnect(error.message);
    },
    [onDisconnect],
  );
  const loadChannels = useCallback((signal: AbortSignal) => api.listChannels(signal), [api]);
  const channels = usePoll(loadChannels, CHANNEL_POLL_MS, onError);
  listRef.current = channels.data;
  const [monitoring] = useState<MonitoringApi>(() =>
    demo ? new MockMonitoringApi(mock) : new HttpMonitoringApi(api, () => listRef.current),
  );
  // Re-polls once the channel list is known or its size changes; telemetry is asked per channel.
  const known = channels.data?.length ?? 0;
  const loadMetrics = useCallback(
    (signal: AbortSignal) => (known || demo ? monitoring.channels(signal) : Promise.resolve(undefined)),
    [monitoring, known, demo],
  );
  const metrics = usePoll(loadMetrics, demo ? CHANNEL_POLL_MS : 10_000).data;

  const policy: lifecycle.IdPolicy = demo ? 'demo' : 'api';
  const storageKey = `kliper.operations.${session.mode}`;
  const [operations, setOperations] = useState<Operations>(() =>
    demo ? {} : restore(storageKey),
  );
  const current = useRef(operations);
  current.current = operations;
  useEffect(() => {
    if (!demo) sessionStorage.setItem(storageKey, JSON.stringify(lifecycle.sanitizeOperations(operations, policy)));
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
      const result = await lifecycle.submit(api, id, item, policy);
      // A newer request (Stop over a queued Start) must not be overwritten by an older answer.
      if (current.current[id]?.key === item.key) put(id, result);
      channels.refresh();
    },
    [api, put, channels.refresh, policy],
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
        const updated = await lifecycle.poll(api, item, policy);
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
  }, [api, pending, put, channels.refresh, policy]);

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
      monitoring,
      playback,
      fixtures,
      channels,
      adopt,
      metrics,
      operations,
      request,
      resend,
      dismiss,
      disconnect: () => onDisconnect(),
    }),
    [demo, api, mock, monitoring, playback, fixtures, channels, adopt, metrics, operations, request, resend, dismiss, onDisconnect],
  );
  return <Context.Provider value={value}>{children}</Context.Provider>;
}
