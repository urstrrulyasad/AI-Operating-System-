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
  const stopSpeech = page.getByRole('button',{name:'Stop speaking'});
  const first = 'a'.repeat(32);
  const second = 'b'.repeat(32);
  const speaking = playback_id => ({type:'voice_state', state:'speaking', playback_id});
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
  await page.evaluate(msg => window.links[0].receive(msg), speaking(first));
  await stopSpeech.waitFor();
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
  await page.evaluate(msg => window.links[0].receive(msg), speaking(first));
  await stopSpeech.waitFor();
  await page.evaluate(() => window.links[0].close());
  await stopSpeech.waitFor({state:'hidden'});
  await page.getByText('Core disconnected',{exact:true}).first().waitFor();
  assert.equal(await page.getByText('Old request').count(),0, 'no stale approval after disconnect');
  assert(await mic.isDisabled());
  assert(await command.isDisabled());
  assert.equal(await label.textContent(),'MIC STATUS UNKNOWN');
  await page.waitForFunction(() => window.links.length === 2);
  await page.evaluate(() => {
    window.links[1].open();
    window.links[1].receive({...window.hello,voice:{...window.hello.voice,state:'speaking',playback_id:'b'.repeat(32)}});
    // A displaced connection cannot reset the active one.
    window.links[0].receive({type:'voice_state',muted:true,state:'muted'});
    window.links[0].close();
  });
  await page.getByText('VOICE AVAILABLE',{exact:true}).waitFor();
  await stopSpeech.waitFor();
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
  const task = page.getByRole('button',{name:'Stop task'});
  await task.waitFor();
  const a = await task.boundingBox(), b = await stopSpeech.boundingBox();
  assert(a.x + a.width <= b.x || a.y + a.height <= b.y, 'stop controls cannot overlap');
  await stopSpeech.click();
  assert.deepEqual(await page.evaluate(() => window.sent.slice(2)), [{type:'stop_speech', playback_id:second}]);
  assert(await stopSpeech.isVisible(), 'wait for playback acknowledgement');
  assert.equal(await mic.getAttribute('aria-pressed'),'false');
  await receive(speaking(first));
  await page.evaluate(() => window.finishStatus());
  await stopSpeech.click();
  assert.deepEqual(await page.evaluate(() => window.sent.at(-1)),{type:'stop_speech',playback_id:first});
  await stopSpeech.evaluate(button => {
    const ws = window.links.at(-1);
    ws.receive({type:'voice_state',state:'idle'});
    button.click(); // Same turn, before React has removed this stale control.
  });
  await stopSpeech.waitFor({state:'hidden'});
  assert.equal(await page.evaluate(() => window.sent.length),4);
  for (const id of [undefined,null,first.toUpperCase(),first+'0',first.slice(1)]) {
    await receive(speaking(id));
    assert.equal(await stopSpeech.count(),0);
  }
  await receive(speaking(second));
  await stopSpeech.waitFor();
  await stopSpeech.evaluate(button => {
    window.links.at(-1).readyState = 2;
    button.click();
    window.links.at(-1).readyState = 1;
  });
  assert.equal(await page.evaluate(() => window.sent.length),4,'no send while closing');
  assert.deepEqual(await page.evaluate(() => window.posts),[]);
  await receive({type:'voice_state',state:'idle',playback_id:second});
  await stopSpeech.waitFor({state:'hidden'});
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
  console.log('PASS: handshake, mute/poll ordering, disconnect, approval cleanup, reconnect, draft delivery, playback-scoped stops and inference progress cleanup');
} finally {
  await browser?.close();
  await server.close();
}
