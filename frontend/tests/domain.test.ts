import { describe, expect, it, vi } from 'vitest';
import { httpError } from '../src/api/errors';
import { MockControlApi, seedChannels, status } from '../src/api/mock/control';
import type { ControlApi } from '../src/api/types';
import { processIndicator } from '../src/domain/channelStatus';
import { toForm, toWrite, validate } from '../src/domain/configForm';
import { canRequest, poll, submit, type Tracked } from '../src/domain/lifecycle';
import { livePlaylist, SEGMENT_SECONDS } from '../scripts/synthetic-live';

const KEY = '0b8f3c52-1d7e-4a96-b3c4-5e6f7a8b9c01';
const OP = '3f2b8c1e-9a4d-4e57-8b21-0c6d5e7f1a90';
const request = { action: 'start' as const, key: KEY, revision: 1 };

describe('channel status', () => {
  it('does not show an unreliable channel as healthy', () => {
    const value = status({
      desired_state: 'running',
      observed_state: 'unknown',
      reliable: false,
      last_confirmed_state: 'listening',
    });
    expect(processIndicator(value)).toMatchObject({ tone: 'warning', label: 'Nepouzdano' });
  });

  it('puts quarantine and a stale UI above everything else', () => {
    expect(processIndicator(status({ quarantined: true })).tone).toBe('critical');
    expect(processIndicator(status(), true).label).toBe('Zastareo prikaz');
  });

  it('flags a desired and observed mismatch', () => {
    expect(processIndicator(status({ desired_state: 'running' })).tone).toBe('serious');
  });
});

describe('lifecycle tracking', () => {
  it('keeps 202 as accepted, not as running', async () => {
    const api = { lifecycle: async () => ({ operation_id: OP, status_url: '' }) };
    const tracked = await submit(api as unknown as ControlApi, 'c', request);
    expect(tracked).toMatchObject({ phase: 'accepted', operationState: 'queued' });
  });

  it('marks unanswered requests unknown and definite refusals rejected', async () => {
    const failing = (error: Error) =>
      ({ lifecycle: () => Promise.reject(error) }) as unknown as ControlApi;
    expect((await submit(failing(new TypeError('x')), 'c', request)).phase).toBe('unknown');
    expect((await submit(failing(httpError(501)), 'c', request)).phase).toBe('rejected');
  });

  it('blocks a second request while one is pending or unknown', () => {
    const item = (phase: Tracked['phase']): Tracked => ({ ...request, phase });
    expect(canRequest('start', item('accepted'))).toBe(false);
    expect(canRequest('stop', item('accepted'))).toBe(true);
    expect(canRequest('start', item('unknown'))).toBe(false);
    expect(canRequest('stop', item('unknown'))).toBe(false);
    expect(canRequest('start', item('rejected'))).toBe(true);
  });

  it('finishes only on a terminal operation state and survives poll errors', async () => {
    const operation = vi.fn().mockRejectedValueOnce(httpError(503));
    operation.mockResolvedValueOnce({ state: 'claimed' }).mockResolvedValueOnce({ state: 'failed' });
    const api = { operation } as unknown as ControlApi;
    let tracked: Tracked = { ...request, phase: 'accepted', operationId: OP };
    tracked = await poll(api, tracked);
    expect(tracked.phase).toBe('accepted');
    tracked = await poll(api, tracked);
    expect(tracked.phase).toBe('accepted');
    tracked = await poll(api, tracked);
    expect(tracked).toMatchObject({ phase: 'finished', operationState: 'failed' });
  });

  it('returns the same operation for a repeated key in the demo mock', async () => {
    const api = new MockControlApi(seedChannels(), () => 0);
    const id = (await api.listChannels())[8]!.id;
    const channel = await api.getChannel(id);
    await api.replaceConfig(id, { ...channel.configuration, enabled: true }, 1);
    const first = await api.lifecycle(id, 'start', 'same', 2);
    const second = await api.lifecycle(id, 'start', 'same', 2);
    expect(second.operation_id).toBe(first.operation_id);
    expect((await api.getChannel(id)).status.reliable).toBe(false);
  });
});

describe('configuration form', () => {
  const [listener, , caller] = seedChannels();

  it('round-trips a stored configuration without a passphrase field', () => {
    for (const channel of [listener!, caller!]) {
      const body = toWrite(toForm(channel.configuration));
      expect(body).toEqual(channel.configuration);
      expect('passphrase' in body).toBe(false);
    }
  });

  it('nulls fields of the other mode when the mode changes', () => {
    const body = toWrite({
      ...toForm(listener!.configuration),
      mode: 'caller',
      remote_host: '127.0.0.1',
      remote_port: '9000',
    });
    expect(body).toMatchObject({ allowed_cidrs: [], expected_stream_id: null, remote_port: 9000 });
  });

  it('sends null to clear and a value to replace the passphrase', () => {
    const form = toForm(listener!.configuration);
    expect(toWrite({ ...form, passphrase_action: 'clear' }).passphrase).toBeNull();
    expect(
      toWrite({ ...form, passphrase_action: 'set', passphrase: '0123456789' }).passphrase,
    ).toBe('0123456789');
  });

  it('mirrors backend limits', () => {
    const errors = validate(
      {
        ...toForm(),
        name: ' ',
        bind_port: '80',
        latency_ms: '9000',
        allowed_cidrs: '0.0.0.0/0',
        passphrase_action: 'set',
        passphrase: 'short',
      },
      false,
    );
    expect(Object.keys(errors).sort()).toEqual(
      ['allow_public_cidr', 'bind_port', 'latency_ms', 'name', 'passphrase'].sort(),
    );
    expect(validate({ ...toForm(), name: 'ok' }, true)).toEqual({});
  });
});

describe('synthetic live playlist', () => {
  it('slides with time and marks the loop boundary', () => {
    const at = (segment: number) => livePlaylist(segment * SEGMENT_SECONDS * 1000);
    expect(at(100)).toContain('#EXT-X-MEDIA-SEQUENCE:95');
    expect(at(101)).toContain('#EXT-X-MEDIA-SEQUENCE:96');
    expect(at(120)).toContain('#EXT-X-DISCONTINUITY\n');
    expect(at(120)).not.toContain('#EXT-X-ENDLIST');
  });
});
