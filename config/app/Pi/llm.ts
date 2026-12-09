import type { ExtensionAPI } from '@earendil-works/pi-coding-agent';

// Choosing a local model in /model loads it; leaving pi stops it (done host-side by pi.py).
// Ctrl+P cycling and startup do not load anything: the first message loads the model instead.
export default function (pi: ExtensionAPI) {
 pi.on('model_select', async (event, ctx) => {
  if (event.model.provider !== 'local' || event.source !== 'set') return;
  const preset = event.model.id;
  ctx.ui.setStatus('llm', 'loading ' + preset + '...');
  // Not awaited: pi stays usable, and a message sent meanwhile simply waits for the same load.
  (async () => {
   const response = await fetch('http://127.0.0.1:18080/llm/start', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + (process.env.PI_GATEWAY_TOKEN ?? '') },
    body: JSON.stringify({ preset }),
   });
   if (!response.ok || !response.body) throw new Error((await response.text()) || response.statusText);
   const reader = response.body.getReader();
   const decoder = new TextDecoder();
   let text = '', pending = '';
   for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    const chunk = decoder.decode(value, { stream: true });
    text += chunk;
    pending += chunk;
    const lines = pending.split('\n');
    pending = lines.pop() ?? '';
    const last = lines.filter((line) => line.trim()).pop();
    if (last) ctx.ui.setStatus('llm', preset + ': ' + last);
   }
   if (/FAILED/.test(text)) throw new Error(text.trim());
   ctx.ui.notify(preset + ' is ready.', 'info');
  })()
   .catch((error) => ctx.ui.notify(String((error as Error).message ?? error), 'error'))
   .finally(() => ctx.ui.setStatus('llm', undefined));
 });
}
