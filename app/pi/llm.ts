import type { ExtensionAPI } from '@earendil-works/pi-coding-agent';

// /llm replaces the old `llm` shell command. Everything runs on the host through the gateway;
// choosing a model with /model needs no command, the first message loads it.
const BASE = 'http://127.0.0.1:18080/llm/';
const USAGE = 'Usage: /llm status | stop | update [models] | start PRESET | dry-run PRESET | presets';

async function call(action: string, body?: object, onLine?: (line: string) => void): Promise<string> {
 const response = await fetch(BASE + action, {
  method: body === undefined ? 'GET' : 'POST',
  headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + (process.env.PI_GATEWAY_TOKEN ?? '') },
  body: body === undefined ? undefined : JSON.stringify(body),
 });
 if (!response.ok || !response.body) throw new Error(await response.text() || response.statusText);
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
  for (const line of lines) if (line.trim()) onLine?.(line);
 }
 return text.trim();
}

export default function (pi: ExtensionAPI) {
 pi.registerCommand('llm', {
  description: 'Manage the local model server: status, stop, update, start PRESET, dry-run PRESET, presets',
  getArgumentCompletions: async (prefix: string) => {
   const words = prefix.split(/\s+/);
   let items: string[];
   if (words.length <= 1) items = ['status', 'stop', 'update', 'start', 'dry-run', 'presets'];
   else if (words[0] === 'start' || words[0] === 'dry-run') {
    try { items = JSON.parse(await call('profiles', {})).presets.map((name: string) => words[0] + ' ' + name); } catch { return null; }
   } else if (words[0] === 'update') items = ['update models'];
   else return null;
   const matches = items.filter((item) => item.startsWith(prefix)).map((item) => ({ value: item, label: item }));
   return matches.length ? matches : null;
  },
  handler: async (args, ctx) => {
   const [action, argument] = args.trim().split(/\s+/);
   const progress = (line: string) => ctx.ui.setStatus('llm', line);
   try {
    if (action === 'presets') {
     const info = JSON.parse(await call('profiles', {}));
     ctx.ui.notify((info.current ? 'Running: ' + info.current + '\n' : 'Nothing running.\n') + 'Pick a preset with /model; the first message loads it.', 'info');
    } else if (action === 'status' || action === 'stop' || action === 'update' || action === 'start' || action === 'dry-run') {
     if ((action === 'start' || action === 'dry-run') && !argument) throw new Error(USAGE);
     const body = action === 'start' || action === 'dry-run' ? { preset: argument } : action === 'update' ? { models: argument === 'models' } : {};
     const output = await call(action, body, progress);
     const failed = /FAILED/.test(output);
     ctx.ui.notify(output || 'Done.', failed ? 'error' : 'info');
    } else ctx.ui.notify(USAGE, 'info');
   } catch (error) {
    ctx.ui.notify(String((error as Error).message ?? error), 'error');
   } finally {
    ctx.ui.setStatus('llm', undefined);
   }
  },
 });
}
