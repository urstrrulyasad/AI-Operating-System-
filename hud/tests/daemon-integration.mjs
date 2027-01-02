// Run from hud/ after npm run build, with daemon test Python and local Chromium.
// All HTTP and WebSocket traffic is confined to a new isolated loopback daemon.
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import {createInterface} from 'node:readline';
import {resolve} from 'node:path';
import {chromium} from 'playwright-core';

const python = process.env.VISION_TEST_PYTHON || 'python3';
const fixture = spawn(python, ['tests/daemon_fixture.py'], {
  env: {...process.env, PYTHONPATH:resolve('../daemon')},
  stdio:['ignore','pipe','inherit'],
});
const exited = once(fixture, 'exit');
let browser;
const lines = createInterface({input:fixture.stdout});
try {
  const [ready] = await Promise.race([
    once(lines,'line'),
    exited.then(() => {throw new Error('Fixture exited before startup');}),
    new Promise((_,reject) => {const timer=setTimeout(()=>reject(new Error('Fixture startup timeout')),10000); timer.unref();}),
  ]);
  assert.match(ready,/^READY \d+$/);
  const base = 'http://127.0.0.1:' + ready.split(' ')[1];
  for (let i=0;i<100;i++) {
    try {if ((await fetch(base+'/api/verify')).ok) break;} catch {}
    await new Promise(resolve=>setTimeout(resolve,30));
  }
  browser = await chromium.launch({
    executablePath:process.env.CHROMIUM_PATH || '/usr/bin/chromium',
    args:['--disable-background-networking','--no-proxy-server'],
  });
  const context = await browser.newContext();
  await context.route('**/*', route => route.request().url().startsWith(base+'/') ? route.continue() : route.abort());
  const page = await context.newPage();
  page.setDefaultTimeout(6000);
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.addInitScript(() => {
    const Native = window.WebSocket;
    window.fixtureSockets = [];
    window.WebSocket = class extends Native {
      constructor(url, protocols) {
        super(url, protocols);
        window.fixtureSockets.push(this);
      }
    };
  });
  await page.goto(base);
  const command = page.getByLabel('Ask Vision');
  const ask = async text => {await command.fill(text);await command.press('Enter');};
  const status = page.locator('.core-status');
  const mission = page.locator('.mission');
  const confirm = page.getByText('Confirmation Required',{exact:true});
  const approve = page.getByRole('button',{name:'Approve Action'});
  const disconnect = async () => {
    await page.evaluate(()=>window.fixtureSockets.at(-1).close());
    await page.getByText('Core disconnected',{exact:true}).first().waitFor();
  };
  const api = async path => {
    const response = await fetch(base+path);
    assert(response.ok);
    return response.json();
  };
  const auditExecutions = async () => (await api('/api/audit')).entries.filter(
    row=>row.tool_name==='gui_click_element' && row.decision==='executed').length;

  await ask('Explain a slow fixture.');
  await status.getByText('Waiting for model output',{exact:true}).waitFor();
  await page.getByRole('button',{name:'Stop task',exact:true}).click();
  await mission.getByText('CANCELLED',{exact:true}).waitFor();
  await page.getByText('Task stopped.',{exact:true}).waitFor();
  assert.equal(await auditExecutions(),0);

  await ask('Explain a reconnect fixture.');
  await mission.getByText('IN PROGRESS',{exact:true}).waitFor();
  await disconnect();
  const releaseReply = await fetch(base+'/api/_fixture/release-reconnect',{method:'POST'});
  assert(releaseReply.ok && (await releaseReply.json()).ok);
  await page.getByText('Reconnected fixture answer.',{exact:true}).waitFor();
  assert(await command.isEnabled());

  await ask('Perform a fixture approval.');
  await confirm.waitFor();
  assert.equal(await auditExecutions(),0);
  await disconnect();
  await confirm.waitFor({state:'hidden'});
  await page.waitForFunction(()=>!document.querySelector('[aria-label="Ask Vision"]').disabled);
  assert.equal((await api('/api/approvals')).pending.length,0);
  assert.equal(await auditExecutions(),0);

  await ask('Perform another fixture approval.');
  await confirm.waitFor();
  const pending = (await api('/api/approvals')).pending[0];
  const noVoice = await fetch(base+'/api/approvals/'+pending.approval_id,{
    method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({approved:true,source:'voice'}),
  });
  assert.equal(noVoice.status,403);
  await approve.click();
  await mission.getByText('OUTCOME UNVERIFIED',{exact:true}).waitFor();
  assert.equal(await auditExecutions(),1);

  // A modal must not make explicit Stop unreachable while approval is pending.
  await ask('Perform a final fixture approval.');
  await confirm.waitFor();
  const dialog = page.getByRole('dialog');
  await page.waitForFunction(() => document.activeElement === document.querySelector('[role="dialog"]'));
  await page.keyboard.press('Enter');
  assert.equal((await api('/api/approvals')).pending.length,1,'neutral initial focus must not approve or stop on Enter');
  assert.equal(await auditExecutions(),1);
  const modalStop = dialog.getByRole('button',{name:'Stop task',exact:true});
  await page.keyboard.press('Tab');
  assert(await modalStop.evaluate(el=>document.activeElement===el));
  await page.keyboard.press('Shift+Tab');
  assert(await approve.evaluate(el=>document.activeElement===el),'reverse wrap stays in dialog');
  await page.keyboard.press('Tab');
  assert(await modalStop.evaluate(el=>document.activeElement===el),'forward wrap stays in dialog');
  await page.evaluate(()=>document.querySelector('.deck-controls button').focus());
  assert(await dialog.evaluate(el=>document.activeElement===el),'outside focus returns to neutral dialog');

  await modalStop.click();
  await mission.getByText('CANCELLED',{exact:true}).waitFor();
  await confirm.waitFor({state:'hidden'});
  assert.equal((await api('/api/approvals')).pending.length,0);
  assert.equal(await auditExecutions(),1);

  // An approved action has been dispatched. Disconnect before its receipt,
  // replace the task, then let the synthetic receipt fail. The replacement
  // reply is current, but the safety notice still needs to survive reconnect.
  await ask('Perform unknown fixture approval.');
  await confirm.waitFor();
  await approve.click();
  assert((await fetch(base+'/api/_fixture/unknown-started',{method:'POST'})).ok);
  await disconnect();
  const replacement = await fetch(base+'/api/voice/tasks',{
    method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({text:'Explain replacement fixture.',replace_current:true}),
  });
  assert.equal(replacement.status,202);
  assert((await fetch(base+'/api/_fixture/release-unknown',{method:'POST'})).ok);
  await page.getByText('Fixture reply.',{exact:true}).waitFor();
  const receiptNotice = page.getByRole('alert').getByText('A desktop action may have run. Check the desktop before retrying.',{exact:true});
  await receiptNotice.waitFor();
  await page.getByRole('button',{name:'Dismiss notice'}).click();
  await receiptNotice.waitFor({state:'hidden'});
  await disconnect();
  await page.getByText('Fixture reply.',{exact:true}).waitFor();
  assert.equal(await receiptNotice.count(),0,'dismissal survives reconnect');
  assert.equal(await auditExecutions(),2,'no reauthorization or replay');
  assert.deepEqual(errors,[]);
  console.log('PASS: real HUD/daemon loopback: slow inference Stop, reconnect reply, pending approval disconnect, explicit approval, modal Stop');
} finally {
  lines.close();
  await browser?.close();
  fixture.kill('SIGTERM');
  const result = await Promise.race([exited,new Promise(resolve=>{const timer=setTimeout(()=>resolve(null),5000);timer.unref();})]);
  if (!result) {fixture.kill('SIGKILL');await exited;}
}
