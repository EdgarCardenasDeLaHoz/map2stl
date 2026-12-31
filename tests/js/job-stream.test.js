import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { watchJob } from '../../app/client/static/js/modules/core/job-stream.js';

class FakeEventSource {
  static last = null;
  constructor(url) {
    this.url = url;
    this.readyState = 0;
    this.listeners = {};
    this.closed = false;
    FakeEventSource.last = this;
  }
  addEventListener(name, fn) { this.listeners[name] = fn; }
  close() { this.closed = true; this.readyState = 2; }
  emit(body) { this.listeners.status({ data: JSON.stringify(body) }); }
}

describe('watchJob', () => {
  beforeEach(() => { vi.stubGlobal('EventSource', FakeEventSource); });
  afterEach(() => { vi.unstubAllGlobals(); FakeEventSource.last = null; });

  it('opens the job events URL and feeds status events to onStatus', () => {
    const onStatus = vi.fn();
    watchJob('abc 1', { onStatus, fallbackPoll: vi.fn() });
    expect(FakeEventSource.last.url).toBe('/api/jobs/abc%201/events');
    FakeEventSource.last.emit({ status: 'running', progress: 10 });
    FakeEventSource.last.emit({ status: 'running', progress: 20 });
    expect(onStatus).toHaveBeenCalledTimes(2);
    expect(FakeEventSource.last.closed).toBe(false);
  });

  it('closes the stream after a terminal status', () => {
    const onStatus = vi.fn();
    watchJob('a', { onStatus });
    FakeEventSource.last.emit({ status: 'done' });
    expect(onStatus).toHaveBeenCalledWith({ status: 'done' });
    expect(FakeEventSource.last.closed).toBe(true);
  });

  it('calls the fallback poll once when the stream errors before any event', () => {
    const fallbackPoll = vi.fn();
    watchJob('a', { onStatus: vi.fn(), fallbackPoll });
    const es = FakeEventSource.last;
    es.onerror();
    es.onerror();
    expect(fallbackPoll).toHaveBeenCalledTimes(1);
    expect(es.closed).toBe(true);
  });

  it('lets the browser reconnect after an error mid-stream', () => {
    const fallbackPoll = vi.fn();
    watchJob('a', { onStatus: vi.fn(), fallbackPoll });
    const es = FakeEventSource.last;
    es.emit({ status: 'running' });
    es.readyState = 0;
    es.onerror();
    expect(fallbackPoll).not.toHaveBeenCalled();
    es.readyState = 2;
    es.onerror();
    expect(fallbackPoll).toHaveBeenCalledTimes(1);
  });

  it('falls back immediately when EventSource is missing', () => {
    vi.unstubAllGlobals();
    vi.stubGlobal('EventSource', undefined);
    const fallbackPoll = vi.fn();
    watchJob('a', { onStatus: vi.fn(), fallbackPoll });
    expect(fallbackPoll).toHaveBeenCalledTimes(1);
  });

  it('close() closes the source and silences later events', () => {
    const onStatus = vi.fn();
    const close = watchJob('a', { onStatus });
    const es = FakeEventSource.last;
    close();
    expect(es.closed).toBe(true);
    es.emit({ status: 'running' });
    expect(onStatus).not.toHaveBeenCalled();
  });
});
