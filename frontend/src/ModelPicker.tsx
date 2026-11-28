import {useEffect,useRef,useState} from 'react';
import {ChevronDown, Sparkles, X} from 'lucide-react';
import {api} from './api';

type Limit = {kind:'tokens'|'requests';window:string;limit:number;remaining:number|null;remaining_percent:number|null;stale:boolean;reset_after_seconds:number|null;observed_at:string};
type Provider = {provider:'groq'|'gemini';model:string;configured:boolean;disabled:boolean;busy:boolean;retry_after_seconds:number;reason:string;rate_limits?:Limit[]};
type Status = {enabled:boolean;providers:Provider[]};
const labels:Record<string,string>={auto:'Auto',groq:'Groq',gemini:'Gemini','mock-local':'Local mock'};
const duration=(seconds:number)=>seconds>=3600 ? `${Math.ceil(seconds/3600)}h` : seconds>=60 ? `${Math.ceil(seconds/60)}m` : `${seconds}s`;

export default function ModelPicker({mode,onChange,disabled,refreshKey,allowMock}: {mode:string;onChange:(mode:string)=>void;disabled:boolean;refreshKey:string;allowMock:boolean}) {
  const [open,setOpen]=useState(false);
  const [status,setStatus]=useState<Status|null>(null);
  const [error,setError]=useState('');
  const [position,setPosition]=useState({left:12,bottom:80,maxHeight:500});
  const trigger=useRef<HTMLButtonElement>(null);
  const panel=useRef<HTMLDivElement>(null);
  useEffect(()=>{
    const controller=new AbortController();
    const refresh=()=>api<Status>('/llm/providers',{signal:controller.signal}).then(value=>{setStatus(value);setError('');}).catch(e=>{if(e.name!=='AbortError')setError('Quota status unavailable');});
    void refresh();
    const timer=open ? window.setInterval(refresh,5000) : undefined;
    return()=>{controller.abort();if(timer)window.clearInterval(timer);};
  },[open,refreshKey]);
  useEffect(()=>{
    if(!open)return;
    const locate=()=>{const rect=trigger.current?.getBoundingClientRect();if(rect)setPosition({left:Math.max(12,Math.min(rect.left,window.innerWidth-372)),bottom:window.innerHeight-rect.top+8,maxHeight:Math.max(80,rect.top-20)});};
    locate();
    panel.current?.querySelector<HTMLInputElement>('input:checked')?.focus({preventScroll:true});
    const outside=(event:PointerEvent)=>{if(!panel.current?.contains(event.target as Node) && !trigger.current?.contains(event.target as Node))setOpen(false);};
    const keyboard=(event:KeyboardEvent)=>{if(event.key==='Escape'){setOpen(false);trigger.current?.focus();}};
    window.addEventListener('resize',locate);document.addEventListener('pointerdown',outside);document.addEventListener('keydown',keyboard);
    return()=>{window.removeEventListener('resize',locate);document.removeEventListener('pointerdown',outside);document.removeEventListener('keydown',keyboard);};
  },[open]);
  const choose=(value:string)=>{onChange(value);setOpen(false);trigger.current?.focus();};
  return <div className="model-picker">
    <button ref={trigger} type="button" className="chat-shortcut model-picker-trigger" disabled={disabled} aria-label="Choose chat model" aria-haspopup="dialog" aria-expanded={open} onClick={()=>setOpen(!open)}><Sparkles size={14}/>{labels[mode] || mode}<ChevronDown size={13}/></button>
    {open && <div ref={panel} className="model-picker-panel" role="dialog" aria-label="Model selection and quota" style={position}>
      <div className="model-picker-heading"><strong>Model & quota</strong><button type="button" className="icon-button" aria-label="Close model selection" onClick={()=>{setOpen(false);trigger.current?.focus();}}><X size={16}/></button></div>
      <p className="model-picker-help">Applies to your next messages. Agent defaults stay unchanged.</p>
      <fieldset><legend className="sr-only">Chat model</legend>
        <article className="model-option"><label><input type="radio" name="chat-model" aria-label="Auto" checked={mode==='auto'} onChange={()=>choose('auto')}/><strong>Auto</strong></label><small>Route between Groq and Gemini with fallback.</small></article>
        {(['groq','gemini'] as const).map(provider=>{
          const data=status?.providers.find(item=>item.provider===provider);
          const state=!status ? (error ? 'Status unavailable' : 'Loading status…') : !status.enabled ? 'LLM disabled' : !data?.configured ? 'Not configured' : data.disabled ? 'Needs attention' : data.retry_after_seconds>0 ? `Retry in ${duration(data.retry_after_seconds)}` : data.busy ? 'Busy' : 'Available';
          return <article className="model-option" key={provider}>
            <label><input type="radio" name="chat-model" aria-label={labels[provider]} checked={mode===provider} onChange={()=>choose(provider)}/><strong>{labels[provider]}</strong><span className="model-provider-state">{state}</span></label>
            <small>{data?.model || 'Configured backend model'}</small>
            {!data?.rate_limits?.length && <p className="quota-unknown">Quota remaining: <strong>Unknown</strong></p>}
            {data?.rate_limits?.map(limit=><div className="quota-window" key={limit.kind}>
              <div><span>{limit.kind==='tokens' ? 'Tokens/min' : 'Requests/day'}</span><strong>{limit.remaining_percent===null ? 'Unknown' : `${limit.remaining_percent}% remaining`}</strong></div>
              {limit.remaining_percent!==null && <progress max={100} value={limit.remaining_percent} aria-label={`${labels[provider]} ${limit.kind} remaining percentage`}/>}
              <small>{limit.remaining===null ? 'Previous report expired; waiting for new usage.' : `${limit.remaining.toLocaleString()} / ${limit.limit.toLocaleString()} remaining (last reported)`}{limit.reset_after_seconds!==null && !limit.stale ? ` · Reset in ${duration(limit.reset_after_seconds)}` : ''}</small>
            </div>)}
          </article>;
        })}
        {allowMock && <article className="model-option"><label><input type="radio" name="chat-model" aria-label="Local mock" checked={mode==='mock-local'} onChange={()=>choose('mock-local')}/><strong>Local mock</strong></label><small>Development mode · no provider quota used.</small></article>}
      </fieldset>
      {error && <p className="form-error" role="status">{error}</p>}
      <p className="model-picker-help">Shared backend rate limits, not a total free-credit balance. Updated from provider responses; unknown values are never estimated.</p>
      <div className="provider-quota-links"><a href="https://console.groq.com/dashboard/limits" target="_blank" rel="noopener noreferrer">Groq limits</a><a href="https://aistudio.google.com/rate-limit" target="_blank" rel="noopener noreferrer">Gemini limits</a></div>
    </div>}
  </div>;
}
