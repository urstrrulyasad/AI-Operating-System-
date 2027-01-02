// Run npm run test:reconnect with CHROMIUM_PATH set to a local Chromium binary.
// Exercise the shipped bundle, not a mocked React component. No live daemon needed.
import assert from 'node:assert/strict';
import { chromium } from 'playwright-core';
import { preview } from 'vite';

const server = await preview({preview:{host:'127.0.0.1',port:0,open:false}});
let browser;
try {
  browser = await chromium.launch({executablePath:process.env.CHROMIUM_PATH || '/usr/bin/chromium'});
  const page = await browser.newPage();
  page.setDefaultTimeout(6000);
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  await page.addInitScript(() => {
    window.links = [];
    window.sent = [];
    window.posts = [];
    window.WebSocket = class {
      static OPEN = 1;
      readyState = 0;
      constructor() { window.links.push(this); }
      open() { this.readyState = 1; this.onopen?.(); }
      send(text) { window.sent.push(JSON.parse(text)); }
      receive(msg) { this.onmessage?.({data: JSON.stringify(msg)}); }
      close() { this.readyState = 3; this.onclose?.(); }
    };
    const integrity = {verified:true,enforced:true};
    const voice = {enabled:true,muted:false,state:'wake_listening',audio_available:true};
    window.hello = {type:'hello',integrity,voice,pending_approvals:[],task_progress:{state:'idle'}};
    window.fetch = async (url, init) => {
      if (init?.method === 'POST') window.posts.push(url);
      if (url === '/api/status') {
        await new Promise(resolve => { window.finishStatus = resolve; });
        return Response.json({model:{online:true},integrity,voice,stats:{hostname:'poll-finished'}});
      }
      return Response.json({});
    };
  });
  await page.goto('http://127.0.0.1:' + server.httpServer.address().port);
  const command = page.getByLabel('Ask Vision');
  const mic = page.locator('.deck-controls button[aria-label*=micr i]');
  const label = page.locator('.core-label');
  await page.waitForFunction(() => window.links.length === 1);
  await page.evaluate(() => window.links[0].open());
  assert(await command.isDisabled(), 'transport open is not a confirmed daemon session');
  assert(await mic.isDisabled(), 'no microphone actions until hello');
  await page.evaluate(() => window.links[0].receive(window.hello));
  await page.waitForFunction(() => typeof window.finishStatus === 'function');
  await page.getByText('VOICE AVAILABLE',{exact:true}).waitFor();
  await command.fill('draft');
  await mic.click();
  assert.deepEqual(await page.evaluate(() => window.sent), [{type:'voice_mute',muted:true}]);
  await page.evaluate(() => {
    window.links[0].receive({type:'voice_state',state:'muted',muted:true});
    window.finishStatus();
  });
  await page.getByText('poll-finished',{exact:true}).waitFor();
  assert.equal(await label.textContent(), 'MICROPHONE PAUSED', 'older status cannot undo a mute confirmation');

  await page.evaluate(() => window.links[0].receive({
    type:'approval_request', approval:{approval_id:'old',tool_name:'example',preview:'Old request'}
  }));
  await page.getByText('Old request').waitFor();
  await page.evaluate(() => window.links[0].close());
  await page.getByText('Core disconnected',{exact:true}).first().waitFor();
  assert.equal(await page.getByText('Old request').count(),0, 'no stale approval after disconnect');
  assert(await mic.isDisabled());
  assert(await command.isDisabled());
  assert.equal(await label.textContent(),'MIC STATUS UNKNOWN');
  await page.waitForFunction(() => window.links.length === 2);
  await page.evaluate(() => {
    window.links[1].open();
    window.links[1].receive(window.hello);
    // A displaced connection cannot reset the active one.
    window.links[0].receive({type:'voice_state',muted:true,state:'muted'});
    window.links[0].close();
  });
  await page.getByText('VOICE AVAILABLE',{exact:true}).waitFor();
  assert.equal(await command.inputValue(), 'draft');
  assert.equal(await page.evaluate(() => window.sent.length),1, 'no automatic replay');
  await command.press('Enter');
  assert.deepEqual(await page.evaluate(() => window.sent.at(-1)),{type:'ask',text:'draft',source:'text'});
  assert.deepEqual(await page.evaluate(() => window.posts),[]);
  const status = page.locator('.core-status');
  const elapsed = page.getByTestId('inference-elapsed');
  const receive = msg => page.evaluate(msg => window.links.at(-1).receive(msg), msg);
  const progress = (elapsed_ms, chunks_received) => receive({type:'inference_progress',elapsed_ms,chunks_received,text:'private'});
  await receive({type:'user_message',text:'draft',source:'text'});
  await receive({type:'state',state:'thinking'});
  await progress(1234, 0);
  await status.getByText('Generating response',{exact:true}).waitFor();
  await status.getByText('Waiting for model output',{exact:true}).waitFor();
  assert.equal(await elapsed.textContent(),'1s elapsed');
  await progress(3300, 12);
  await status.getByText('Receiving model output',{exact:true}).waitFor();
  await page.getByText('3s elapsed',{exact:true}).waitFor();
  assert.equal(await page.getByText('private',{exact:true}).count(),0);
  await progress(-1, 10);
  assert.equal(await elapsed.textContent(),'3s elapsed');
  await receive({type:'state',state:'executing',tool:'system_stats'});
  await elapsed.waitFor({state:'hidden'});
  await receive({type:'state',state:'thinking'});
  await progress(1400,1);
  await elapsed.waitFor();
  await receive({type:'reply',text:'Complete'});
  await elapsed.waitFor({state:'hidden'});
  await progress(2000,2);
  assert.equal(await elapsed.count(),0,'late progress after reply ignored');
  await receive({type:'user_message',text:'new request'});
  await receive({type:'state',state:'thinking'});
  await progress(1000,0);
  await elapsed.waitFor();
  await page.getByRole('button',{name:'Stop task'}).click();
  assert.deepEqual(await page.evaluate(() => window.sent.at(-1)),{type:'cancel'});
  await elapsed.waitFor({state:'hidden'});
  await receive({type:'state',state:'thinking'});
  await progress(4000,20);
  assert.equal(await elapsed.count(),0,'late progress after cancel ignored');
  await receive({type:'user_message',text:'replacement'});
  await receive({type:'state',state:'thinking'});
  await progress(1000,1);
  await elapsed.waitFor();
  await receive({type:'user_message',text:'latest'});
  await elapsed.waitFor({state:'hidden'});
  await receive({type:'state',state:'thinking'});
  await progress(1500,1);
  await elapsed.waitFor();
  await page.evaluate(() => window.links.at(-1).close());
  await elapsed.waitFor({state:'hidden'});
  assert.deepEqual(errors,[]);
  console.log('PASS: handshake, mute/poll ordering, disconnect, approval cleanup, reconnect, draft delivery and inference progress cleanup');
} finally {
  await browser?.close();
  await server.close();
}
