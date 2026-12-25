import React from 'react';
import {createRoot} from 'react-dom/client';
import {JarvisStatusHome} from './components/JarvisStatusHome';
import type {ToolStep} from './types';
import './styles/theme.css';

// Isolated Vite development preview. No network, OS tools or production entry.
document.documentElement.dataset.theme = 'jarvis-cyan';
document.documentElement.dataset.reducedMotion = 'true';
const steps: ToolStep[] = [
  {step:1, tool:'file_search', arguments:{}, tier:'safe', status:'ok'},
  {step:2, tool:'file_read', arguments:{}, tier:'safe', status:'ok'},
  {step:3, tool:'reminder_create', arguments:{}, tier:'safe', status:'executing'},
];
const noop = () => {};
createRoot(document.getElementById('root')!).render(
  <><JarvisStatusHome connected state="executing" activeTool="reminder_create"
    voice={{enabled:true,state:'wake_listening',wake_word:'hey vision',audio_available:true,muted:false}}
    liveSteps={steps} audit={[]} tokensPerSec={0} llmOnline compact={false}
    stats={{hostname:'vision-laptop',os:'Debian 13',cpu_percent:18,cpu_cores_logical:8,cpu_cores_physical:4,ram_used_gb:3.1,ram_total_gb:8,ram_percent:39,disk_used_gb:24,disk_total_gb:128,disk_percent:19,uptime_minutes:36,battery:{percent:78,plugged:false}}}
    integrity={{verified:true,enforced:true,manifest_path:'',manifest_hash:'',checked_count:7,model_sha256_short:'',mode:'preview',failures:[]}}
    messages={[{id:'1',role:'user',text:'Find my documents and remind me to review them tomorrow.',ts:0},{id:'2',role:'assistant',text:'I found the documents. Setting your reminder now.',ts:1}]}
    onToggleCompact={noop} onToggleMute={noop} onOpenTerminal={noop} onOpenSettings={noop} onCancel={noop} onSend={noop}/>
    <div style={{position:'fixed',top:72,right:24,padding:'5px 10px',border:'1px solid #496378',background:'#071522',color:'#bad2df',font:'10px monospace',letterSpacing:'.05em',zIndex:20}}>PREVIEW · SAMPLE ACTIVITY & TELEMETRY</div></>
);
