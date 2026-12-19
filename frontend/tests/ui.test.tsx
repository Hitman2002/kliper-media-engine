import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AppRoutes } from '../src/App';
import { httpError, ApiError } from '../src/api/errors';
import { MockControlApi, seedChannels } from '../src/api/mock/control';
import type { ControlApi } from '../src/api/types';
import { EngineProvider } from '../src/state/engine';
import type { Session } from '../src/state/session';

const attach = vi.hoisted(() => vi.fn());
vi.mock('../src/components/hlsEngine', () => ({ attachHls: attach }));

beforeEach(() => {
  attach.mockImplementation(() => ({ destroy() {} }));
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
    await waitFor(() =>
      expect(attach.mock.calls.at(-1)![1]).toMatch(/^\/synthetic\/signed\/\d+\.[0-9a-f]{8}\/proxy\/vod\.m3u8$/),
    );
    await userEvent.click(screen.getByRole('button', { name: 'Pređi na Live' }));
    await waitFor(() => expect(attach.mock.calls.at(-1)![1]).toContain('/proxy/live.m3u8'));
  });

  it('marks missing metrics unavailable in API mode', async () => {
    open('/monitoring/gpu', apiSession, new MockControlApi());
    expect((await screen.findAllByText('n/d')).length).toBeGreaterThan(0);
    expect(screen.queryByRole('img')).toBeNull();
    expect(screen.queryByText(/\d+ %/)).toBeNull();
  });
});

describe('acceptance: monitoring without invented values', () => {
  it('shows n/d with the backend reason for every metric in API mode', async () => {
    open('/', apiSession, new MockControlApi());
    const [first] = await tiles();
    await waitFor(() =>
      expect(
        within(first!).getAllByText('n/d').some((e) => e.dataset.unavailable === 'supervisor_not_connected'),
      ).toBe(true),
    );
    for (const label of ['Ulaz', 'Izlaz (Proxy)', 'RTT', 'Gubitak', 'Retransmisije', 'Video', 'Audio', 'Rad kanala', 'Reconnect']) {
      const row = within(first!).getByText(label).closest('div')!;
      expect(row.textContent).toContain('n/d');
      expect(row.textContent).not.toMatch(/\d/);
    }
  });

  it('lists SRT statistics as unavailable and asks telemetry for each channel', async () => {
    const api = new MockControlApi();
    const telemetry = vi.spyOn(api, 'telemetry');
    open('/monitoring/srt', apiSession, api);
    await waitFor(() => expect(telemetry).toHaveBeenCalledTimes(10));
    expect(screen.getByText(/available=false/)).toBeDefined();
    const rows = within(screen.getByRole('table')).getAllByRole('row').slice(1);
    expect(rows).toHaveLength(10);
    for (const row of rows) expect(row.textContent).not.toMatch(/kb\/s|\d+ ms/);
  });

  it('shows demo readings only in demo mode', async () => {
    open('/monitoring/srt');
    await waitFor(() => expect(screen.getAllByText('Prisutan').length).toBe(5));
  });
});

describe('acceptance: caller and listener configuration', () => {
  const fill = async (label: string | RegExp, value: string) =>
    userEvent.type(await screen.findByLabelText(label), value);

  it('creates a Caller channel with remote host and port', async () => {
    const api = new MockControlApi();
    vi.spyOn(api, 'listChannels').mockResolvedValue(seedChannels().slice(0, 2));
    const create = vi.spyOn(api, 'createChannel');
    open('/channels/new?slot=3', apiSession, api);
    await fill('Naziv', 'Caller kanal');
    await userEvent.selectOptions(await screen.findByLabelText('SRT režim'), 'caller');
    await fill('Udaljeni host / IP', '10.20.30.40');
    await fill('Udaljeni port', '9000');
    await userEvent.click(await screen.findByRole('button', { name: 'Kreiraj kanal' }));
    await waitFor(() => expect(create).toHaveBeenCalled());
    const body = create.mock.calls[0]![0];
    expect(body).toMatchObject({
      slot: 3,
      name: 'Caller kanal',
      mode: 'caller',
      remote_host: '10.20.30.40',
      remote_port: 9000,
    });
    expect(body.bind_port).toBeNull();
  });

  it('creates a Listener channel with a local port and ACL', async () => {
    const api = new MockControlApi();
    vi.spyOn(api, 'listChannels').mockResolvedValue(seedChannels().slice(0, 2));
    const create = vi.spyOn(api, 'createChannel');
    open('/channels/new?slot=4', apiSession, api);
    await fill('Naziv', 'Listener kanal');
    await userEvent.selectOptions(await screen.findByLabelText('SRT režim'), 'listener');
    await fill(/^Lokalni port/, '11023');
    await userEvent.click(await screen.findByRole('button', { name: 'Kreiraj kanal' }));
    await waitFor(() => expect(create).toHaveBeenCalled());
    expect(create.mock.calls[0]![0]).toMatchObject({
      slot: 4,
      mode: 'listener',
      bind_port: 11023,
      remote_host: null,
      remote_port: null,
    });
  });

  it('refuses a Caller without a remote host before sending anything', async () => {
    const api = new MockControlApi();
    vi.spyOn(api, 'listChannels').mockResolvedValue([]);
    const create = vi.spyOn(api, 'createChannel');
    open('/channels/new?slot=5', apiSession, api);
    await fill('Naziv', 'Bez hosta');
    await userEvent.selectOptions(await screen.findByLabelText('SRT režim'), 'caller');
    await userEvent.click(await screen.findByRole('button', { name: 'Kreiraj kanal' }));
    expect(create).not.toHaveBeenCalled();
    expect(await screen.findAllByText(/host/i)).not.toHaveLength(0);
  });
});

describe('acceptance: Start/Stop, status change and error', () => {
  it('shows desired and observed state apart and the operation result', async () => {
    const api = new MockControlApi();
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    const channel = seedChannels()[0]!;
    open(`/channels/${channel.id}`, apiSession, api);
    expect(await screen.findByText('Željeno stanje')).toBeDefined();
    expect(screen.getByText('Opaženo stanje')).toBeDefined();
    await userEvent.click(await screen.findByRole('button', { name: 'Stop' }));
    await screen.findByText(/Ishod još nije potvrđen/);
  });

  it('reports an unreachable service and keeps lifecycle blocked', async () => {
    const api = new MockControlApi();
    vi.spyOn(api, 'lifecycle').mockRejectedValue(new ApiError(503, 'Servis nije dostupan.', 'unknown'));
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    open(`/channels/${seedChannels()[0]!.id}`, apiSession, api);
    await userEvent.click(await screen.findByRole('button', { name: 'Stop' }));
    await screen.findByText(/ISHOD NEPOZNAT/);
    expect((screen.getByRole('button', { name: 'Stop' }) as HTMLButtonElement).disabled).toBe(true);
  });
});
