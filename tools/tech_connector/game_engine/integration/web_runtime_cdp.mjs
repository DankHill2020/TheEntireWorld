import fs from 'node:fs';

const [debuggingPort, playerUrl, screenshotPath, timeoutText = '60'] = process.argv.slice(2);
const timeoutMs = Math.max(5000, Number(timeoutText) * 1000);
const deadline = Date.now() + timeoutMs;
const sleep = (milliseconds) => new Promise((resolve) => setTimeout(resolve, milliseconds));

async function pageTarget() {
  while (Date.now() < deadline) {
    try {
      const response = await fetch(`http://127.0.0.1:${debuggingPort}/json/list`);
      const targets = await response.json();
      const target = targets.find((row) => row.type === 'page');
      if (target) return target;
    } catch (_) {
      // Chromium may still be starting.
    }
    await sleep(100);
  }
  throw new Error('Chromium did not expose a page target.');
}

const target = await pageTarget();
const socket = new WebSocket(target.webSocketDebuggerUrl);
await new Promise((resolve, reject) => {
  const timer = setTimeout(() => reject(new Error('DevTools websocket open timed out.')), timeoutMs);
  socket.addEventListener('open', () => { clearTimeout(timer); resolve(); }, { once: true });
  socket.addEventListener('error', (event) => { clearTimeout(timer); reject(event.error || new Error('DevTools websocket failed.')); }, { once: true });
});

let identifier = 0;
const pending = new Map();
const events = [];
socket.addEventListener('message', (event) => {
  const message = JSON.parse(event.data);
  if (process.env.TC_CDP_DEBUG === '1') console.error('CDP_MESSAGE', JSON.stringify(message).slice(0, 500));
  const waiter = pending.get(message.id);
  if (!waiter) { events.push(message); return; }
  pending.delete(message.id);
  clearTimeout(waiter.timer);
  if (message.error) waiter.reject(new Error(JSON.stringify(message.error)));
  else waiter.resolve(message.result || {});
});

function call(method, params = undefined) {
  const id = ++identifier;
  return new Promise((resolve, reject) => {
    const remaining = Math.max(1000, deadline - Date.now());
    const timer = setTimeout(() => {
      pending.delete(id);
      reject(new Error(`${method} timed out.`));
    }, remaining);
    pending.set(id, { resolve, reject, timer });
    socket.send(JSON.stringify(params === undefined ? { id, method } : { id, method, params }));
  });
}

await call('Page.enable');
await call('Runtime.enable');
await call('Log.enable');
await call('Page.navigate', { url: playerUrl });

let ready = false;
while (Date.now() < deadline) {
  const evaluated = await call('Runtime.evaluate', {
    expression: 'window.techConnectorInputReady === true', returnByValue: true,
  });
  if (evaluated.result?.value === true) { ready = true; break; }
  await sleep(100);
}
if (!ready) {
  const diagnostic = await call('Runtime.evaluate', {
    expression: `({title:document.title,status:document.querySelector('#status')?.textContent || '',body:document.body?.dataset?.tcStatus || ''})`,
    returnByValue: true,
  });
  throw new Error(`The Web player did not become input-ready: ${JSON.stringify({diagnostic: diagnostic.result?.value, events: events.slice(-20)})}`);
}

const bounds = await call('Runtime.evaluate', {
  expression: `(() => { const r = document.querySelector('#canvas').getBoundingClientRect(); return {x:r.x+r.width/2,y:r.y+r.height/2}; })()`,
  returnByValue: true,
});
const point = bounds.result?.value || { x: 550, y: 330 };
await call('Input.dispatchMouseEvent', { type: 'mousePressed', x: point.x, y: point.y, button: 'left', clickCount: 1 });
await call('Input.dispatchMouseEvent', { type: 'mouseReleased', x: point.x, y: point.y, button: 'left', clickCount: 1 });

let runtime = null;
while (Date.now() < deadline) {
  const evaluated = await call('Runtime.evaluate', {
    expression: 'window.techConnectorResult || null', returnByValue: true,
  });
  if (evaluated.result?.value) { runtime = evaluated.result.value; break; }
  await sleep(100);
}
if (!runtime) throw new Error('The Web player did not publish a completion result.');
const captured = await call('Page.captureScreenshot', { format: 'png', captureBeyondViewport: false });
fs.writeFileSync(screenshotPath, Buffer.from(captured.data, 'base64'));
console.log(JSON.stringify({ runtime, input_ready: ready, pointer: point }));
socket.close();
