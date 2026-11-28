import {useEffect,useRef} from 'react';
import {FileText, Plus, X} from 'lucide-react';
import type {ChatFile} from './api';

export type PendingFile = {name:string;data:string;image:boolean};
export const FILE_ACCEPT='.png,.jpg,.jpeg,.webp,.pdf,.txt,.md,.csv,.json,.py,.js,.ts,.tsx,.jsx,.html,.css,.log,.yaml,.yml,.xml,.sql';

export function FilePicker({files,onChange,onError,onImage,onReading,disabled}: {files:PendingFile[];onChange:(files:PendingFile[])=>void;onError:(error:string)=>void;onImage:()=>void;onReading:(reading:boolean)=>void;disabled:boolean}) {
  const input=useRef<HTMLInputElement>(null);
  const reading=useRef(false);
  const active=useRef(true);
  useEffect(()=>{active.current=true;return()=>{active.current=false;};},[]);
  async function select(selected:File[]) {
    if(reading.current)return;
    if(files.length+selected.length>3){onError('Attach up to 3 files per message.');return;}
    if(selected.some(file=>file.size>4*1024*1024)){onError('Each file must be 4 MiB or smaller.');return;}
    if(selected.some(file=>!file.size)){onError('Empty files cannot be attached.');return;}
    if(selected.some(file=>!FILE_ACCEPT.split(',').includes('.'+file.name.split('.').pop()?.toLowerCase()))){onError('Choose PNG, JPEG, WebP, PDF, or a supported text/code file.');return;}
    if(selected.reduce((total,file)=>total+file.size,0)+files.reduce((total,file)=>total+file.data.length*3/4,0)>8*1024*1024){onError('Attachments must total 8 MiB or less.');return;}
    reading.current=true;
    onReading(true);
    try {
      const added=await Promise.all(selected.map(file=>new Promise<PendingFile>((resolve,reject)=>{
        const reader=new FileReader();
        reader.onload=()=>resolve({name:file.name,data:String(reader.result).split(',')[1],image:/\.(png|jpe?g|webp)$/i.test(file.name)});
        reader.onerror=()=>reject(new Error('Could not read the selected file.'));
        reader.readAsDataURL(file);
      })));
      if(!active.current)return;
      onChange([...files,...added]);onError('');
      if(added.some(file=>file.image))onImage();
    } catch(e) {if(active.current)onError((e as Error).message);} finally {reading.current=false;if(active.current)onReading(false);}
  }
  return <><input ref={input} className="sr-only" tabIndex={-1} type="file" multiple accept={FILE_ACCEPT} aria-label="Attach local files" disabled={disabled} onChange={event=>{const selected=Array.from(event.target.files || []);event.target.value='';void select(selected);}}/>
    <button type="button" className="chat-shortcut" disabled={disabled} title="Attach images, PDFs, or text/code files from your computer" onClick={()=>input.current?.click()}><Plus size={16}/> Files</button></>;
}

export function PendingFiles({files,onChange,disabled}: {files:PendingFile[];onChange:(files:PendingFile[])=>void;disabled:boolean}) {
  if(!files.length)return null;
  return <div className="chat-file-preview" aria-label="Pending attachments">{files.map((file,index)=><div className="chat-file-chip" key={index}>
    {file.image ? <img src={`data:image/${/\.jpe?g$/i.test(file.name)?'jpeg':file.name.split('.').pop()?.toLowerCase()};base64,${file.data}`} alt={`Preview of ${file.name}`}/> : <FileText size={22}/>}
    <span title={file.name}>{file.name}</span><button type="button" className="icon-button" aria-label={`Remove ${file.name}`} disabled={disabled} onClick={()=>onChange(files.filter((_,i)=>i!==index))}><X size={15}/></button>
  </div>)}<small>{files.some(file=>file.image)?'Images use Gemini. ':' '}Files stay in this chat · 4 MiB per file</small></div>;
}

export function MessageFiles({files}: {files?:ChatFile[]}) {
  if(!files?.length)return null;
  return <div className="message-files" aria-label="Attached files">{files.map(file=><a key={file.id} href={`/api/v1/chat/files/${file.id}`} target="_blank" rel="noopener noreferrer" className="chat-file-chip">
    {file.media_type.startsWith('image/') ? <img loading="lazy" src={`/api/v1/chat/files/${file.id}`} alt={file.name}/> : <FileText size={22}/>}
    <span>{file.name}</span>
  </a>)}</div>;
}
