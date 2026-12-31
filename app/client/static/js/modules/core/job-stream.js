/**
 * job-stream.js — follow a background job over server-sent events, with polling as the fallback.
 *
 * watchJob(id, { onStatus, fallbackPoll }) opens `GET /api/jobs/{id}/events` (the same status body
 * the kind's own status route returns). `onStatus(body)` runs for every `status` event; the stream
 * is closed after the first body whose `status` is not `running` (an EventSource would otherwise
 * reconnect to the closed stream). `fallbackPoll()` runs once when there is no EventSource, or the
 * stream fails before its first event or is closed for good; callers pass their existing poll loop.
 * Returns `close()`, which stops the stream (it does not cancel a pending fallback loop).
 */

export function watchJob(id, { onStatus, fallbackPoll } = {}) {
  let es = null;
  let closed = false;
  let gotEvent = false;
  let fell = false;

  const close = () => {
    closed = true;
    if (es) { es.close(); es = null; }
  };
  const fallBack = () => {
    close();
    if (fell) return;
    fell = true;
    if (fallbackPoll) fallbackPoll();
  };

  if (typeof EventSource === 'undefined') {
    fallBack();
    return close;
  }
  try {
    es = new EventSource(`/api/jobs/${encodeURIComponent(id)}/events`);
  } catch {
    fallBack();
    return close;
  }
  es.addEventListener('status', (ev) => {
    if (closed) return;
    let body;
    try { body = JSON.parse(ev.data); } catch { return; }
    gotEvent = true;
    if (body && body.status !== 'running') close();
    if (onStatus) onStatus(body);
  });
  es.onerror = () => {
    if (closed) return;
    // Before the first event, or once the browser gave up reconnecting: poll instead.
    if (!gotEvent || (es && es.readyState === 2)) fallBack();
  };
  return close;
}
