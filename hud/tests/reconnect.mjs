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
    window.hello = {type:'hello',session_id:'default',ask_receipts:true,integrity,voice,pending_approvals:[],task_progress:{state:'idle'}};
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
  const firstAsk = await page.evaluate(() => window.sent.at(-1));
  assert.deepEqual({...firstAsk,request_id:undefined},{type:'ask',text:'draft',source:'text',request_id:undefined});
  assert.match(firstAsk.request_id,/^[0-9a-f]{32}$/);
  assert(await command.isDisabled());
  assert.equal(await command.inputValue(),'draft','do not erase before matching receipt');
  await page.evaluate(() => window.links.at(-1).receive({type:'ask_ack',request_id:'9'.repeat(32),accepted:true}));
  assert(await command.isDisabled(),'unrelated receipt cannot settle pending ask');
  await page.evaluate(id => window.links.at(-1).receive({type:'ask_ack',request_id:id,accepted:true}),firstAsk.request_id);
  await page.waitForFunction(() => document.querySelector('[aria-label="Ask Vision"]').value === '');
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
  await receive({type:'reply',text:'Complete',tokens_per_sec:25.1,
    inference_timing:{first_content_ms:125.4,stream_ms:610.9,private:'never display'}});
  await elapsed.waitFor({state:'hidden'});
  await page.getByRole('button',{name:'System',exact:true}).click();
  const timing = page.getByTestId('inference-timing');
  await timing.waitFor();
  assert.equal(await page.locator('.vision-gauge').getByText('Not available',{exact:true}).count(),3);
  assert.equal(await page.locator('.vision-gauge').getByText('—',{exact:true}).count(),3);
  await receive({type:'telemetry',stats:{hostname:'full fixture',os:'fixture',cpu_percent:10,cpu_cores_logical:4,
    cpu_cores_physical:2,ram_used_gb:2,ram_total_gb:8,ram_percent:25,
    disk_used_gb:10,disk_total_gb:100,disk_percent:10,uptime_minutes:1,battery:{percent:80,plugged:true}}});
  await page.getByText('2.0 / 8.0 GiB',{exact:true}).waitFor();
  await page.getByText('80% · AC power',{exact:true}).waitFor();
  await receive({type:'telemetry',stats:{hostname:'bad fixture',cpu_percent:101,cpu_cores_logical:-1,
    ram_percent:-1,ram_used_gb:'bad',ram_total_gb:8,disk_percent:null,disk_used_gb:1,disk_total_gb:0,
    battery:{percent:'bad',plugged:true}}});
  await page.getByText('Power status unavailable',{exact:true}).waitFor();
  assert.equal(await page.locator('.vision-gauge').getByText('Not available',{exact:true}).count(),3);
  assert.equal(await page.locator('.vision-gauge').getByText('—',{exact:true}).count(),3);
  assert.equal(await timing.textContent(),'Last validated model stream: first content 125 ms · total 611 ms');
  await page.getByText('Last measured generation',{exact:true}).waitFor();
  assert.equal(await page.getByText('never display',{exact:true}).count(),0);
  await progress(2000,2);
  assert.equal(await elapsed.count(),0,'late progress after reply ignored');
  await receive({type:'user_message',text:'new request'});
  await timing.waitFor({state:'hidden'});
  await page.getByText('No generation measured',{exact:true}).waitFor();
  await receive({type:'state',state:'thinking'});
  await progress(1000,0);
  await elapsed.waitFor();
  await page.getByRole('button',{name:'Stop task'}).click();
  assert.deepEqual(await page.evaluate(() => window.sent.at(-1)),{type:'cancel'});
  await elapsed.waitFor({state:'hidden'});
  await receive({type:'state',state:'thinking'});
  await progress(4000,20);
  assert.equal(await elapsed.count(),0,'late progress after cancel ignored');
  await receive({type:'reply',text:'Task stopped. The desktop action may have run. Check before retrying.',outcome_unknown:true,session_id:'default',task_status:'cancelled',tokens_per_sec:25.1,
    inference_timing:{first_content_ms:80,stream_ms:100}});
  assert.equal(await timing.count(),0,'cancelled response cannot show timing');
  await page.getByRole('button',{name:'Workspace',exact:true}).click();
  const notice = page.getByRole('alert').getByText('A desktop action may have run. Check the desktop before retrying.',{exact:true});
  await notice.waitFor();
  await page.getByRole('button',{name:'System',exact:true}).click();
  await page.getByText('No generation measured',{exact:true}).waitFor();
  await receive({type:'user_message',text:'replacement'});
  await receive({type:'state',state:'thinking'});
  await progress(1000,1);
  await elapsed.waitFor();
  await receive({type:'reply',text:'Invalid fixture',inference_timing:{first_content_ms:900,stream_ms:100}});
  assert.equal(await timing.count(),0,'malformed timing hidden');
  await receive({type:'user_message',text:'latest'});
  await elapsed.waitFor({state:'hidden'});
  await receive({type:'state',state:'thinking'});
  await progress(1500,1);
  await elapsed.waitFor();
  await page.evaluate(() => window.links.at(-1).close());
  await elapsed.waitFor({state:'hidden'});
  await timing.waitFor({state:'hidden'});
  await page.waitForFunction(() => window.links.length === 3);
  await page.evaluate(() => {
    const ws = window.links.at(-1);
    ws.open();
    ws.receive({...window.hello,task_progress:{state:'idle',outcome:'answered',
      reply:'Recovered response',tokens_per_sec:18.6,
      inference_timing:{first_content_ms:180,stream_ms:730}}});
  });
  await timing.waitFor();
  assert.equal(await timing.textContent(),'Last validated model stream: first content 180 ms · total 730 ms');
  await notice.waitFor();
  await page.getByRole('button',{name:'Dismiss notice'}).click();
  await notice.waitFor({state:'hidden'});
  await receive({type:'reply',text:'Not a real receipt marker.',session_id:'default',outcome_unknown:'true',task_status:'failed'});
  assert.equal(await notice.count(),0);
  await receive({type:'reply',text:'Unknown from another session.',session_id:'other',outcome_unknown:true,task_status:'failed'});
  assert.equal(await notice.count(),0);

  // A new warning can be emitted after dismissal; a different session
  // must not inherit any memory of the previous user's receipt warning.
  await receive({type:'reply',text:'Lost receipt again.',session_id:'default',outcome_unknown:true,task_status:'failed'});
  await notice.waitFor();

  // A GUI input receipt is terminal for Vision, but not a verified task result.
  await page.getByRole('button',{name:'Workspace',exact:true}).click();
  await receive({type:'user_message',text:'Build project',source:'text'});
  await receive({type:'state',state:'executing',tool:'gui_click_element'});
  await receive({type:'reply',text:'Input sent. The result is not verified.',task_status:'unverified'});
  await receive({type:'state',state:'idle'});
  await receive({type:'voice_state',state:'idle'});
  await page.locator('.mission').getByText('OUTCOME UNVERIFIED',{exact:true}).waitFor();
  await page.locator('.workspace-summary').getByText('Outcome unverified',{exact:true}).waitFor();
  await status.getByText('Check the active application for the result, or enter another command.').waitFor();
  assert(await command.isEnabled());
  assert.equal(await task.count(),0);
  await receive({type:'error',message:'Rate limit exceeded.'});
  const rateError = page.getByRole('alert').getByText('Rate limit exceeded.',{exact:true});
  await rateError.waitFor();
  await page.evaluate(() => window.links.at(-1).close());
  await page.waitForFunction(() => window.links.length === 4);
  await page.evaluate(() => {
    const ws = window.links.at(-1);
    ws.open();
    ws.receive({...window.hello,session_id:'another-session',task_progress:{state:'idle',outcome:'unverified',
      request:'Build project',reply:'Input sent. The result is not verified.'}});
  });
  await page.locator('.mission').getByText('OUTCOME UNVERIFIED',{exact:true}).waitFor();
  assert(await command.isEnabled());

  await notice.waitFor({state:'hidden'});
  await rateError.waitFor({state:'hidden'});

  // Real pending work (e.g. an installer opened) retains its distinct status.
  await receive({type:'user_message',text:'Install VLC',source:'text'});
  await receive({type:'state',state:'executing',tool:'package_install'});
  await receive({type:'reply',text:'Installer started.',task_status:'pending'});
  await receive({type:'state',state:'idle'});
  await page.locator('.mission').getByText('PENDING',{exact:true}).waitFor();
  assert.equal(await status.getByText('Outcome unverified',{exact:true}).count(),0);
  await receive({type:'user_message',text:'Open browser',source:'text'});
  await receive({type:'state',state:'thinking'});
  await task.waitFor();
  await receive({type:'reply',text:'Opened browser.',task_status:'completed'});
  await receive({type:'state',state:'idle'});
  await page.locator('.mission').getByText('COMPLETED',{exact:true}).waitFor();
  assert(await command.isEnabled());
  await command.fill('Another local request');
  await command.press('Enter');
  const rejectedAsk = await page.evaluate(() => window.sent.at(-1));
  assert.deepEqual({...rejectedAsk,request_id:undefined},
    {type:'ask',text:'Another local request',source:'text',request_id:undefined});
  const sendsBeforeReject = await page.evaluate(() => window.sent.length);
  // Pending request guard covers stale UI events within a React render.
  await page.evaluate(() => document.querySelector('form.command-entry').dispatchEvent(new Event('submit',{bubbles:true,cancelable:true})));
  assert.equal(await page.evaluate(() => window.sent.length),sendsBeforeReject);
  await receive({type:'ask_ack',request_id:rejectedAsk.request_id,accepted:false,message:'Vision is busy. Stop current task or try again shortly.'});
  const taskError = page.getByRole('alert').getByText('Vision is busy. Stop current task or try again shortly.',{exact:true});
  await taskError.waitFor();
  assert(await command.isEnabled(),'rejection must allow a new manual request');
  assert.equal(await command.inputValue(),'Another local request','rejected text remains editable');
  assert.equal(await page.evaluate(() => window.sent.length),sendsBeforeReject,'no automatic resubmit');
  await page.getByRole('button',{name:'Dismiss error'}).click();
  await taskError.waitFor({state:'hidden'});
  await receive({type:'error',message:'internal synthetic exception payload'});
  const fallback = page.getByRole('alert').getByText('Vision reported an error. Check task activity before retrying.',{exact:true});
  await fallback.waitFor();
  assert.equal(await page.getByText('internal synthetic exception payload',{exact:true}).count(),0);
  await receive({type:'user_message',text:'Accepted local request',source:'voice'});
  await fallback.waitFor({state:'hidden'});
  await receive({type:'reply',text:'Accepted result.',task_status:'answered'});
  await receive({type:'state',state:'idle'});

  await command.fill('Ambiguous delivery');
  await command.press('Enter');
  const ambiguous = await page.evaluate(() => window.sent.at(-1));
  const sendsBeforeDisconnect = await page.evaluate(() => window.sent.length);
  await page.evaluate(() => window.links.at(-1).close());
  await timing.waitFor({state:'hidden'});
  await page.waitForFunction(() => window.links.length === 5);
  await page.evaluate(() => {
    const ws = window.links.at(-1);
    ws.open();
    ws.receive({...window.hello,session_id:'another-session',task_progress:{state:'idle'}});
  });
  await page.getByRole('alert').getByText('Vision could not confirm the submitted request. Check task activity before retrying.',{exact:true}).waitFor();
  assert.equal(await command.inputValue(),'Ambiguous delivery');
  assert.equal(await page.evaluate(() => window.sent.length),sendsBeforeDisconnect,'no reconnect replay');
  await receive({type:'ask_ack',request_id:ambiguous.request_id,accepted:true});
  assert.equal(await command.inputValue(),'Ambiguous delivery','late ack ignored after disconnect');

  await command.fill('No acknowledgement');
  await command.press('Enter');
  const timed = await page.evaluate(() => window.sent.at(-1));
  const sendsBeforeTimeout = await page.evaluate(() => window.sent.length);
  assert(await command.isDisabled());
  await page.getByRole('button',{name:'Dismiss error'}).click();
  await page.waitForFunction(() => !document.querySelector('[aria-label="Ask Vision"]').disabled,{},{timeout:7000});
  await page.getByRole('alert').getByText('Vision could not confirm the submitted request. Check task activity before retrying.',{exact:true}).waitFor();
  assert.equal(await command.inputValue(),'No acknowledgement');
  assert.equal(await page.evaluate(() => window.sent.length),sendsBeforeTimeout,'no timeout replay');
  await receive({type:'ask_ack',request_id:timed.request_id,accepted:true});
  assert.equal(await command.inputValue(),'No acknowledgement','late timeout receipt ignored');

  await page.evaluate(() => window.links.at(-1).close());
  await page.waitForFunction(() => window.links.length === 6);
  await page.evaluate(() => {
    const ws = window.links.at(-1);
    ws.open();
    ws.receive({...window.hello,ask_receipts:false,session_id:'another-session',task_progress:{state:'idle'}});
  });
  await command.fill('Legacy local request');
  await command.press('Enter');
  assert.deepEqual(await page.evaluate(() => window.sent.at(-1)),{type:'ask',text:'Legacy local request',source:'text'});
  await page.waitForFunction(() => document.querySelector('[aria-label="Ask Vision"]').value === '');
  await page.evaluate(() => window.links.at(-1).close());
  await page.waitForFunction(() => window.links.length === 7);
  const serverWarning = 'c'.repeat(32);
  await page.evaluate(id => {
    const ws = window.links.at(-1);
    ws.open();
    ws.receive({...window.hello,receipt_notices:true,session_id:'another-session',task_progress:{
      state:'idle',outcome:'answered',reply:'New response',receipt_warning:{id,ttl_ms:600000}
    }});
  }, serverWarning);
  await notice.waitFor();
  await page.getByRole('button',{name:'Dismiss notice'}).click();
  assert.deepEqual(await page.evaluate(() => window.sent.at(-1)),{type:'dismiss_receipt_warning',id:serverWarning});
  assert(await notice.isVisible(),'await exact daemon acknowledgement');
  await receive({type:'receipt_warning_dismissed',session_id:'other',id:serverWarning});
  assert(await notice.isVisible());
  await receive({type:'receipt_warning_dismissed',session_id:'another-session',id:'d'.repeat(32)});
  assert(await notice.isVisible());
  await receive({type:'receipt_warning_dismissed',session_id:'another-session',id:serverWarning});
  await notice.waitFor({state:'hidden'});
  await receive({type:'reply',session_id:'another-session',outcome_unknown:true,task_status:'failed',
    text:'Unknown fixture',receipt_warning:{id:'e'.repeat(32),ttl_ms:800}});
  await notice.waitFor();
  await notice.waitFor({state:'hidden'});
  assert.deepEqual(errors,[]);
  console.log('PASS: handshake, mute/poll ordering, disconnect, approval cleanup, reconnect, draft delivery, playback-scoped stops and inference progress cleanup');
} finally {
  await browser?.close();
  await server.close();
}
