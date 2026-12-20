/** Start/Stop with the state of the asynchronous operation. */
import type { Channel, LifecycleAction } from '../api/types';
import { canRequest, describe } from '../domain/lifecycle';
import { useEngine } from '../state/engine';

export function LifecycleControls({ channel }: { channel: Channel }) {
  const { operations, request, resend, dismiss, channels } = useEngine();
  const tracked = operations[channel.id];
  const { status, configuration } = channel;
  const blocked = status.quarantined || channels.stale;

  const run = (action: LifecycleAction) => {
    if (action === 'stop' && !window.confirm(`Zaustaviti kanal „${configuration.name}”?`)) return;
    request(channel, action);
  };

  return (
    <div className="lifecycle">
      <div className="button-row">
        <button
          className="primary"
          onClick={() => run('start')}
          disabled={
            blocked ||
            !canRequest('start', tracked) ||
            !configuration.enabled ||
            status.desired_state === 'running'
          }
        >
          Start
        </button>
        <button onClick={() => run('stop')} disabled={channels.stale || !canRequest('stop', tracked)}>
          Stop
        </button>
      </div>
      {tracked && (
        <div className={`operation operation-${tracked.phase}`} role="status">
          <span>{describe(tracked)}</span>
          {tracked.operationId && (
            <code title={tracked.operationId}>ID {tracked.operationId.slice(0, 8)}</code>
          )}
          {tracked.message && tracked.phase === 'accepted' && <span>{tracked.message}</span>}
          {tracked.phase === 'unknown' && (
            <div className="button-row">
              <button onClick={() => resend(channel.id)}>Ponovi isti zahtev</button>
              <button onClick={() => dismiss(channel.id)}>Proverio sam stanje</button>
            </div>
          )}
          {(tracked.phase === 'rejected' || tracked.phase === 'finished') && (
            <button onClick={() => dismiss(channel.id)}>Zatvori</button>
          )}
        </div>
      )}
    </div>
  );
}
