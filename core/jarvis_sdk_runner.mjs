// JARVIS SDK Runner — injected at runtime by cline_sdk_coding_client.py
// Placeholders: __LOG__, __DONE__, __WS__, __TWS__, __PROMPT__, __PROVIDER__, __MODEL__, __BURL__, __KEY__, __CORE__, __MXT__, __TMS__, __PMS__
import {readFileSync,writeFileSync,mkdirSync,readdirSync,existsSync} from 'node:fs';
import {execSync} from 'node:child_process';
import {pathToFileURL} from 'node:url';
import {createRequire} from 'node:module';
// FIX: disable undici HTTP keepAlive — prevents event loop blocking
// during long LLM streaming responses (app.claude.gg / Node 24+)
try {
    const _coreUrl = pathToFileURL(__CORE__);
    const _req = createRequire(_coreUrl);
    const {setGlobalDispatcher, Agent} = _req('undici');
    setGlobalDispatcher(new Agent({
        pipelining: 0,
        keepAliveTimeout: 4000,
        keepAliveMaxTimeout: 4000,
        bodyTimeout: 120000,       // abort if no body bytes for 120s
        headersTimeout: 60000,     // abort if no response headers for 60s
        connect: { timeout: 10000 }  // TLS validation ON (rejectUnauthorized default=true)
    }));
} catch(e) {
    // undici not available — continue without dispatcher fix
}

const LOG=__LOG__,DONE=__DONE__,WS=__WS__,PROMPT=__PROMPT__;
const PROVIDER=__PROVIDER__,MODEL=__MODEL__,BURL=__BURL__,KEY=__KEY__;
const CORE=__CORE__,MXT=__MXT__,TMS=__TMS__,PMS=__PMS__;
// TARGET_WS: user-specified project directory (--dir / proje:)
// Empty string means no target — use WS (JARVIS workspace) for pytest
const TWS=__TWS__;
const _PYTEST_DIR=(TWS&&TWS.length>0&&existsSync(TWS))?TWS:WS;
// _ACTIVE_DIR: directory where SDK tools (file ops, bash, pytest) operate
// If user specified a target workspace and it exists, use it; otherwise use JARVIS task workspace
const _ACTIVE_DIR=_PYTEST_DIR;

function lg(m){
    const l=`[${new Date().toISOString().slice(11,19)}] ${m}`;
    console.log(l);
    try{writeFileSync(LOG,l+'\n',{flag:'a'})}catch{}
}
// Artifact filter — available to all handlers (defined before any use)
const _AF_EXTS=['.bak','.tmp','.log','.orig','.swp','.pyc'];
const _AF_DIRS=['__pycache__','.pytest_cache','.mypy_cache'];
function _isArtifact(name){
    const lo=name.toLowerCase();
    for(const e of _AF_EXTS){if(lo.endsWith(e))return true;}
    for(const d of _AF_DIRS){if(lo===d)return true;}
    return false;
}
function _lsWS(){
    try{return readdirSync(WS).filter(x=>!x.startsWith('.')&&!_isArtifact(x));}catch{return[];}
}
// List files in TARGET_WS (user project dir) — used for pytest discovery when --dir is set
function _lsTWS(){
    if(!TWS||TWS.length===0)return[];
    try{return readdirSync(TWS).filter(x=>!x.startsWith('.')&&!_isArtifact(x));}catch{return[];}
}
function dn(ok,er,fi,rc,out){
    _safe_done(ok,er,fi,rc,out);
}

try{writeFileSync(LOG,'')}catch{}
lg('SDK runner v3');
mkdirSync(WS,{recursive:true});

// Safety net: write done_file on exit if not already written
let _done_written=false;
function _safe_done(ok,er,fi,rc,out){
    if(_done_written)return;
    _done_written=true;
    const _rec={success:ok,error:er||null,files:fi||[],pytest_rc:rc,pytest_output:out||'',
                workspace:WS,target_workspace:(TWS&&TWS.length>0)?TWS:null};
    try{writeFileSync(DONE,JSON.stringify(_rec));}catch{}
    lg(`DONE ok=${ok} er=${er||'null'} tws=${_rec.target_workspace||'none'}`);
}
process.on('exit',()=>{
    if(!_done_written){
        const f=_lsWS();
        _safe_done(f.length>0,'PROCESS_EXIT_NO_DONE',f,-1,'');
    }
});

// Catch socket/network errors that bypass agent.run() try/catch
// These fire as unhandledRejection or uncaughtException in Node
process.on('unhandledRejection',(reason,promise)=>{
    const msg=(reason?.message||String(reason)||'').toLowerCase();
    const isSocket=msg.includes('und_err_socket')||msg.includes('socketerror')||
                   msg.includes('other side closed')||msg.includes('connection reset')||
                   msg.includes('econnreset')||msg.includes('socket hang up')||
                   msg.includes('epipe')||msg.includes('network');
    lg(`unhandledRejection socket=${isSocket}: ${String(reason?.message||reason).slice(0,120)}`);
    if(!_done_written){
        const f=_lsWS();
        const errCode=isSocket?`SOCKET_UNHANDLED:${String(reason?.message||reason).slice(0,80)}`
                               :`UNHANDLED_REJECTION:${String(reason?.message||reason).slice(0,80)}`;
        _safe_done(false,errCode,f,-1,'');
    }
    // Exit with code 2 so Python side knows it was an unhandled error
    setTimeout(()=>process.exit(2),200);
});

process.on('uncaughtException',(err)=>{
    const msg=(err?.message||String(err)||'').toLowerCase();
    const isSocket=msg.includes('und_err_socket')||msg.includes('socketerror')||
                   msg.includes('other side closed')||msg.includes('connection reset')||
                   msg.includes('econnreset')||msg.includes('socket hang up')||
                   msg.includes('epipe')||msg.includes('network');
    lg(`uncaughtException socket=${isSocket}: ${String(err?.message||err).slice(0,120)}`);
    if(!_done_written){
        const f=_lsWS();
        const errCode=isSocket?`SOCKET_UNCAUGHT:${String(err?.message||err).slice(0,80)}`
                               :`UNCAUGHT_EXCEPTION:${String(err?.message||err).slice(0,80)}`;
        _safe_done(false,errCode,f,-1,'');
    }
    setTimeout(()=>process.exit(2),200);
});

// Import @cline/core
let core;
try{
    core=await import(pathToFileURL(CORE).href);
    lg('core ok');
}catch(e){
    dn(false,`IMPORT:${e.message?.slice(0,80)}`,[],-1,'');
    process.exit(1);
}

const {createAgentRuntime,createBuiltinTools,createProviderConfig}=core;

// Provider config
let pc;
try{
    pc=createProviderConfig({provider:PROVIDER,model:MODEL,apiKey:KEY,baseUrl:BURL});
    lg('prov ok');
}catch(e){
    dn(false,`PROV:${e.message?.slice(0,80)}`,[],-1,'');
    process.exit(1);
}

// Builtin tools — use _ACTIVE_DIR so file/bash tools operate in the target project dir
let tools=[];
try{
    tools=createBuiltinTools({cwd:_ACTIVE_DIR,workspaceRoot:_ACTIVE_DIR,enableSubmitAndExit:true,executorOptions:{bash:{cwd:_ACTIVE_DIR}}});
    lg(`tools=${Array.isArray(tools)?tools.length:0} names=${Array.isArray(tools)?tools.map(t=>t.name||t.id||'?').join(','):''}`);
}catch(e){
    lg(`tools warn:${e.message?.slice(0,60)}`);
}

// Agent runtime
let agent;
try{
    agent=createAgentRuntime({...pc,cwd:_ACTIVE_DIR,workspaceRoot:_ACTIVE_DIR,mode:'act',tools:Array.isArray(tools)?tools:[]});
    lg('agent ok');
}catch(e){
    dn(false,`AGENT:${e.message?.slice(0,80)}`,[],-1,'');
    process.exit(1);
}

// Helper: detect tool-loop errors
function _is_tool_loop_msg(msg){
    const m=(msg||'').toLowerCase();
    return m.includes('consecutive identical calls')||
           m.includes('identical tool calls')||
           m.includes('stopping to avoid a loop')||
           m.includes('repeated tool')||
           m.includes('tool loop')||
           m.includes('tool_execution_failed');
}
// Finish with TOOL_LOOP - terminate old session
function _finish_tool_loop(errMsg){
    if(_done_written) return;
    lg('[TOOL_LOOP] old session terminated: '+errMsg.slice(0,120));
    const f2=_lsWS();
    _safe_done(false,'TOOL_LOOP:'+errMsg.slice(0,120),f2,-1,'');
    setTimeout(()=>process.exit(1),300);
}

// Subscribe for logging
let tc=0;
agent.subscribe(ev=>{
    try{
        const t=ev.type||'';
        if(t==='tool-started'||t==='tool_call'||t==='tool_use'){
            tc++;
            lg(`T[${tc}]:${ev.toolName||ev.name||t}`);
            if(tc>MXT){lg('MAX_TOOLS');process.exit(1);}
        } else if(t==='tool-finished'||t==='tool_result'){
            lg(`TF[${tc}]:done`);
        } else if(t==='run-error'||t==='error'){
            const errMsg=ev.error?.message||ev.message||JSON.stringify(ev).slice(0,200);
            lg('ERR:'+errMsg.slice(0,200));
            if(_is_tool_loop_msg(errMsg)){_finish_tool_loop(errMsg);}
        } else if(t==='tool-execution-failed'||t==='tool_execution_failed'){
            const errMsg=ev.error?.message||ev.message||JSON.stringify(ev).slice(0,200);
            lg('TOOL_EXEC_FAIL:'+errMsg.slice(0,200));
            if(_is_tool_loop_msg(errMsg)){_finish_tool_loop(errMsg);}
        } else if(t!=='assistant-text-delta'&&t!=='text'&&t!=='turn-started'&&t!=='turn-finished'){
            lg(`EV:${t}`);
        }
    }catch(ex){lg('sub-ex:'+ex.message?.slice(0,40));}
});

// Timeout — write SDK_TIMEOUT done_file before exiting so Python
// classifies it as SDK_TIMEOUT (not PROCESS_EXIT_NO_DONE/transient)
const tmr=setTimeout(()=>{
  lg('TIMEOUT');
  try{
    const _flist=_lsWS();
    writeFileSync(DONE,JSON.stringify({success:false,error:'SDK_TIMEOUT',
      files:_flist,pytest_rc:-1,pytest_output:''}));
    lg('TIMEOUT_DONE_WRITTEN');
  }catch(e){lg('TIMEOUT_DONE_ERR:'+String(e).slice(0,60));}
  setTimeout(()=>process.exit(1),200);
},TMS);

// Build prompt — if user specified a target workspace (--dir), tell the agent
// to create ALL project files there. JARVIS workspace (WS) is only for
// internal task state files (.jarvis_agent.log, .jarvis_done.json etc.)
// NOTE: _ACTIVE_DIR is declared at top of file (line 34) — do not redeclare here
// Ensure target dir exists
if(TWS && TWS.length > 0 && !existsSync(TWS)){
    try{ mkdirSync(TWS, {recursive:true}); lg(`mkdir TWS=${TWS}`); }
    catch(e){ lg(`mkdir TWS err: ${e.message?.slice(0,80)}`); }
}
const FULL_PROMPT=`You are working in directory: ${_ACTIVE_DIR}
All files MUST be created inside: ${_ACTIVE_DIR}
${TWS && TWS.length > 0 ? `\nIMPORTANT: The user's project directory is: ${TWS}\nCreate ALL source files, test files, and project files in: ${TWS}\nDo NOT create project files in: ${WS}` : ''}

${PROMPT}

Do not ask questions. Complete all tasks now.`;

// Retry helper for transient network/socket errors
const MAX_RETRIES=3;
const RETRY_DELAYS=[2000,5000,15000]; // exponential backoff ms
function _is_transient(err){
    const m=(err?.message||err?.code||'').toLowerCase();
    return m.includes('und_err_socket')||m.includes('socketerror')||
           m.includes('connection reset')||m.includes('connection closed')||
           m.includes('econnreset')||m.includes('econnrefused')||
           m.includes('other side closed')||m.includes('network')||
           m.includes('socket hang up')||m.includes('epipe');
}
async function _sleep(ms){return new Promise(r=>setTimeout(r,ms));}

// Per-attempt timeout: shorter than total TMS so retries have time.
// FIX: Do NOT use TMS as per-attempt timeout — that leaves no time for retries.
// Use 60% of TMS for attempt 0, 30% for later attempts (min 60s, max 7min).
const _PER_ATTEMPT_BASE = Math.min(Math.floor(TMS * 0.6), 420000); // max 7min
// P1 FIX: Increased from 0.3×TMS (126s) to 0.5×TMS (210s).
// Evidence: sdk_1792400443 — EV:run-finished fired but agent.run() took 48s
// more to resolve (submit_and_exit cleanup + LLM round-trip). 126s was
// too short for that final step under gateway latency.
const _PER_ATTEMPT_RETRY = Math.min(Math.floor(TMS * 0.5), 270000); // max 4.5min
function _runWithTimeout(agentInst, prompt, timeoutMs){
    return Promise.race([
        agentInst.run(prompt),
        new Promise((_,reject)=>
            setTimeout(()=>reject(new Error(`AGENT_RUN_TIMEOUT:${timeoutMs}ms`)), timeoutMs)
        )
    ]);
}

lg('calling agent.run (with retry, fresh agent per attempt)...');
let runResult=null;
let lastErr=null;
for(let attempt=0;attempt<=MAX_RETRIES;attempt++){
    // Check outer timeout still has budget
    if(_done_written){lg('outer timeout fired during retry loop — stop');break;}
    if(attempt>0){
        const delay=RETRY_DELAYS[Math.min(attempt-1,RETRY_DELAYS.length-1)];
        lg(`RETRY attempt=${attempt} delay=${delay}ms err=${lastErr?.message?.slice(0,60)}`);
        await _sleep(delay);
        if(_done_written){lg('outer timeout fired during retry sleep — stop');break;}
        // Re-create tools and agent on retry — old agent may have dead socket/stream
        // FIX: re-subscribe to new agent so logging/loop-detection works correctly
        try{
            tools=createBuiltinTools({cwd:_ACTIVE_DIR,workspaceRoot:_ACTIVE_DIR,enableSubmitAndExit:true,executorOptions:{bash:{cwd:_ACTIVE_DIR}}});
            lg(`retry-tools=${Array.isArray(tools)?tools.length:0}`);
        }catch(e){lg(`retry-tools warn:${e.message?.slice(0,60)}`);}
        try{
            agent=createAgentRuntime({...pc,cwd:_ACTIVE_DIR,workspaceRoot:_ACTIVE_DIR,mode:'act',tools:Array.isArray(tools)?tools:[]});
            // Re-subscribe for logging on new agent
            agent.subscribe(ev=>{
                try{
                    const t=ev.type||'';
                    if(t==='tool-started'||t==='tool_call'||t==='tool_use'){
                        tc++;
                        lg(`T[${tc}]:${ev.toolName||ev.name||t}`);
                        if(tc>MXT){lg('MAX_TOOLS');process.exit(1);}
                    } else if(t==='tool-finished'||t==='tool_result'){
                        lg(`TF[${tc}]:done`);
                    } else if(t==='run-error'||t==='error'){
                        const errMsg=ev.error?.message||ev.message||JSON.stringify(ev).slice(0,200);
                        lg('ERR:'+errMsg.slice(0,200));
                        if(_is_tool_loop_msg(errMsg)){_finish_tool_loop(errMsg);}
                    } else if(t!=='assistant-text-delta'&&t!=='text'&&t!=='turn-started'&&t!=='turn-finished'){
                        lg(`EV:${t}`);
                    }
                }catch(ex){lg('sub-ex:'+ex.message?.slice(0,40));}
            });
            lg(`retry-agent ok attempt=${attempt}`);
        }catch(e){
            lastErr=e;
            lg(`retry-agent fail: ${e.message?.slice(0,80)}`);
            break;
        }
    }
    // Use shorter timeout for retry attempts
    const _attemptTimeout = attempt===0 ? _PER_ATTEMPT_BASE : _PER_ATTEMPT_RETRY;
    try{
        runResult=await _runWithTimeout(agent, FULL_PROMPT, _attemptTimeout);
        lg(`run-done status=${runResult?.status} attempt=${attempt}`);
        lastErr=null;
        break;
    }catch(e){
        lastErr=e;
        lg(`run-threw attempt=${attempt}: ${e.message?.slice(0,120)}`);
        const isTimeout=e.message?.includes('AGENT_RUN_TIMEOUT');
        if(isTimeout){
            lg(`per-attempt timeout (${_attemptTimeout}ms) — will retry if attempts remain`);
            if(attempt>=MAX_RETRIES){
                lg(`max retries (${MAX_RETRIES}) exhausted after timeout`);
                break;
            }
            continue;
        }
        if(!_is_transient(e)){
            lg('non-transient error -- no retry');
            break;
        }
        if(attempt>=MAX_RETRIES){
            lg(`max retries (${MAX_RETRIES}) exhausted`);
            break;
        }
    }
}
clearTimeout(tmr);

if(lastErr&&!runResult){
    const f2=_lsWS();
    const isSocket=_is_transient(lastErr);
    const errMsg=(lastErr.message||String(lastErr)||'');
    const isToolLoop=errMsg.toLowerCase().includes('consecutive identical calls')||
                     errMsg.toLowerCase().includes('identical tool calls')||
                     errMsg.toLowerCase().includes('stopping to avoid a loop')||
                     errMsg.toLowerCase().includes('repeated tool')||
                     errMsg.toLowerCase().includes('tool loop');
    const errCode=isToolLoop?`TOOL_LOOP:${errMsg.slice(0,120)}`
                 :isSocket?`SOCKET_ERROR_RETRY_EXHAUSTED:${errMsg.slice(0,60)}`
                          :`RUN_THREW:${errMsg.slice(0,60)}`;
    lg(`error-classify isToolLoop=${isToolLoop} isSocket=${isSocket} code=${errCode.slice(0,60)}`);
    dn(false,errCode,f2,-1,'');
    process.exit(1);
}

// Collect files — from JARVIS workspace (always)
const files=_lsWS();
// Collect test files from TARGET_WS if specified, otherwise from WS
const _tw_files=(TWS&&TWS.length>0)?_lsTWS():files;
// Only real Python test files: test_*.py or *_test.py (never .bak, .tmp etc.)
const tf=_tw_files.filter(f=>
    f.endsWith('.py')&&
    (f.startsWith('test_')||f.endsWith('_test.py'))
);
// pytest runs in _PYTEST_DIR (TARGET_WS if set and exists, else WS)
lg(`pytest-dir=${_PYTEST_DIR} tests=${tf.length}`);

// Run pytest
let rc=-1,out='';
if(tf.length>0){
    try{
        out=execSync(`python -m pytest ${tf.map(f=>JSON.stringify(f)).join(' ')} -v 2>&1`,{cwd:_PYTEST_DIR,timeout:PMS,encoding:'utf-8'});
        rc=0;
        lg('pytest PASS');
    }catch(e){
        out=(e.stdout||e.message||'').slice(0,3000);
        rc=e.status||1;
        lg(`pytest rc=${rc}`);
    }
}

const ok=runResult?.status==='completed'&&(rc===0||tf.length===0);
dn(ok,ok?null:'FAILED',files,rc,out);
setTimeout(()=>process.exit(ok?0:1),500);
