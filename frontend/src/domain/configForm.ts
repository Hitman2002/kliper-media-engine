/** Form model of the channel configuration with the same invariants as control_plane/models.py. */
import type { Config, ConfigWrite, Mode, StreamIdPolicy } from '../api/types';

export interface ConfigFormValues {
  name: string;
  enabled: boolean;
  mode: Mode;
  bind_host: string;
  bind_port: string;
  remote_host: string;
  remote_port: string;
  stream_id_policy: StreamIdPolicy;
  expected_stream_id: string;
  outgoing_stream_id: string;
  latency_ms: string;
  allowed_cidrs: string;
  allow_public_cidr: boolean;
  passphrase_action: 'keep' | 'set' | 'clear';
  passphrase: string;
}

export type FormErrors = Partial<Record<keyof ConfigFormValues, string>>;

export function toForm(config?: Config): ConfigFormValues {
  return {
    name: config?.name ?? '',
    enabled: config?.enabled ?? false,
    mode: config?.mode ?? 'listener',
    bind_host: config?.bind_host ?? '127.0.0.1',
    bind_port: config?.bind_port?.toString() ?? '',
    remote_host: config?.remote_host ?? '',
    remote_port: config?.remote_port?.toString() ?? '',
    stream_id_policy: config?.stream_id_policy ?? 'disabled',
    expected_stream_id: config?.expected_stream_id ?? '',
    outgoing_stream_id: config?.outgoing_stream_id ?? '',
    latency_ms: (config?.latency_ms ?? 120).toString(),
    allowed_cidrs: (config ? config.allowed_cidrs : ['127.0.0.1/32']).join('\n'),
    allow_public_cidr: config?.allow_public_cidr ?? false,
    passphrase_action: 'keep',
    passphrase: '',
  };
}

const cidrList = (value: string) => value.split(/[\s,]+/).filter(Boolean);
const utf8 = (value: string) => new TextEncoder().encode(value).length;
// eslint-disable-next-line no-control-regex
const CONTROL = /[\x00-\x1f\x7f]/;
const HOST_LABEL = /^[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?$/;

function integer(value: string, min: number, max: number): boolean {
  return /^[0-9]+$/.test(value.trim()) && Number(value) >= min && Number(value) <= max;
}

function ipv4(value: string): boolean {
  const parts = value.split('.');
  return parts.length === 4 && parts.every((p) => /^(0|[1-9][0-9]{0,2})$/.test(p) && +p <= 255);
}

export function validate(form: ConfigFormValues, creating: boolean): FormErrors {
  const errors: FormErrors = {};
  if (!form.name.trim() || form.name.length > 80 || CONTROL.test(form.name)) {
    errors.name = 'Naziv je obavezan, do 80 znakova, bez kontrolnih znakova.';
  }
  if (!ipv4(form.bind_host)) errors.bind_host = 'Unesite IPv4 adresu.';
  if (!(creating && form.bind_port === '') && !integer(form.bind_port, 1024, 65535)) {
    errors.bind_port = 'Port 1024–65535.';
  }
  if (!integer(form.latency_ms, 20, 8000)) errors.latency_ms = 'Latency 20–8000 ms.';
  if (form.mode === 'caller') {
    const host = form.remote_host.replace(/\.$/, '');
    if (!host || host.length > 253 || !host.split('.').every((l) => HOST_LABEL.test(l))) {
      errors.remote_host = 'Unesite ispravan udaljeni host ili IP.';
    }
    if (!integer(form.remote_port, 1, 65535)) errors.remote_port = 'Port 1–65535.';
    if (utf8(form.outgoing_stream_id) > 512) errors.outgoing_stream_id = 'Najviše 512 bajtova.';
  } else {
    const cidrs = cidrList(form.allowed_cidrs);
    const valid = cidrs.every((c) => {
      const [address, prefix, extra] = c.split('/');
      return extra === undefined && ipv4(address ?? '') && integer(prefix ?? '', 0, 32);
    });
    if (!valid || cidrs.length > 32) errors.allowed_cidrs = 'Do 32 IPv4 CIDR unosa.';
    else if (form.allow_public_cidr !== cidrs.some((c) => c.endsWith('/0'))) {
      errors.allow_public_cidr = 'Mreža /0 i izričita potvrda javnog pristupa moraju ići zajedno.';
    }
    if (form.stream_id_policy !== 'disabled') {
      const size = utf8(form.expected_stream_id);
      if (size < 1 || size > 512) errors.expected_stream_id = 'Očekivani Stream ID: 1–512 bajtova.';
    }
  }
  if (form.passphrase_action === 'set') {
    const size = utf8(form.passphrase);
    if (size < 10 || size > 79 || CONTROL.test(form.passphrase)) {
      errors.passphrase = 'Passphrase: 10–79 bajtova u jednom redu.';
    }
  }
  return errors;
}

/** Full public configuration as required by PUT. Fields of the other SRT mode are nulled. */
export function toWrite(form: ConfigFormValues): ConfigWrite {
  const caller = form.mode === 'caller';
  const policy = caller ? 'disabled' : form.stream_id_policy;
  const body: ConfigWrite = {
    name: form.name,
    enabled: form.enabled,
    mode: form.mode,
    bind_host: form.bind_host,
    bind_port: form.bind_port === '' ? null : Number(form.bind_port),
    remote_host: caller ? form.remote_host : null,
    remote_port: caller ? Number(form.remote_port) : null,
    stream_id_policy: policy,
    expected_stream_id: policy === 'disabled' ? null : form.expected_stream_id,
    outgoing_stream_id: caller && form.outgoing_stream_id ? form.outgoing_stream_id : null,
    latency_ms: Number(form.latency_ms),
    allowed_cidrs: caller ? [] : cidrList(form.allowed_cidrs),
    allow_public_cidr: caller ? false : form.allow_public_cidr,
  };
  if (form.passphrase_action === 'set') body.passphrase = form.passphrase;
  if (form.passphrase_action === 'clear') body.passphrase = null;
  return body;
}
