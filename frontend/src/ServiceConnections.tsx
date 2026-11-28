import {useEffect,useState} from 'react';
import {Github,Mail,Send,RefreshCw,Unplug,ExternalLink,ChevronRight} from 'lucide-react';
import {api,post,type Agent,type AgentPolicy,type Conversation,type Run} from './api';

type Tool={name:string;remote_name:string;description:string;enabled:boolean;input_schema:{properties?:Record<string,{type?:string}>;required?:string[]}};
type Connection={id:string;tools:Tool[]};
type Service={provider:string;status:string;identity:string|null;allow_write:boolean;connection:Connection|null;connect_configured?:boolean};
const titles:Record<string,string>={github:'GitHub',gmail:'Gmail',telegram:'Telegram'};
const descriptions:Record<string,string>={github:'Repositories, files, and issues.',gmail:'Search, read, draft, and send email.',telegram:'Bot details and messages to your configured chat.'};
const actionNames:Record<string,string>={list_repositories:'List repositories',list_issues:'List open issues',read_file:'Read repository file',create_issue:'Create issue',search_email:'Search email',read_email:'Read email',create_draft:'Create email draft',send_email:'Send email',bot_info:'Bot information',chat_info:'Chat information',send_message:'Send Telegram message'};
const fieldNames:Record<string,string>={owner:'Repository owner',repo:'Repository name',path:'File path',title:'Issue title',body:'Message body',query:'Search query',message_id:'Gmail message ID',to:'Recipient email',subject:'Email subject',text:'Message text'};

function ServiceCard({service,agents,refresh,onRun}: {service:Service;agents:Agent[];refresh:()=>Promise<void>;onRun:(id:string)=>void}) {
  const provider=service.provider;
  const [pendingLink,setPendingLink]=useState<{link_id:string;url:string}|null>(null);
  const [includePrivate,setIncludePrivate]=useState(false);
  const [write,setWrite]=useState(false);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const [notice,setNotice]=useState('');
  const [agentId,setAgentId]=useState(agents[0]?.id || '');
  const [granted,setGranted]=useState<string[]>([]);
  const [policyLoading,setPolicyLoading]=useState(true);
  const [action,setAction]=useState('');
  const [args,setArgs]=useState<Record<string,string>>({});
  const [confirmDisconnect,setConfirmDisconnect]=useState(false);
  const connected=!!service.connection;
  const tools=service.connection?.tools.filter(tool=>tool.enabled) || [];
  const selected=tools.find(tool=>tool.name===action);
  async function checkLink(signal?:AbortSignal) {
    if(!pendingLink)return;
    const result=await api<{status:string}>('/mcp/services/telegram/link/status',{...post({link_id:pendingLink.link_id}),signal});
    if(result.status==='connected'){setPendingLink(null);await refresh();setNotice('Telegram connected. Choose agent permissions below.');}
  }
  useEffect(()=>{
    if(!pendingLink)return;
    const controller=new AbortController();let polling=false;
    const check=async()=>{if(polling)return;polling=true;try{await checkLink(controller.signal);}catch(e){if(!controller.signal.aborted){setError((e as Error).message);setPendingLink(null);}}finally{polling=false;}};
    void check();
    const timer=window.setInterval(check,4000);
    window.addEventListener('focus',check);
    return()=>{controller.abort();window.clearInterval(timer);window.removeEventListener('focus',check);};
  },[pendingLink?.link_id]);
  useEffect(()=>{
    if(!agentId || !service.connection)return;
    const controller=new AbortController();
    setPolicyLoading(true);
    api<AgentPolicy>(`/agents/${agentId}/policy`,{signal:controller.signal}).then(policy=>setGranted(policy.enabled_tools.filter(name=>service.connection?.tools.some(tool=>tool.name===name)))).catch(e=>{if(e.name!=='AbortError')setError(e.message);}).finally(()=>{if(!controller.signal.aborted)setPolicyLoading(false);});
    return()=>controller.abort();
  },[agentId,service.connection?.id,service.status]);
  async function work(callback:()=>Promise<void>) {
    setBusy(true);setError('');setNotice('');
    try{await callback();}catch(e){setError((e as Error).message);await refresh().catch(()=>undefined);}finally{setBusy(false);}
  }
  function connect() {
    void work(async()=>{
      if(provider==='telegram'){
        const result=await api<{link_id:string;url:string}>('/mcp/services/telegram/authorize',post({allow_write:write}));
        setPendingLink(result);
      }else{
        const result=await api<{authorization_url:string}>(`/mcp/services/${provider}/authorize`,post({allow_write:write,...(provider==='github'?{include_private:includePrivate}:{})}));
        window.location.assign(result.authorization_url);
      }
    });
  }
  async function permissions(names:string[]) {
    await api(`/mcp/services/${provider}/permissions`,{method:'PUT',body:JSON.stringify({agent_id:agentId,tool_names:names})});
    setGranted(names);setNotice('Permissions saved. Actions still need approval in chat.');
  }
  return <article className="service-card" aria-label={`${titles[provider]} connection`}>
    <div className="service-card-heading"><span className={`service-logo ${provider}`}>{provider==='github'?<Github size={25}/>:provider==='gmail'?<Mail size={25}/>:<Send size={25}/>}</span><div><h2>{titles[provider]}</h2><p>{descriptions[provider]}</p></div><span className={`service-status ${service.status}`}>{service.status==='connected'?'Connected':service.status==='needs_attention'?'Needs attention':'Not connected'}</span></div>
    {service.identity && <p className="service-identity">{service.identity} · {service.allow_write?'Read and write':'Read only'}</p>}
    {error && <p role="alert" className="stage4-error">{error}</p>}
    {notice && <p role="status" className="stage4-notice">{notice}</p>}
    {!connected && !pendingLink && <div className="service-setup">
      {!service.connect_configured && <p>This connection is not available yet. Please contact your administrator.</p>}
      {service.connect_configured && <p>{provider==='telegram'?'Open Telegram and press Start to connect your chat.':'Sign in and approve access. No tokens or developer setup needed.'}</p>}
      <label className="service-checkbox"><input type="checkbox" checked={write} onChange={e=>setWrite(e.target.checked)}/>Allow {provider==='github'?'creating issues':provider==='gmail'?'drafting and sending email':'sending messages'} after approval</label>
      {provider==='github' && <details><summary>Repository access</summary><label className="service-checkbox"><input type="checkbox" checked={includePrivate} onChange={e=>setIncludePrivate(e.target.checked)}/>Include private repositories</label><small>GitHub will show the repository permissions requested. Write actions in Agent-360 still require your approval.</small></details>}
      <button className="primary" disabled={busy || !service.connect_configured} onClick={connect}>{busy?'Connecting…':provider==='gmail'?'Connect Google':`Connect ${titles[provider]}`}</button>
    </div>}
    {!connected && pendingLink && <div className="service-setup" role="region" aria-label="Link Telegram">
      <p>Open Telegram, press <strong>Start</strong>, then return here. This link expires in 10 minutes.</p>
      <a className="primary telegram-open" href={pendingLink.url} target="_blank" rel="noopener noreferrer">Open Telegram <ExternalLink size={14}/></a>
      <small>Waiting for you to press Start…</small>
      <button className="secondary" disabled={busy} onClick={()=>void work(()=>checkLink())}>I've pressed Start</button>
      <button className="text-button" disabled={busy} onClick={()=>void work(async()=>{await api('/mcp/services/telegram/link/cancel',post({link_id:pendingLink.link_id}));setPendingLink(null);await refresh();})}>Cancel connection</button>
    </div>}
    {connected && <>
      <div className="stage4-actions"><button className="secondary" disabled={busy} onClick={()=>void work(async()=>{await api(`/mcp/services/${provider}/check`,post({}));await refresh();setNotice('Connection verified.');})}><RefreshCw size={14}/>Check connection</button><button className="secondary" disabled={busy} onClick={()=>setConfirmDisconnect(true)}><Unplug size={14}/>Disconnect</button></div>
      {confirmDisconnect && <div className="disconnect-confirm" role="group" aria-label={`Confirm disconnect ${titles[provider]}`}><p>Disconnect {titles[provider]} and remove its saved credentials? Existing chat results remain.</p><button className="secondary" disabled={busy} onClick={()=>void work(async()=>{await api(`/mcp/services/${provider}`,{method:'DELETE'});setConfirmDisconnect(false);setGranted([]);setAction('');await refresh();})}>Confirm disconnect</button><button className="text-button" onClick={()=>setConfirmDisconnect(false)}>Cancel</button></div>}
      <details className="service-actions"><summary>Permissions and actions <ChevronRight size={14}/></summary>
        <label>Agent for {titles[provider]}<select value={agentId} onChange={e=>{setAgentId(e.target.value);setAction('');setGranted([]);}}>{agents.map(agent=><option value={agent.id} key={agent.id}>{agent.name}</option>)}</select></label>
        <fieldset disabled={busy || policyLoading || service.status!=='connected'}><legend>Allow this agent to:</legend>{tools.map(tool=><label className="service-checkbox" key={tool.name}><input type="checkbox" checked={granted.includes(tool.name)} onChange={e=>void work(()=>permissions(e.target.checked?[...granted,tool.name]:granted.filter(name=>name!==tool.name)))}/>{actionNames[tool.remote_name] || tool.remote_name}</label>)}</fieldset>
        <form className="service-run" onSubmit={event=>{event.preventDefault();void work(async()=>{
          if(!selected || !granted.includes(selected.name))throw new Error('Enable this action for the selected agent first.');
          const conversation=await api<Conversation>('/conversations',post({agent_id:agentId}));
          await api<Run>('/runs',post({conversation_id:conversation.id,message:`${titles[provider]}: ${actionNames[selected.remote_name] || selected.remote_name}`,tool_request:{name:selected.name,arguments:args}}));
          onRun(conversation.id);
        });}}>
          <label>Action for {titles[provider]}<select required value={action} onChange={e=>{setAction(e.target.value);setArgs(Object.fromEntries(Object.keys(tools.find(tool=>tool.name===e.target.value)?.input_schema.properties || {}).map(key=>[key,''])));}}><option value="">Choose an action</option>{tools.filter(tool=>granted.includes(tool.name)).map(tool=><option value={tool.name} key={tool.name}>{actionNames[tool.remote_name] || tool.remote_name}</option>)}</select></label>
          {selected && Object.keys(selected.input_schema.properties || {}).map(key=><label key={key}>{fieldNames[key] || key}{key==='body' || key==='text'?<textarea required={selected.input_schema.required?.includes(key)} rows={3} maxLength={4000} value={args[key] || ''} onChange={e=>setArgs({...args,[key]:e.target.value})}/>:<input required={selected.input_schema.required?.includes(key)} maxLength={500} value={args[key] || ''} onChange={e=>setArgs({...args,[key]:e.target.value})}/>}</label>)}
          <button className="primary" disabled={busy || policyLoading || !selected || !agentId || service.status!=='connected'}>Review in chat</button>
        </form>
      </details>
    </>}
  </article>;
}

export default function ServiceConnections({agents,onRun}: {agents:Agent[];onRun:(id:string)=>void}) {
  const [services,setServices]=useState<Service[]>([]);
  const [error,setError]=useState('');
  const result=new URLSearchParams(window.location.search).get('mcp');
  async function load(){setServices(await api<Service[]>('/mcp/services'));}
  useEffect(()=>{void load().catch(e=>setError(e.message));},[]);
  return <section className="service-connections" aria-label="App connections">
    <p className="service-intro">Connect an account, choose agent permissions, then review actions in chat. Credentials stay private to your user.</p>
    {result && <p role="status" className={result.endsWith('-connected')?'stage4-notice':'stage4-error'}>{result.endsWith('-connected')?`${result.startsWith('github-')?'GitHub':'Gmail'} connected. Choose agent permissions below.`:result.endsWith('-cancelled')?'Sign-in cancelled. No new connection was saved.':'Sign-in could not be completed. Try again or contact your administrator.'}</p>}
    {error && <p role="alert" className="stage4-error">{error}</p>}
    <div className="service-cards">{services.map(service=><ServiceCard key={service.provider} service={service} agents={agents} refresh={load} onRun={onRun}/>)}</div>
  </section>;
}
