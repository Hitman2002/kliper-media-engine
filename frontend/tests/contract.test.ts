// @vitest-environment node
/** Fails when the frontend drifts from the committed OpenAPI document. */
import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { seedChannels, status } from '../src/api/mock/control';
import { toForm, toWrite } from '../src/domain/configForm';

interface Schema {
  properties: Record<string, { enum?: string[]; minimum?: number; maximum?: number }>;
  required?: string[];
}
const openapi = JSON.parse(
  readFileSync(new URL('../../docs/openapi.json', import.meta.url), 'utf8'),
) as { paths: Record<string, Record<string, unknown>>; components: { schemas: Record<string, Schema> } };
const schema = (name: string) => openapi.components.schemas[name]!;
const keys = (value: object) => Object.keys(value).sort();

describe('OpenAPI contract', () => {
  it('has every route the REST client calls', () => {
    const base = '/api/v1/channels';
    const routes: [string, string][] = [
      ['get', base],
      ['post', base],
      ['get', `${base}/{channel_id}`],
      ['put', `${base}/{channel_id}/configuration`],
      ['get', `${base}/{channel_id}/telemetry`],
      ['post', `${base}/{channel_id}/start`],
      ['post', `${base}/{channel_id}/stop`],
      ['get', '/api/v1/operations/{operation_id}'],
      ['get', '/health/live'],
      ['get', '/health/ready'],
    ];
    for (const [method, path] of routes) {
      expect(openapi.paths[path]?.[method], `${method} ${path}`).toBeDefined();
    }
  });

  it('sends exactly the fields PUT requires', () => {
    expect(keys(toWrite(toForm()))).toEqual([...schema('ConfigReplace').required!].sort());
  });

  it('mirrors Status, Channel and Config', () => {
    const [channel] = seedChannels();
    expect(keys(status())).toEqual(keys(schema('Status').properties));
    expect(keys(channel!)).toEqual(keys(schema('Channel').properties));
    expect(keys(channel!.configuration)).toEqual(keys(schema('Config').properties));
  });

  it('keeps the same enumerations and latency limits', () => {
    const config = schema('Config').properties;
    expect(config.mode!.enum).toEqual(['caller', 'listener']);
    expect(config.stream_id_policy!.enum).toEqual(['disabled', 'optional', 'required']);
    expect(config.latency_ms).toMatchObject({ minimum: 20, maximum: 8000 });
  });
});
