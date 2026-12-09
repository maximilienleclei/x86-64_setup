import type { ExtensionAPI } from '@earendil-works/pi-coding-agent';

// Pi Remote: shows this desktop session on the phone. The gateway (the only
// thing the sandbox reaches) checks this session's capability, ignores the
// sessions Pi Remote started itself, and relays to the hub: the session's
// history and events out, the phone's messages and Stop back in. Nothing is
// sent when the hub doesn't answer.
export default function(pi: ExtensionAPI) {
 const token = process.env.PI_GATEWAY_TOKEN ?? '';
 const base = 'http://127.0.0.1:18080/mirror/';
 const headers = {'Content-Type': 'application/json', Authorization: 'Bearer ' + token};
 let live = false, polling = false, timer: ReturnType<typeof setTimeout> | undefined;
 let queue: unknown[] = [];
 let context: any;
 const sleep = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));
 const post = (op: string, body: unknown) =>
  fetch(base + op, {method: 'POST', headers, body: JSON.stringify(body)}).then(r => r.status).catch(() => 0);

 async function start() {
  if (!token || !context) return;
  const messages = context.sessionManager.getBranch()
   .filter((entry: any) => entry.type === 'message').map((entry: any) => entry.message);
  live = await post('start', {cwd: context.cwd, model: context.model?.id ?? '', messages}) === 200;
  if (live && !polling) poll();
 }

 async function flush() {
  timer = undefined;
  const events = queue; queue = [];
  if (!live || !events.length) return;
  // The hub restarted and forgot this session: introduce it again.
  if (await post('events', {events}) === 404) await start();
 }

 function push(event: any) {
  if (!live) return;
  // A streaming update carries the whole message; the hub needs only the delta.
  queue.push(event.type === 'message_update' ? {type: event.type, assistantMessageEvent: event.assistantMessageEvent} : event);
  if (!timer) timer = setTimeout(flush, 250);
 }

 async function poll() {
  polling = true;
  while (live) {
   try {
    const response = await fetch(base + 'inbox', {headers});
    if (response.status === 204) continue;
    if (response.status === 404) { await start(); continue; }
    if (!response.ok) { await sleep(10000); continue; }
    for (const command of (await response.json()).commands ?? []) {
     if (command.type === 'prompt' && typeof command.text === 'string') {
      await pi.sendUserMessage(command.text, context?.isIdle() ? undefined : {deliverAs: 'steer'});
     } else if (command.type === 'abort') {
      context?.abort();
     }
    }
   } catch {
    await sleep(10000);
   }
  }
  polling = false;
 }

 pi.on('session_start', async (_event, ctx) => { context = ctx; await start(); });
 for (const name of ['agent_start', 'agent_settled', 'message_start', 'message_update', 'message_end',
                     'tool_execution_start', 'tool_execution_end'] as const) {
  pi.on(name as any, async (event: any, ctx: any) => { context = ctx; push(event); });
 }
 pi.on('session_shutdown', async () => {
  await flush();
  if (live) { live = false; await post('end', {}); }
 });
}
