import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AppRoutes } from '../src/App';
import { httpError, ApiError } from '../src/api/errors';
import { MockControlApi, seedChannels } from '../src/api/mock/control';
import type { ControlApi } from '../src/api/types';
import { Player } from '../src/components/Player';
import { SYNTHETIC_LIVE } from '../src/components/sources';
import { EngineProvider } from '../src/state/engine';
import type { Session } from '../src/state/session';

const attach = vi.hoisted(() => vi.fn());
vi.mock('../src/components/hlsEngine', () => ({ attachHls: attach }));

beforeEach(() => {
  attach.mockImplementation(() => () => {});
  vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue(undefined);
  vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {});
  sessionStorage.clear();
});
afterEach(cleanup);

function open(path: string, session: Session = { mode: 'demo' }, api?: ControlApi) {
  const onDisconnect = vi.fn();
  render(
    <MemoryRouter initialEntries={[path]}>
      <EngineProvider session={session} api={api} onDisconnect={onDisconnect}>
        <AppRoutes />
      </EngineProvider>
    </MemoryRouter>,
  );
  return { onDisconnect };
}

const apiSession: Session = { mode: 'api', token: 't' };
const tiles = () => screen.findAllByRole('article');

describe('dashboard', () => {
  it('shows all ten channels and marks demo data', async () => {
    open('/');
    expect(await tiles()).toHaveLength(10);
    expect(screen.getByText(/su izmišljeni/)).toBeDefined();
  });

  it('switches between 1, 4 and 10 channels', async () => {
    open('/');
    await tiles();
    const group = screen.getByRole('group', { name: 'Broj kanala u prikazu' });
    await userEvent.click(within(group).getByText('4'));
    expect(await tiles()).toHaveLength(4);
    await userEvent.selectOptions(screen.getByLabelText('Prikazani kanali'), '2');
    expect(await tiles()).toHaveLength(2);
    await userEvent.click(within(group).getByText('1'));
    expect(await tiles()).toHaveLength(1);
  });

  it('shows no invented measurements or video in API mode', async () => {
    open('/', apiSession, new MockControlApi());
    const [first] = await tiles();
    expect(within(first!).getByText('Signal n/d')).toBeDefined();
    expect(within(first!).getByText('Preview nije dostupan')).toBeDefined();
    expect(within(first!).queryByText(/kb\/s/)).toBeNull();
    expect(screen.queryByText('MOCK')).toBeNull();
    expect(attach).not.toHaveBeenCalled();
  });

  it('disconnects when the token is rejected', async () => {
    const api = new MockControlApi();
    vi.spyOn(api, 'listChannels').mockRejectedValue(httpError(401));
    const { onDisconnect } = open('/', apiSession, api);
    await waitFor(() => expect(onDisconnect).toHaveBeenCalled());
  });

  it('disables control and says so when polling fails', async () => {
    const api = new MockControlApi();
    const list = vi.spyOn(api, 'listChannels');
    vi.useFakeTimers();
    try {
      open('/', apiSession, api);
      await act(() => vi.advanceTimersByTimeAsync(10));
      list.mockRejectedValue(new ApiError(0, 'Nema odgovora od servisa.', 'unknown'));
      await act(() => vi.advanceTimersByTimeAsync(4100));
      expect(screen.getByText(/nisu aktuelni/)).toBeDefined();
      for (const button of screen.getAllByRole('button', { name: 'Stop' })) {
        expect((button as HTMLButtonElement).disabled).toBe(true);
      }
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('lifecycle controls', () => {
  it('holds an unknown outcome until the operator acts, reusing the key', async () => {
    const api = new MockControlApi();
    const lifecycle = vi
      .spyOn(api, 'lifecycle')
      .mockRejectedValue(new ApiError(0, 'Nema odgovora od servisa.', 'unknown'));
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    const channel = seedChannels()[0]!;
    open(`/channels/${channel.id}`, apiSession, api);
    await userEvent.click(await screen.findByRole('button', { name: 'Stop' }));
    await screen.findByText(/ISHOD NEPOZNAT/);
    expect((screen.getByRole('button', { name: 'Stop' }) as HTMLButtonElement).disabled).toBe(true);
    expect(lifecycle).toHaveBeenCalledTimes(1);
    await userEvent.click(screen.getByRole('button', { name: 'Ponovi isti zahtev' }));
    expect(lifecycle).toHaveBeenCalledTimes(2);
    expect(lifecycle.mock.calls[1]).toEqual(lifecycle.mock.calls[0]);
  });

  it('shows 501 as not performed', async () => {
    const api = new MockControlApi();
    vi.spyOn(api, 'lifecycle').mockRejectedValue(httpError(501));
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    open(`/channels/${seedChannels()[0]!.id}`, apiSession, api);
    await userEvent.click(await screen.findByRole('button', { name: 'Stop' }));
    expect(await screen.findByText(/Ništa nije pokrenuto/)).toBeDefined();
  });
});

describe('configuration', () => {
  it('saves with the edited revision and reports a stale one', async () => {
    const api = new MockControlApi();
    const replace = vi.spyOn(api, 'replaceConfig').mockRejectedValue(httpError(412));
    open(`/channels/${seedChannels()[1]!.id}`, apiSession, api);
    const name = await screen.findByLabelText('Naziv');
    await userEvent.clear(name);
    await userEvent.type(name, 'Novi naziv');
    await userEvent.click(screen.getByRole('button', { name: 'Sačuvaj konfiguraciju' }));
    expect(await screen.findByText(/u međuvremenu promenjena/)).toBeDefined();
    expect(replace.mock.calls[0]![2]).toBe(1);
    expect(replace.mock.calls[0]![1]).not.toHaveProperty('passphrase');
    expect((name as HTMLInputElement).value).toBe('Novi naziv');
  });

  it('starts with the revision a save just returned, before the next poll', async () => {
    const api = new MockControlApi();
    const channel = seedChannels()[8]!;
    const lifecycle = vi.spyOn(api, 'lifecycle');
    open(`/channels/${channel.id}`, apiSession, api);
    await userEvent.click(await screen.findByLabelText('Kanal omogućen'));
    vi.spyOn(api, 'listChannels').mockReturnValue(new Promise(() => {}));
    await userEvent.click(screen.getByRole('button', { name: 'Sačuvaj konfiguraciju' }));
    await screen.findByText(/revizija 2/);
    await userEvent.click(screen.getByRole('button', { name: 'Start' }));
    expect(lifecycle.mock.calls[0]![3]).toBe(2);
  });

  it('locks unsupported settings in API mode', async () => {
    open(`/channels/${seedChannels()[0]!.id}`, apiSession, new MockControlApi());
    expect(await screen.findByText(/ništa se ne šalje/)).toBeDefined();
    expect(screen.getByText('Arhiviranje').closest('fieldset')!.disabled).toBe(true);
  });
});

describe('DVR and monitoring', () => {
  it('labels DVR as a simulation in API mode and switches playback to Live', async () => {
    open('/dvr', apiSession, new MockControlApi());
    expect(screen.getByText(/SIMULACIJA/)).toBeDefined();
    await userEvent.click((await screen.findAllByRole('button', { name: 'Pusti' }))[0]!);
    expect(attach.mock.calls.at(-1)![1]).toBe('/synthetic/main/vod.m3u8');
    await userEvent.click(screen.getByRole('button', { name: 'Pređi na Live' }));
    expect(attach.mock.calls.at(-1)![1]).toBe('/synthetic/proxy/live.m3u8');
  });

  it('marks missing metrics unavailable in API mode', async () => {
    open('/monitoring/gpu', apiSession, new MockControlApi());
    expect(screen.getByText('Nije dostupno')).toBeDefined();
    expect(screen.queryByRole('img')).toBeNull();
  });
});

describe('player', () => {
  it('defaults to proxy and offers controls, errors and retry', async () => {
    attach.mockImplementation((_video, _url, onError: (m: string) => void) => {
      onError('manifestLoadError');
      return () => {};
    });
    render(<Player sources={SYNTHETIC_LIVE} title="t" />);
    expect(attach.mock.calls[0]![1]).toBe('/synthetic/proxy/live.m3u8');
    expect(screen.getByRole('alert').textContent).toContain('manifestLoadError');
    expect(screen.getByRole('status').textContent).toBe('Greška');
    await userEvent.click(screen.getByText('Pokušaj ponovo'));
    expect(attach).toHaveBeenCalledTimes(2);
    await userEvent.click(screen.getByText('Unmute'));
    expect(screen.getByText('Mute')).toBeDefined();
    await userEvent.selectOptions(screen.getByLabelText('Video izvor'), 'main');
    expect(attach.mock.calls.at(-1)![1]).toBe('/synthetic/main/live.m3u8');
    fireEvent.playing(screen.getByLabelText('t'));
  });
});
