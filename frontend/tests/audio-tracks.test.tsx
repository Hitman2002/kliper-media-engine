import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MockPlaybackApi } from '../src/api/mock/playback';
import type { PlaybackRequest } from '../src/api/playback';
import { audioKey, type AttachHls, type AudioOption } from '../src/components/hlsEngine';
import { Player } from '../src/components/Player';

const dvr: PlaybackRequest = { kind: 'proxy-dvr', sessionId: 'dvr-0001' };
const TRACKS = ['Traka 1', 'Traka 2'];

/** An engine that offers two audio tracks and records which one is selected on each stream. */
function engine() {
  const streams: { selected: string; select: ReturnType<typeof vi.fn>; report: (o: AudioOption[]) => void }[] = [];
  const attach: AttachHls = (_video, _url, { onAudio }) => {
    const stream = { selected: TRACKS[0]!, select: vi.fn(), report: (o: AudioOption[]) => onAudio?.(o) };
    stream.select.mockImplementation((key: string) => {
      stream.selected = key;
      stream.report(offer(key));
    });
    streams.push(stream);
    return { destroy: () => {}, selectAudio: stream.select };
  };
  const offer = (selected: string): AudioOption[] =>
    TRACKS.map((t) => ({ key: audioKey(t, undefined, 0), label: t, selected: t === selected }));
  return { attach, streams, offer };
}

const mount = (attach: AttachHls, compact = false) =>
  render(<Player request={dvr} playback={new MockPlaybackApi(60)} title="t" compact={compact} attach={attach} />);
const flush = () => act(async () => void (await vi.advanceTimersByTimeAsync(10)));

beforeEach(() => vi.useFakeTimers({ now: new Date('2026-12-24T10:00:00Z') }));
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('audio track selection', () => {
  it('offers no choice before the stream reports two tracks, and none for one', async () => {
    const e = engine();
    mount(e.attach);
    await flush();
    expect(screen.queryByLabelText('Audio traka')).toBeNull();
    act(() => e.streams[0]!.report([{ key: 'a', label: 'A', selected: true }]));
    expect(screen.queryByLabelText('Audio traka')).toBeNull();
  });

  it('lists every track, marks the playing one and switches on request', async () => {
    const e = engine();
    mount(e.attach);
    await flush();
    act(() => e.streams[0]!.report(e.offer('Traka 1')));
    const select = screen.getByLabelText('Audio traka') as HTMLSelectElement;
    expect([...select.options].map((o) => o.text)).toEqual(TRACKS);
    expect(select.value).toBe('Traka 1');
    fireEvent.change(select, { target: { value: 'Traka 2' } });
    expect(e.streams[0]!.select).toHaveBeenCalledWith('Traka 2');
    expect((screen.getByLabelText('Audio traka') as HTMLSelectElement).value).toBe('Traka 2');
  });

  it('keeps the operator choice when the stream is replaced', async () => {
    const e = engine();
    mount(e.attach);
    await flush();
    act(() => e.streams[0]!.report(e.offer('Traka 1')));
    fireEvent.change(screen.getByLabelText('Audio traka'), { target: { value: 'Traka 2' } });
    // Silent renewal replaces the stream; the new one starts on the default track and reports it.
    await act(async () => void (await vi.advanceTimersByTimeAsync(120_000)));
    expect(e.streams.length).toBeGreaterThan(1);
    const next = e.streams.at(-1)!;
    act(() => next.report(e.offer('Traka 1')));
    expect(next.select).toHaveBeenCalledWith('Traka 2');
  });

  it('shows no selector in the compact tile', async () => {
    const e = engine();
    mount(e.attach, true);
    await flush();
    act(() => e.streams[0]!.report(e.offer('Traka 1')));
    expect(screen.queryByLabelText('Audio traka')).toBeNull();
  });
});
