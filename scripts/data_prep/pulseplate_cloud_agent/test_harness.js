/* Offline executable tests for the actual Apps Script functions. */
import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';
const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ORACLE_DOC_ID = 'synthetic_oracle_doc';
function pdfFixture() {
  const stream='BT /F1 12 Tf 20 100 Td (Report) Tj ET\n';
  const objects=['<< /Type /Catalog /Pages 2 0 R >>','<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
    '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
    '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
    '<< /Length '+Buffer.byteLength(stream)+' >>\nstream\n'+stream+'endstream'];
  let text='%PDF-1.4\n'; const offsets=[];
  objects.forEach((obj,index) => { offsets.push(Buffer.byteLength(text)); text+=(index+1)+' 0 obj\n'+obj+'\nendobj\n'; });
  const xref=Buffer.byteLength(text);
  text+='xref\n0 6\n0000000000 65535 f \n'+offsets.map((offset) => String(offset).padStart(10,'0')+' 00000 n \n').join('')+
    'trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n'+xref+'\n%%EOF\n';
  return Buffer.from(text);
}
const PDF_FIXTURE = pdfFixture();
const PNG_FIXTURE = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGP4z8DwHwAFAAH/iZk9HQAAAABJRU5ErkJggg==', 'base64');
function invalidPdfFixture() {
  const prefix='%PDF-1.4\n1 0 obj\n<< /Type /Catalog /Root 1 0 R >>\nendobj\n';
  const xref=Buffer.byteLength(prefix), start=prefix+'xref\ninvalid\n';
  const tail='startxref\n'+xref+'\n%%EOF\n';
  return Buffer.from(start+' '.repeat(250-Buffer.byteLength(start)-Buffer.byteLength(tail))+tail);
}
const INVALID_PDF = invalidPdfFixture();
const INVALID_PNG = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAABUlEQVRhYmNkZQ8pdrEAAAAASUVORK5CYII=', 'base64');

function blob(value, mime, name) {
  const data = typeof value === 'string' ? Buffer.from(value, 'utf8') : Buffer.from(value.map((n) => n & 255));
  return {getBytes: () => Array.from(data, (n) => n > 127 ? n - 256 : n),
    getDataAsString: () => data.toString('utf8'), getContentType: () => mime, mime, name};
}
function response(status, value, binary) {
  const text = binary ? '' : JSON.stringify(value);
  return {getResponseCode: () => status, getContentText: () => text,
    getBlob: () => blob(binary ? Array.from(binary) : text)};
}
function harness(options = {}) {
  const state = {principal: 'owner@example.test', scope: true, locked: false, calls: [],
    version: '8', oracleVersion:'7', oracleModified:'2026-09-30T20:56:29.749Z',
    outputs: new Map(), nextFile: 1, csv: null, mode: 'ok', artifacts: [],
    turns: [], items: [], created: [], createAttempts: 0, probes: [], timeline: [], reports: [], chartRows: [],
    nextTicket: 1, nextSession: 1, now: options.now ?? Date.now(), noReadback: false,
    propertyWrites: 0, driveReads: 0, htmlOutputs: 0, missingScopes: [], authorizationRequests: []};
  class MockDate extends Date {
    constructor(...args) { super(...(args.length ? args : [state.now])); }
    static now() { return state.now; }
  }
  const props = new Map([
    ['PP_ALLOWED_USERS', JSON.stringify(['owner@example.test'])],
    ['PP_OWNER_EMAIL', 'owner@example.test'], ['PP_ENABLED', 'true'], ['PP_MONTHLY_REQUEST_LIMIT', '10'],
    ['PP_SESSION_LIMIT_CENTS', '25'],
    ['PP_ACCOUNT1_ORG', 'org_one'], ['PP_ACCOUNT1_PROJECT', 'proj_one'],
    ['PP_ACCOUNT2_ORG', 'org_two'], ['PP_ACCOUNT2_PROJECT', 'proj_two'],
    ['PP_ACCOUNT1_KEY', 'synthetic-credential-one'], ['PP_ACCOUNT2_KEY', 'synthetic-credential-two']
  ]);
  const roles=['nutrition','productGoals','projectAssistant','foodDatabase','literature','menuCalculations'];
  const bindings={owner:'owner@example.test',folder:'synthetic_folder',pilot:'input_1',oracleDoc:ORACLE_DOC_ID,
    sportsSheet:'synthetic_sheet',writer:'writer@example.test',
    sources:Object.fromEntries(roles.map((role) => [role,'fixture_'+role]))};
  props.set('PP_PRIVATE_BINDINGS',JSON.stringify(bindings));
  const store = {getProperty: (key) => props.get(key) || null,
    setProperty: (key, value) => {
      state.propertyWrites++;
      const failure=state.failSet && state.failSet(key,String(value));
      if (failure==='before') throw Error('synthetic storage failure');
      const entries=new Map(props); entries.set(key,String(value));
      const total=[...entries].reduce((sum,[name,item]) => sum+Buffer.byteLength(name)+Buffer.byteLength(item),0);
      if (Buffer.byteLength(String(value)) > 9*1024 || total > 500*1024) throw Error('synthetic property quota');
      props.set(key, String(value));
      if (failure==='after') throw Error('synthetic uncertain storage');
      if (state.onSet) state.onSet(key);
    },
    deleteProperty: (key) => {
      state.propertyWrites++;
      const failure=state.failDelete && state.failDelete(key);
      if (failure==='before') throw Error('synthetic delete failure');
      props.delete(key);
      if (failure==='after') throw Error('synthetic uncertain delete');
    }, getProperties: () => Object.fromEntries(props)};
  const originalCsv = () => {
    const header = [
      'ID продукта','Продукт','Состояние','Ккал / 100 г','Б / 100 г','Ж / 100 г',
      'У / 100 г','Клетчатка / 100 г','Натрий мг / 100 г','FDC ID',
      'Исходное название USDA','Источник','Проверено','Выпуск данных'
    ];
    const row = ['P1','"Овсянка; цельная"','сырой','100','1,5','0','','2','5','12345',
      'Oats','https://fdc.nal.usda.gov/food/12345','да','USDA SR Legacy 2018'];
    return '\uFEFF' + header.join(';') + '\r\n' + row.join(';') + '\r\n';
  };
  state.csv = Array.from(Buffer.from(originalCsv()));
  const mock = {
    Buffer, Date: MockDate,
    PropertiesService: {getScriptProperties: () => store},
    Session: {getActiveUser: () => ({getEmail: () => { if (state.sessionUnavailable) throw Error('unavailable'); return state.principal; }})},
    ScriptApp: {AuthMode: {FULL:'FULL'}, AuthorizationStatus: {NOT_REQUIRED:'NOT_REQUIRED'},
      getAuthorizationInfo: (mode, scopes) => { state.authorizationRequests.push({mode, scopes:[...scopes]});
        return {getAuthorizationStatus: () => state.scope && !state.missingScopes.some((scope) => scopes.includes(scope)) ? 'NOT_REQUIRED' : 'REQUIRED'}; }},
    HtmlService: {createHtmlOutputFromFile: (name) => { state.htmlOutputs++; return 'HTML:' + name; },
      createHtmlOutput: (html) => { state.reports.push(html); return {getAs: () => {
        if (state.conversionMode==='throw') throw Error('conversion unavailable');
        const bytes=state.conversionMode==='bad_pdf'?PDF_FIXTURE.subarray(0,100):
          ['invalid_xref','counterexamples'].includes(state.conversionMode)?INVALID_PDF:PDF_FIXTURE;
        return blob(Array.from(bytes),state.conversionMode==='pdf_mime'?'text/plain':'application/pdf');
      }}; }},
    Charts: {ColumnType:{STRING:'STRING',NUMBER:'NUMBER'}, newDataTable: () => {
      const rows=[]; const builder={addColumn: () => builder,addRow: (row) => { rows.push(row); return builder; },
        build: () => { state.chartRows=rows; return rows; }}; return builder;
    }, newColumnChart: () => { const builder={setDataTable: () => builder,setDimensions: () => builder,
      build: () => ({getAs: () => {
        if (state.onChart) state.onChart();
        const bytes=state.conversionMode==='bad_png'?PNG_FIXTURE.subarray(0,24):
          ['invalid_zlib','counterexamples'].includes(state.conversionMode)?Buffer.from(INVALID_PNG):Buffer.from(PNG_FIXTURE);
        if (state.conversionMode==='corrupt_png') bytes[35]^=1;
        return blob(Array.from(bytes),state.conversionMode==='png_mime'?'text/plain':'image/png');
      }})}; return builder; }},
    Utilities: {DigestAlgorithm: {SHA_256:'SHA_256'}, newBlob: blob,
      computeDigest: (_alg, bytes) => Array.from(crypto.createHash('sha256').update(Buffer.from(bytes.map((n) => n & 255))).digest()),
      base64Encode: (bytes) => Buffer.from(bytes.map((n) => n & 255)).toString('base64'),
      getUuid: () => 'ticket-' + state.nextTicket++},
    LockService: {getScriptLock: () => ({tryLock: () => { if (state.locked) return false; state.locked = true; return true; },
      releaseLock: () => { state.locked = false; }})},
    Drive: {Files: {get: (id) => {
      state.driveReads++;
      if (id===bindings.folder && state.folderMetadata) return state.folderMetadata;
      if (id===bindings.folder) return {id,mimeType:'application/vnd.google-apps.folder',trashed:false,
        inheritedPermissionsDisabled:true,permissions:[{emailAddress:bindings.owner,type:'user',role:'owner'},
          {emailAddress:bindings.writer,type:'user',role:'writer'}]};
      if (id === ORACLE_DOC_ID) {
        if (state.oracleUnavailable) throw Error('not available');
        return {id, mimeType:'application/vnd.google-apps.document', version:state.oracleVersion,
          modifiedTime:state.oracleModified};
      }
      if (!['input_1','input_2'].includes(id)) throw Error('missing');
      if (state.csvUnavailable) throw Error('temporarily inaccessible');
      return {id, mimeType:'text/csv', version:state.version, size:String(state.csv.length)};
    }}},
    DriveApp: {
      getFileById: (id) => {
        state.driveReads++;
        if (['input_1','input_2'].includes(id)) return {getBlob: () => blob(state.csv)};
        const output = state.outputs.get(id);
        if (!output) throw Error('missing');
        return {getId: () => state.wrongId?'other_file':id, getName: () => output.name, getBlob: () => blob(state.noReadback ? [1,2,3] : output.bytes),
          getMimeType: () => output.mime,
          getParents: () => { let done=false; return {hasNext: () => !done, next: () => { done=true; return {getId: () => state.wrongParent?'other_folder':output.folder}; }}; }};
      },
      getFolderById: (id) => { state.driveReads++; return {getId: () => state.wrongFolder?'other_folder':id, createFile: (content) => {
        state.createAttempts++;
        if (state.mode === 'drive_unknown' || state.failCreateAt === state.nextFile) throw Error('ambiguous creation');
        const fileId = 'file_' + state.nextFile++;
        state.outputs.set(fileId, {bytes: content.getBytes(), mime: content.mime, folder:id, name:content.name});
        state.created.push(fileId);
        if (state.onFile) state.onFile();
        if (state.failCreateAfter) throw Error('ambiguous creation after write');
        return {getId: () => fileId};
      }}; }
    },
    UrlFetchApp: {fetch: (url, options) => {
      state.timeline.push({url,method:options.method});
      if (url.startsWith('https://api.openai.com/v1/agents/sessions?limit=1&metadata%5Bpulseplate_job_id%5D=')) {
        state.probes.push({url,options});
        if (state.onProbe) state.onProbe('sessions');
        if (state.probeMode==='sessions_timeout') throw Error('timeout');
        if (['sessions401','sessions403','sessions404'].includes(state.probeMode)) return response(Number(state.probeMode.slice(-3)),{});
        if (state.probeMode==='sessions_malformed') return response(200,{data:'bad'});
        if (state.probeMode==='sessions_mismatch') return response(200,{object:'list',data:[{id:'old',metadata:{pulseplate_job_id:'other'}}],has_more:false});
        return response(200,{object:'list',data:[],has_more:false,first_id:null,last_id:null});
      }
      if (url.startsWith('https://api.openai.com/v1/agents/sessions?limit=100&metadata')) {
        state.probes.push({url,options});
        return response(200,{object:'list',data:Object.values(state.sessions || {}),has_more:!!state.recoveryIncomplete,
          last_id:Object.values(state.sessions || {}).at(-1)?.id || null});
      }
      if (url==='https://api.openai.com/v1/models/gpt-6.1-terra') {
        state.probes.push({url,options});
        if (state.onProbe) state.onProbe('model');
        if (state.probeMode==='model_timeout') throw Error('timeout');
        if (['model401','model403','model404'].includes(state.probeMode)) return response(Number(state.probeMode.slice(-3)),{});
        if (state.probeMode==='model_malformed') return response(200,{});
        return response(200,{object:'model',id:state.probeMode==='model_mismatch'?'other':'gpt-6.1-terra',created:1,owned_by:'openai'});
      }
      if (url.startsWith('https://api.nal.usda.gov/fdc/v1/')) {
        if (state.onPublicLookup) state.onPublicLookup();
        (state.usdaCalls ||= []).push({url,options});
        if (state.usdaUnavailable) return response(429,{});
        return url.includes('foods/search?') ? response(200,{foods:[{fdcId:987654,dataType:'Foundation'}]}) :
          response(200,{fdcId:987654,dataType:'Foundation',foodNutrients:[{id:1}]});
      }
      state.calls.push({url, options});
      assert.ok(url.startsWith('https://api.openai.com/v1/agents/sessions'));
      assert.equal(options.followRedirects, false);
      if (url === 'https://api.openai.com/v1/agents/sessions') {
        if (state.mode === 'timeout') throw Error('timeout');
        if (state.mode === 'credit') return response(429, {error:{code:'credit_balance_exhausted'}});
        if (state.mode === 'rate') return response(429, {error:{code:'rate_limit_exceeded'}});
        if (state.mode === 'auth') return response(401, {error:{code:'invalid_api_key'}});
        const session = {status:state.createStatus || 'idle',vault_ids:[],metadata:JSON.parse(options.payload).metadata,id:'sess_' + state.nextSession++, agent:{model:'gpt-6.1-terra', reasoning:{effort:'max'},
          tools:[],multi_agent:{enabled:false}},
          environment:{type:'openai_hosted',network:{access:'disabled'}},
          spend_control:{limit:JSON.parse(options.payload).spend_control.limit,consumed:0}};
        if (state.mode === 'missing_budget') delete session.spend_control;
        if (state.mode === 'mismatch_budget') session.spend_control.limit++;
        if (state.mode === 'unsupported_budget') return response(400, {error:{code:'invalid_request_error'}});
        if (state.beforeCreateReply) state.beforeCreateReply(session);
        (state.sessions ||= {})[session.id]=session;
        if (state.lostCreate) throw Error('lost response after creation');
        if (state.omitCreateStatus) { const partial={...session}; delete partial.status; return response(200,partial); }
        return response(200, session);
      }
      if (url.endsWith('/events')) {
        if (state.onEvent) state.onEvent();
        if (state.mode === 'event_timeout') throw Error('timeout');
        if (state.mode === 'event_credit') return response(429, {error:{code:'credit_balance_exhausted'}});
        return response(200, {});
      }
      const sessionLookup = /\/sessions\/(sess_\d+)$/.exec(url);
      if (sessionLookup) return response(200, state.sessions[sessionLookup[1]]);
      if (url.includes('/turns/turn_1/items?') && state.itemsPages) {
        const key=new URL(url).searchParams.get('after') || 'initial';
        return response(200,state.itemsPages[key] || {});
      }
      if (url.includes('/turns/turn_1/items?')) return response(200, {data:state.items, has_more:false,last_id:state.items.at(-1)?.id || null});
      if (url.includes('/turns?')) return response(200, {data:state.turns,has_more:false,last_id:state.turns.at(-1)?.id || null});
      if (url.includes('/artifacts?')) {
        if (state.mode === 'page_missing') return response(200, {data:state.artifacts,has_more:true,last_id:null});
        return response(200, {data:state.artifacts,has_more:false,last_id:state.artifacts.at(-1)?.id || null});
      }
      const match = /\/artifacts\/(art_\d+)\/content$/.exec(url);
      if (match) return response(200, null, state.binary[match[1]]);
      throw Error('unexpected endpoint');
    }}
  };
  const ctx = vm.createContext(mock);
  for (const name of ['Csv.gs', 'Code.gs', 'AgentsApi.gs', 'DriveOutputs.gs']) {
    let source=fs.readFileSync(path.join(__dirname, name), 'utf8');
    if (name==='Code.gs' && options.curatedVersion) source=source.replace('pp-food-research-v2',options.curatedVersion);
    vm.runInContext(source, ctx, {filename:name});
  }
  const sources = Object.values(bindings.sources).map((id, index) => ({id, sequence:index + 1, sha256:'a'.repeat(64)}));
  const pack = {version:'v1', sources, oracleDoc:{id:ORACLE_DOC_ID,
    version:state.oracleVersion, modifiedTime:state.oracleModified}};
  props.set('PP_CONTEXT_PACK', JSON.stringify(pack));
  const space = ctx.readSpaceReference_;
  ctx.readSpaceReference_ = (id) => sources.find((v) => v.id === id);
  const tickets=ctx.getAccountSetup();
  for (const account of ['account1','account2']) ctx.recordAccountObservation({account,
    ticket:tickets.find((entry) => entry.account === account).ticket,
    balanceCents:1000,dashboardConfirmed:true,fullBalanceConfirmed:true,autoRechargeOff:true,prepaidOnlyConfirmed:true});
  const request = (id='11111111-1111-4111-8111-111111111111') => ({requestId:id,fileId:'input_1',delimiter:';',question:'У каких отсутствует отметка?'});
  function readyOutputs(sessionId='sess_1', delimiter=';') {
    const parsed = ctx.parseFoodCsv_(state.csv, delimiter);
    const draft = Buffer.from(ctx.privateAnalysisCsv_(parsed));
    state.binary = {
      art_1:Buffer.from('%PDF-1.4\n%%EOF\n'),
      art_2:Buffer.from([137,80,78,71,13,10,26,10,0,0,0,13,73,72,68,82,0,0,0,1,0,0,0,1]),
      art_3:draft,
      art_4:Buffer.from(JSON.stringify(state.proposal || {version:2,operation:'blank_verification',field:null,limit:null,sourceIds:['USDA']}))
    };
    state.artifacts = Object.keys(state.binary).map((id, i) => ({id,session_id:sessionId,turn_id:'turn_1',
      path:['/workspace/outputs/report.pdf','/workspace/outputs/chart.png','/workspace/outputs/draft.csv','/workspace/outputs/findings.json'][i], size_bytes:state.binary[id].length}));
    state.turns = [{id:'turn_1',session_id:sessionId,subagent_id:null,status:'completed',error:null}];
    state.items = [{id:'item_1',turn_id:'turn_1',type:'message',role:'assistant',phase:'final_answer',status:'completed'}];
  }
  return {ctx, state, props, pack, space, request, readyOutputs, originalCsv};
}
function observe(h, account, balanceCents) {
  const ticket=h.ctx.getAccountSetup().find((entry) => entry.account===account).ticket;
  return h.ctx.recordAccountObservation({account,ticket,balanceCents,dashboardConfirmed:true,
    fullBalanceConfirmed:true,autoRechargeOff:true,prepaidOnlyConfirmed:true});
}
function jobId(i) { return '00000000-0000-4000-8000-' + i.toString(16).padStart(12,'0'); }
function syntheticRows(h, rows) {
  const header=h.originalCsv().replace(/^\uFEFF/,'').split('\r\n')[0];
  const quote=(value) => '"'+String(value).replace(/"/g,'""')+'"';
  return Array.from(Buffer.from(header+'\r\n'+rows.map((row) => row.map(quote).join(';')).join('\r\n')+'\r\n'));
}
function rowValues(id, name, state, nutrients, fdc, source, flag, version='synthetic-v1') {
  return [id,name,state,...nutrients,fdc,name,source,flag,version];
}
function questionProposal(operation, field=null, limit=null) {
  return {version:2,operation,field,limit,sourceIds:['USDA']};
}
function rowFor(html, id) {
  const match=html.indexOf('>'+id+'</span>');
  assert.ok(match>=0,id);
  const start=html.lastIndexOf('<tr>',match), end=html.indexOf('</tr>',match);
  assert.ok(start>=0 && end>match,id);
  return html.slice(start,end+5);
}
function reconcile(h, job, reference='receipt_123', charge=25) {
  laterObservation(h,job);
  const setup=h.ctx.getReconciliationSetup(job.id);
  return h.ctx.recordReconciliation({ticket:setup.ticket,jobId:job.id,reference,
    finalChargeDecimal:(charge/100).toFixed(2),hostedStopped:true,finalChargeIncluded:true,evidenceConfirmed:true,
    upperBoundConfirmed:true,completeCostsConfirmed:true,closedAtOrBeforeBalance:true});
}
function laterObservation(h, job) {
  const stored=JSON.parse(h.props.get('PP_JOB_'+job.id));
  const account=stored.reservation.account;
  const current=JSON.parse(h.props.get('PP_ACCOUNT_OBSERVATION_'+account));
  if (current.checkedAt <= stored.terminal[0]) {
    h.state.now=Math.max(h.state.now,stored.terminal[0]+1);
    observe(h,account,current.balanceCents);
  }
}
function fixtureScript(html) {
  const lines=html.split('\n');
  const opening='  <script>', closing='  </script>';
  const first=lines.indexOf(opening), last=lines.indexOf(closing);
  assert.ok(first>=0 && last>first && lines.lastIndexOf(opening)===first &&
    lines.lastIndexOf(closing)===last,'expected one ordered fixture script');
  const body=lines.slice(first+1,last).join('\n');
  assert.ok(body.trim(),'empty fixture script');
  return body;
}
function uiHarness(existingStorage) {
  const state = {calls: [], behavior:'reject', storage:existingStorage || new Map()};
  const elements = new Map();
  function element() {
    return {value:'', checked:false, disabled:false, textContent:'', children:[], listeners:{},
      addEventListener(type, handler) { this.listeners[type]=handler; },
      appendChild(child) { this.children.push(child); }, replaceChildren() { this.children=[]; }};
  }
  for (const id of ['form','status','result','start','recovery','source','file','separator','question',
    'public-topic','refresh','paused-options','paused-confirm','paused-stop','account-setup','account-info','attest','account','balance','confirmed','full-balance','recharge-off','prepaid-only',
    'context-setup','context-info','context-confirmed','context-attest','new-job','previous-job',
    'oracle-metadata','oracle-info','reconcile-setup','reconcile-info','reconcile-no-session','reconcile-no-session-label','reconcile-known-session','reconcile-reference','reconcile-charge',
    'reconcile-stopped','reconcile-included','reconcile-evidence','reconcile-upper','reconcile-complete','reconcile-save','cycle-setup','cycle-info',
    'cycle-reference','cycle-amount','cycle-date','cycle-new','cycle-no-purchase','cycle-evidence','cycle-save',
    'output-setup','output-info','output-pdf-opened','output-png-opened','output-attest']) elements.set(id,element());
  elements.get('public-topic').value='none'; elements.get('source').value='pilot'; elements.get('separator').value=','; elements.get('question').value='вопрос';
  elements.get('new-job').disabled=true;
  const runner={withSuccessHandler(fn) { this.success=fn; return this; }, withFailureHandler(fn) { this.failure=fn; return this; },
    startJob(request) { state.calls.push({method:'startJob',request});
      if (state.delayStart) { state.startReply=this.success; return; }
      if (state.backendStart) { state.actualResponse=state.backendStart(request); this.success(state.actualResponse); }
      else if (state.behavior==='reject') this.success({status:'REJECTED',submission:'NOT_SENT',reason:'INVALID_CSV_HEADERS'});
      else this.failure({message:'network error'}); },
    stopPausedJob(input) { state.calls.push({method:'stopPausedJob',input});
      if (state.delayStop) { state.stopReply=this.success; return; }
      this.success({id:input.jobId,sessionId:input.sessionId,status:'STOPPED',reason:'OWNER_STOPPED_LOCAL_PROCESSING',outputs:[]}); },
    getJobStatus(id) { state.calls.push({method:'getJobStatus',id});
      if (state.lookupJob) this.success(state.lookupJob); else this.failure({message:'JOB_NOT_FOUND'}); },
    getAccountSetup() { this.success([{account:'account1',configured:true,organization:'org',project:'proj',ticket:'ticket'}]); },
    recordAccountObservation(input) { state.calls.push({method:'recordAccountObservation',input});
      this.success({account:'account1',checkedAt:'now',expiresAt:'later',balanceCents:input.balanceCents}); },
    getContextSetup() { this.success({version:'v1',sources:[],oracleDoc:{},curatedText:'{}',snapshotSha256:'a'.repeat(64)}); },
    getOracleDocumentMetadata() { this.success({id:'doc',version:'1',modifiedTime:'now'}); },
    getOutputObservationSetup(id) { this.success({ticket:'ticket',jobId:id,pdfId:'file_1',pngId:'file_2'}); },
    recordOutputObservation(input) { state.calls.push({method:'recordOutputObservation',input});
      this.success({state:'OWNER_REPORTED_OPENED_AS_OF',checkedAt:'now',expiresAt:'later'}); },
    getCreditCycleSetup(account) {
      const info={account,ticket:'ticket-cycle',organization:'org',project:'proj',openingCents:100,
        committedCents:0,outstandingCents:0,balanceCents:100,cycle:1};
      if (state.delayCycle) { const callback=this.success; (state.cycleReplies ||= []).push(() => callback(info)); return; }
      this.success(info);
    },
    recordCreditCycle(input) { state.calls.push({method:'recordCreditCycle',input}); this.success({cycle:2,carriedCents:0}); },
    getReconciliationSetup(id) {
      if (state.reconcileSetup) { this.success({...state.reconcileSetup,jobId:id}); return; }
      if (state.delayReconcile) {
        const callback=this.success; (state.reconcileReplies ||= []).push((ticket) =>
          callback({ticket,jobId:id,sessionId:'sess_'+id,organization:'org',project:'proj',status:'STOPPED'}));
        return;
      }
      this.success({ticket:'ticket',jobId:id,sessionId:'sess_1',status:'STOPPED',
      organization:'org',project:'proj',terminalObservedAt:'before',balanceCheckedAt:'now'}); },
    recordReconciliation(input) { state.calls.push({method:'recordReconciliation',input});
      this.success({jobId:input.jobId,checkedAt:'now'}); },
    recordContextObservation() { this.success({checkedAt:'now',expiresAt:'later'}); }};
  const context=vm.createContext({document:{getElementById:(id) => elements.get(id),createElement:element},
    sessionStorage:{getItem:(key) => state.storage.get(key) || null,setItem:(key,value) => state.storage.set(key,value),
      removeItem:(key) => state.storage.delete(key)}, google:{script:{run:runner}},
    crypto:{randomUUID:() => state.requestId || '11111111-1111-4111-8111-111111111111'}});
  const html=fs.readFileSync(path.join(__dirname,'Index.html'),'utf8');
  vm.runInContext(fixtureScript(html),context,{filename:'Index.html'});
  return {elements,state};
}

const scenarios = {
  ui_authority() {
    const noSession=uiHarness(), ns=(id) => noSession.elements.get(id);
    noSession.state.reconcileSetup={ticket:'signed-no-session',sessionId:null,status:'STOPPED'};
    ns('recovery').value=jobId(51); ns('reconcile-setup').listeners.click();
    assert.equal(ns('reconcile-known-session').hidden,true); assert.equal(ns('reconcile-no-session-label').hidden,false);
    ns('reconcile-reference').value='independent_record'; ns('reconcile-charge').value='0.00';
    ns('reconcile-no-session').checked=true; ns('reconcile-evidence').checked=true;
    ns('reconcile-evidence').listeners.input(); assert.equal(ns('reconcile-save').disabled,false);
    ns('reconcile-save').listeners.click(); const attested=noSession.state.calls.at(-1).input;
    assert.equal(attested.noSessionConfirmed,true); assert.equal(attested.hostedStopped,undefined);
    assert.equal(attested.completeCostsConfirmed,undefined); assert.equal(attested.finalChargeDecimal,'0.00');
    for (const delayed of [false,true]) {
      const tab=uiHarness(), el=(id) => tab.elements.get(id), a=jobId(44), b=jobId(45);
      tab.state.lookupJob={id:a,sessionId:'sess_a',status:'UNKNOWN',reason:'SESSION_BUDGET_REACHED',mayStopBudgetPause:true,outputs:[]};
      el('recovery').value=a; el('refresh').listeners.click(); assert.equal(el('paused-options').hidden,false);
      if (delayed) { tab.state.delayStop=true; el('paused-confirm').checked=true; el('paused-stop').listeners.click(); }
      tab.state.requestId=b; tab.state.delayStart=true; el('start').disabled=false; el('form').listeners.submit({preventDefault() {}});
      assert.equal(el('paused-options').hidden,true); el('recovery').value=a; el('paused-confirm').checked=true; el('paused-stop').listeners.click();
      if (delayed) tab.state.stopReply({id:a,sessionId:'sess_a',status:'STOPPED',outputs:[]});
      assert.equal(tab.state.calls.filter((c) => c.method==='stopPausedJob').length,delayed?1:0);
      assert.equal(tab.state.storage.get('pulseplate_job_id'),b);
      tab.state.startReply({id:b,sessionId:'sess_b',status:'RUNNING',outputs:[]});
      assert.equal(el('recovery').value,b); assert.equal(tab.state.storage.get('pulseplate_job_id'),b);
    }
    const open='  <script>', close='  </script>';
    assert.equal(fixtureScript([open,'safeFixture()',close].join('\n')),'safeFixture()');
    for (const lines of [[close],[open],[close,'code',open],[open,open,'code',close],[open,'code',close,close]]) {
      assert.throws(() => fixtureScript(lines.join('\n')),/expected one ordered fixture script/);
    }
    assert.throws(() => fixtureScript([open,'  ',close].join('\n')),/empty fixture script/);
    for (const reload of [false,true]) {
      const first=uiHarness(), typo=jobId(91), correct=jobId(92);
      first.elements.get('recovery').value=typo; first.elements.get('refresh').listeners.click();
      assert.equal(first.state.calls.length,1); assert.equal(first.state.calls[0].method,'getJobStatus');
      assert.equal(first.state.storage.has('pulseplate_job_id'),false);
      assert.equal(first.elements.get('start').disabled,false);
      const next=reload ? uiHarness(first.state.storage) : first;
      next.state.lookupJob={id:correct,status:'STOPPED',reason:'MESSAGE_NOT_SENT',outputs:[]};
      next.elements.get('recovery').value=correct; next.elements.get('refresh').listeners.click();
      assert.equal(next.state.calls.at(-1).id,correct);
      assert.equal(next.state.storage.get('pulseplate_job_id'),correct);
      assert.ok(next.state.calls.every((call) => call.method==='getJobStatus'));
    }
    const t=uiHarness(), el=(id) => t.elements.get(id), click=(id) => el(id).listeners.click();
    t.state.delayStart=true; t.state.requestId=jobId(2);
    el('form').listeners.submit({preventDefault() {}});
    el('recovery').value=jobId(1); click('refresh'); assert.equal(t.state.calls.length,1);
    assert.equal(t.state.storage.get('pulseplate_job_id'),jobId(2));
    el('recovery').value=jobId(2); click('refresh'); assert.equal(t.state.calls.length,1);
    t.state.startReply({id:jobId(2),status:'ADMISSION_BUSY',reason:'BUSY'});
    click('refresh'); assert.equal(t.state.calls.at(-1).method,'getJobStatus');
    assert.equal(el('start').disabled,false);
    t.state.delayStart=false; el('question').value='different';
    el('form').listeners.submit({preventDefault() {}});
    assert.equal(t.state.calls.at(-1).request,t.state.calls[0].request);
    t.state.delayReconcile=true; el('recovery').value=jobId(1); click('reconcile-setup');
    el('recovery').value=jobId(2); el('recovery').listeners.input(); click('reconcile-setup');
    assert.equal(t.state.reconcileReplies.length,1); t.state.reconcileReplies[0]('old');
    assert.equal(t.state.reconcileReplies.length,2); t.state.reconcileReplies[1]('new');
    el('reconcile-charge').value='0'; el('reconcile-reference').value='proof_123';
    for (const key of ['stopped','included','evidence','upper','complete']) el('reconcile-'+key).checked=true;
    el('reconcile-complete').listeners.input();
    assert.equal(el('reconcile-save').disabled,false); click('reconcile-save'); assert.equal(t.state.calls.at(-1).input.ticket,'new');
    click('reconcile-setup'); assert.equal(el('reconcile-evidence').checked,false);
    assert.equal(el('reconcile-charge').value,''); assert.equal(el('reconcile-reference').value,'');
    el('account').value='account1'; t.state.delayCycle=true; click('cycle-setup');
    el('cycle-new').checked=true; el('cycle-amount').value='9.00';
    el('account').value='account2'; el('account').listeners.change(); click('cycle-setup');
    assert.equal(t.state.cycleReplies.length,1); t.state.cycleReplies[0]();
    assert.equal(t.state.cycleReplies.length,2); t.state.cycleReplies[1](); assert.equal(el('cycle-new').checked,false);
    assert.equal(el('cycle-amount').value,''); assert.ok(el('cycle-info').textContent.includes('account2'));
  },
  private_destination() {
    const racing=harness(); const raceRequest=racing.request(); raceRequest.fileId='PILOT';
    const nativeGet=racing.ctx.Drive.Files.get;
    racing.ctx.Drive.Files.get=(id,options) => {
      if (id==='input_1') {
        const changed=JSON.parse(racing.props.get('PP_PRIVATE_BINDINGS')); changed.pilot='input_2';
        racing.props.set('PP_PRIVATE_BINDINGS',JSON.stringify(changed));
      }
      return nativeGet(id,options);
    };
    const rejected=racing.ctx.startJob(raceRequest); assert.equal(rejected.reason,'NOT_CONFIGURED');
    assert.equal(rejected.submission,'NOT_SENT'); assert.equal(racing.state.calls.length,0);
    assert.ok(!racing.props.has('PP_JOB_'+raceRequest.requestId)); assert.ok(!racing.props.has('PP_ADMISSION_STATE'));
    const h=harness(), binding=JSON.parse(h.props.get('PP_PRIVATE_BINDINGS'));
    const folder={id:binding.folder,mimeType:'application/vnd.google-apps.folder',trashed:false,inheritedPermissionsDisabled:true,
      permissions:[{type:'user',role:'owner',emailAddress:binding.owner},{type:'user',role:'writer',emailAddress:binding.writer}]};
    h.state.folderMetadata=folder; assert.equal(h.ctx.checkedFolder_(),binding.folder);
    folder.permissions[1]={type:'user',role:'owner',emailAddress:binding.owner.toUpperCase()};
    assert.throws(() => h.ctx.checkedFolder_(),/NOT_CONFIGURED/);
    folder.permissions[1]={type:'user',emailAddress:'unknown@example.test'};
    assert.throws(() => h.ctx.checkedFolder_(),/NOT_CONFIGURED/);
    folder.permissions[1]={type:'user',role:'writer',emailAddress:binding.writer};
    folder.permissions.push({type:'anyone',role:'reader',view:'metadata',permissionDetails:[{inherited:true}]});
    assert.equal(h.ctx.checkedFolder_(),binding.folder); delete folder.permissions[2].view;
    assert.equal(h.ctx.startJob(h.request()).reason,'NOT_CONFIGURED'); assert.equal(h.state.calls.length,0);
    h.props.set('PP_PRIVATE_BINDINGS',JSON.stringify({...binding,folder:binding.pilot}));
    assert.throws(() => h.ctx.doGet(),/NOT_CONFIGURED/);
    h.props.delete('PP_PRIVATE_BINDINGS'); assert.throws(() => h.ctx.doGet(),/NOT_CONFIGURED/);
    const outside=harness(), request=outside.request(); request.fileId='input_2';
    assert.equal(outside.ctx.startJob(request).status,'RUNNING');
    const pilot=harness(); const selected=pilot.request(); selected.fileId='PILOT'; const job=pilot.ctx.startJob(selected);
    assert.equal(JSON.parse(pilot.props.get('PP_JOB_'+job.id)).sourceId,'input_1');
    const configured=JSON.parse(pilot.props.get('PP_PRIVATE_BINDINGS')); configured.folder='different_folder';
    pilot.props.set('PP_PRIVATE_BINDINGS',JSON.stringify(configured)); pilot.readyOutputs();
    assert.notEqual(pilot.ctx.getJobStatus(job.id).status,'OUTPUTS_SAVED'); assert.equal(pilot.state.created.length,0);
  },
  privacy_records() {
    const large=harness(), nutrient='9'.repeat(64);
    const header=large.originalCsv().split('\r\n')[0];
    const rows=Array.from({length:1250},(_,i)=>['p'+i,'x','',...Array(6).fill(nutrient),'','','','',''].join(';'));
    large.state.csv=Array.from(Buffer.from([header,...rows].join('\r\n')));
    const driveLimit=512*1024, projectedLimit=1024*1024;
    assert.ok(large.state.csv.length<driveLimit); large.readyOutputs();
    const draft=large.state.binary.art_3; assert.ok(draft.length>driveLimit && draft.length<projectedLimit);
    assert.throws(() => large.ctx.parseFoodCsv_(Array.from(draft),','),/INVALID_CSV_SIZE/);
    const accepted=large.ctx.startJob(large.request()), savedLarge=large.ctx.getJobStatus(accepted.id);
    assert.equal(savedLarge.status,'OUTPUTS_SAVED'); assert.equal(savedLarge.findings.draftStatus,'VALIDATED_FORMAT');
    const parsedDraft=large.ctx.parseFoodCsv_(Array.from(draft),',',projectedLimit);
    const modified=draft.toString('utf8').replace(nutrient,'8'.repeat(64));
    assert.throws(() => large.ctx.validDraftProposal_(Array.from(Buffer.from(modified)),parsedDraft),/PROVIDER_INVALID/);
    assert.throws(() => large.ctx.parseFoodCsv_(new Array(projectedLimit+1),',',projectedLimit),/INVALID_CSV_SIZE/);
    function run(topic, marker, enabled=true) {
      const h=harness(); h.state.csv=Array.from(Buffer.from(h.originalCsv().replace('Овсянка; цельная',marker)));
      const request=h.request(); request.question='Какое поле нужно проверить? '+marker;
      if (topic) request.publicTopic=topic;
      h.state.usdaUnavailable=!enabled; h.readyOutputs();
      const started=h.ctx.startJob(request), saved=h.ctx.getJobStatus(started.id);
      assert.equal(saved.status,'OUTPUTS_SAVED'); return {h,request,saved};
    }
    const a=run('rice','privateMarkerAlpha'), b=run('rice','privateMarkerBeta');
    assert.equal(JSON.stringify(a.h.state.usdaCalls),JSON.stringify(b.h.state.usdaCalls)); assert.equal(a.h.state.usdaCalls.length,2);
    for (const {url,options} of a.h.state.usdaCalls) {
      assert.ok(url.startsWith('https://api.nal.usda.gov/fdc/v1/')); assert.equal(options.followRedirects,false);
      assert.equal(options.headers,undefined); assert.equal(options.payload,undefined); assert.ok(!url.includes('privateMarker'));
    }
    const create=JSON.parse(a.h.state.calls[0].options.payload);
    assert.deepEqual(create.agent.tools,[]); assert.equal(create.environment.network.access,'disabled');
    assert.equal(create.environment.files,undefined); assert.ok(!JSON.stringify(create).includes('privateMarker'));
    const content=JSON.parse(a.h.state.calls[1].options.payload).events[0].input[0].content;
    assert.equal(content[0].text,a.request.question);
    const projected=JSON.parse(content[1].text);
    for (const value of ['privateMarkerAlpha','fixture_nutrition','synthetic_oracle_doc','input_1','12345','USDA SR Legacy','owner@example.test']) {
      assert.ok(!content[1].text.includes(value),value);
    }
    const csv=a.h.ctx.parseFoodCsv_(Array.from(Buffer.from(projected.csv)),',');
    assert.equal(csv.records[0].decimals['Ж / 100 г'],'0'); assert.equal(csv.records[0].decimals['У / 100 г'],null);
    assert.equal(a.saved.findings.observedSources.length,1);
    const link=a.saved.findings.observedSources[0]; assert.equal(link.url,'https://fdc.nal.usda.gov/food-details/987654/nutrients');
    assert.ok(a.h.state.reports[0].includes(link.url)); assert.ok(link.title.includes('rice'));
    const ui=uiHarness(); ui.state.lookupJob=a.saved; ui.elements.get('recovery').value=a.saved.id;
    ui.elements.get('refresh').listeners.click();
    const anchors=ui.elements.get('result').children.flatMap((node) => node.children);
    assert.ok(anchors.some((node) => node.href===link.url && node.textContent===link.title));
    const none=run(null,'x'); assert.equal(none.h.state.usdaCalls,undefined); assert.equal(none.saved.findings.observedSources.length,0);
    const failed=run('rice','x',false); assert.equal(failed.saved.findings.observedSources.length,0);
    const hostile=harness(), request=hostile.request(); request.publicTopic='https://example.test/?secret';
    assert.equal(hostile.ctx.startJob(request).submission,'NOT_SENT'); assert.equal(hostile.state.usdaCalls,undefined);
    assert.equal(hostile.ctx.observedLinks_({fdcId:'12?x=secret',topic:'rice',checkedAt:new Date().toISOString()}).length,0);
    const replacementBytes=[0x61,0xef,0xbf,0xbd,0x62];
    const decoded=hostile.ctx.utf8Text_(replacementBytes);
    assert.deepEqual(Array.from(decoded,(char) => char.codePointAt(0)),[97,65533,98]);
    assert.deepEqual(Array.from(Buffer.from(decoded,'utf8')),replacementBytes);
    assert.throws(() => hostile.ctx.utf8Text_([0xc3,0x28]),/INVALID_UTF8/);
    assert.throws(() => hostile.ctx.utf8Text_([65,0]),/INVALID_UTF8/);
  },
  session_policy() {
    const legacy=harness(); legacy.readyOutputs(); const priorJob=legacy.ctx.startJob(legacy.request());
    legacy.ctx.updateJob_(priorJob.id,'owner@example.test',(row) => { delete row.messageAcknowledged; });
    legacy.state.csvUnavailable=true;
    assert.equal(legacy.ctx.getJobStatus(priorJob.id).status,'WAITING_SOURCE');
    legacy.state.sessions[priorJob.sessionId].status='budget_reached';
    assert.equal(legacy.ctx.getJobStatus(priorJob.id).mayStopBudgetPause,true);
    const delayed=harness(); delayed.readyOutputs(); const acknowledged=delayed.ctx.startJob(delayed.request());
    delayed.state.csvUnavailable=true; assert.equal(delayed.ctx.getJobStatus(acknowledged.id).status,'WAITING_SOURCE');
    delayed.state.sessions[acknowledged.sessionId].status='budget_reached'; delayed.state.turns[0].status='waiting';
    const pausedAfterWaiting=delayed.ctx.getJobStatus(acknowledged.id);
    assert.equal(pausedAfterWaiting.mayStopBudgetPause,true); assert.equal(pausedAfterWaiting.turnId,'turn_1');
    const postCount=delayed.state.calls.filter((call) => call.options.method==='post').length;
    const ownerStopped=delayed.ctx.stopPausedJob({jobId:acknowledged.id,sessionId:acknowledged.sessionId,confirmed:true});
    assert.equal(ownerStopped.reason,'OWNER_STOPPED_LOCAL_PROCESSING'); assert.equal(ownerStopped.reservationState,'HELD_UNRECONCILED');
    assert.equal(delayed.state.calls.filter((call) => call.options.method==='post').length,postCount);
    for (const beforeMessage of [true,false]) {
      const t=harness(); if (beforeMessage) t.state.createStatus='budget_reached';
      const request=t.request(), started=t.ctx.startJob(request), session=t.state.sessions[started.sessionId];
      session.status='budget_reached'; const paused=t.ctx.getJobStatus(started.id);
      assert.equal(paused.reason,'SESSION_BUDGET_REACHED');
      const input={jobId:started.id,sessionId:started.sessionId,confirmed:true};
      const posts=t.state.calls.filter((call) => call.options.method==='post').length;
      assert.throws(() => t.ctx.stopPausedJob({...input,confirmed:false}),/INVALID_REQUEST/);
      assert.throws(() => t.ctx.stopPausedJob({...input,sessionId:'different'}),/INVALID_REQUEST/);
      t.state.principal='intruder@example.test'; assert.throws(() => t.ctx.stopPausedJob(input),/UNAUTHORIZED/); t.state.principal='owner@example.test';
      session.status='idle'; assert.throws(() => t.ctx.stopPausedJob(input),/WORK_UNRESOLVED/);
      session.status='budget_reached'; const closed=t.ctx.stopPausedJob(input);
      assert.equal(closed.reason,'OWNER_STOPPED_LOCAL_PROCESSING'); assert.equal(closed.reservationState,'HELD_UNRECONCILED');
      assert.throws(() => t.ctx.getReconciliationSetup(closed.id),/RECONCILIATION_UNAVAILABLE/);
      const calls=t.state.calls.length; assert.equal(t.ctx.stopPausedJob(input).status,'STOPPED'); t.ctx.getJobStatus(closed.id);
      assert.equal(t.state.calls.length,calls); assert.equal(t.state.calls.filter((call) => call.options.method==='post').length,posts);
      assert.equal(t.state.createAttempts,0); laterObservation(t,closed); const ticket=t.ctx.getReconciliationSetup(closed.id);
      assert.ok(ticket.ticket); assert.equal(t.ctx.getJobStatus(closed.id).reservationState,'HELD_UNRECONCILED');
      assert.equal(reconcile(t,closed,'verified_final_charge',12).state,'MANUAL_AS_OF');
      assert.equal(t.ctx.getJobStatus(closed.id).reservationState,'OWNER_RECONCILED_AS_OF');
    }
    const ended=harness(); ended.readyOutputs(); const capped=ended.ctx.startJob(ended.request());
    ended.state.sessions[capped.sessionId].status='budget_reached'; ended.state.turns[0].status='cancelled';
    const terminalRoot=ended.ctx.getJobStatus(capped.id); assert.equal(terminalRoot.reason,'TURN_STOPPED');
    assert.equal(terminalRoot.turnId,'turn_1'); assert.equal(terminalRoot.reservationState,'HELD_UNRECONCILED');
    const uncertain=harness(); uncertain.state.mode='event_timeout';
    const sent=uncertain.ctx.startJob(uncertain.request()); uncertain.state.sessions[sent.sessionId].status='budget_reached';
    const outstanding=uncertain.ctx.getJobStatus(sent.id);
    assert.equal(outstanding.reason,'SESSION_BUDGET_REACHED'); assert.equal(outstanding.mayStopBudgetPause,false);
    assert.throws(() => uncertain.ctx.stopPausedJob({jobId:sent.id,sessionId:sent.sessionId,confirmed:true}),/WORK_UNRESOLVED/);
    assert.equal(uncertain.ctx.getJobStatus(sent.id).reservationState,'HELD_UNRECONCILED');
    const gui=uiHarness(); gui.state.lookupJob={mayStopBudgetPause:true,id:jobId(23),sessionId:'sess_1',status:'UNKNOWN',reason:'SESSION_BUDGET_REACHED',outputs:[]};
    gui.elements.get('recovery').value=jobId(23); gui.elements.get('refresh').listeners.click();
    assert.equal(gui.elements.get('paused-options').hidden,false); gui.elements.get('paused-stop').listeners.click();
    assert.equal(gui.state.calls.length,1); gui.elements.get('paused-confirm').checked=true; gui.elements.get('paused-stop').listeners.click();
    assert.equal(gui.state.calls.at(-1).method,'stopPausedJob'); assert.equal(gui.elements.get('paused-options').hidden,true);
    assert.match(gui.elements.get('status').textContent,/Локальная обработка остановлена владельцем/);
    for (const pause of ['budget_reached','requires_action']) {
      const h=harness(); h.state.createStatus=pause; const job=h.ctx.startJob(h.request());
      const session=h.state.sessions[job.sessionId], created=h.state.calls.length;
      for (const status of [pause,'in_progress','idle','unknown']) {
        session.status=status;
        const held=h.ctx.getJobStatus(job.id); assert.equal(held.status,'UNKNOWN');
        assert.equal(held.reservationState,'HELD_UNRECONCILED');
        assert.throws(() => h.ctx.getReconciliationSetup(job.id),/RECONCILIATION_UNAVAILABLE/);
      }
      session.status='failed'; session.metadata.pulseplate_job_id=jobId(91);
      assert.equal(h.ctx.getJobStatus(job.id).status,'UNKNOWN');
      session.metadata.pulseplate_job_id=job.id; session.agent.tools=[{type:'web_search'}];
      assert.equal(h.ctx.getJobStatus(job.id).status,'UNKNOWN');
      session.agent.tools=[]; const original=h.props.get('PP_ACCOUNT1_KEY');
      h.props.set('PP_ACCOUNT1_KEY','rotated-synthetic'); assert.equal(h.ctx.getJobStatus(job.id).status,'UNKNOWN');
      h.props.set('PP_ACCOUNT1_KEY',original); const closed=h.ctx.getJobStatus(job.id);
      assert.equal(closed.status,'STOPPED'); assert.equal(closed.reason,'SESSION_FAILED');
      assert.equal(closed.reservationState,'HELD_UNRECONCILED'); assert.equal(closed.turnId,null);
      assert.throws(() => h.ctx.getReconciliationSetup(job.id),/RECONCILIATION_UNAVAILABLE/);
      laterObservation(h,closed); assert.equal(h.ctx.getReconciliationSetup(job.id).sessionId,job.sessionId);
      assert.ok(h.state.calls.length>created); assert.ok(h.state.calls.slice(created).every((call) =>
        call.options.method==='get' && call.options.headers['OpenAI-Project']==='proj_one'));
      assert.equal(h.state.created.length,0);
    }
    for (const bad of ['metadata','tools','vault']) {
      const h=harness(); h.state.createStatus='requires_action';
      h.state.beforeCreateReply=(session) => {
        if (bad==='metadata') session.metadata.pulseplate_job_id=jobId(93);
        else if (bad==='tools') session.agent.tools=[{type:'web_search'}];
        else session.vault_ids=['unexpected_vault'];
      };
      const held=h.ctx.startJob(h.request()); assert.equal(held.status,'UNKNOWN');
      assert.equal(held.reason,'SESSION_STATE_UNKNOWN'); assert.equal(held.reservationState,'HELD_UNRECONCILED');
      assert.equal(h.state.calls.filter((call) => call.url.endsWith('/events')).length,0);
    }
    const paused=harness(); paused.state.createStatus='requires_action'; const pausedJob=paused.ctx.startJob(paused.request());
    paused.readyOutputs(pausedJob.sessionId); paused.state.sessions[pausedJob.sessionId].status='idle';
    paused.state.turns[0].status='cancelled'; const cancelled=paused.ctx.getJobStatus(pausedJob.id);
    assert.equal(cancelled.status,'STOPPED'); assert.equal(cancelled.reason,'TURN_STOPPED'); assert.equal(cancelled.turnId,'turn_1');
    assert.equal(cancelled.reservationState,'HELD_UNRECONCILED'); assert.equal(paused.state.created.length,0);
    assert.equal(paused.state.calls.filter((call) => call.options.method==='post').length,1);
    for (const outcome of ['failed','cancelled']) {
      for (const changed of [false,true]) {
        const h=harness(); h.readyOutputs(); const job=h.ctx.startJob(h.request());
        h.state.csvUnavailable=true; assert.equal(h.ctx.getJobStatus(job.id).status,'WAITING_SOURCE');
        h.state.turns[0].status=outcome; if (changed) h.state.turns[0].id='different_root';
        const next=h.ctx.getJobStatus(job.id); assert.equal(next.turnId,'turn_1');
        assert.equal(next.reservationState,'HELD_UNRECONCILED');
        if (changed) {
          assert.notEqual(next.status,'STOPPED');
          assert.throws(() => h.ctx.getReconciliationSetup(job.id),/RECONCILIATION_UNAVAILABLE/);
        } else {
          assert.equal(next.reason,'TURN_STOPPED'); assert.equal(next.status,'STOPPED');
          laterObservation(h,next); assert.equal(h.ctx.getReconciliationSetup(job.id).sessionId,job.sessionId);
        }
        assert.equal(h.state.created.length,0);
      }
      const first=harness(); first.readyOutputs(); const job=first.ctx.startJob(first.request());
      first.state.turns[0].status=outcome;
      const result=first.ctx.getJobStatus(job.id); assert.equal(result.reason,'TURN_STOPPED'); assert.equal(result.turnId,'turn_1');
    }
    for (const status of ['budget_reached','requires_action','failed','bad','in_progress']) {
      const h=harness(); h.state.createStatus=status; const job=h.ctx.startJob(h.request());
      assert.ok(job.sessionId); assert.equal(h.state.calls.filter((c) => c.url.endsWith('/events')).length,0);
      assert.equal(job.reservationState,'HELD_UNRECONCILED'); assert.notEqual(job.status,'RUNNING');
      if (status==='budget_reached') assert.equal(job.reason,'SESSION_BUDGET_REACHED');
    }
    const h=harness(); h.state.omitCreateStatus=true; const job=h.ctx.startJob(h.request()); h.readyOutputs();
    assert.equal(job.status,'RUNNING'); assert.ok(h.state.calls[1].url.endsWith('/sess_1'));
    for (const status of ['budget_reached','requires_action',undefined,'malformed']) {
      h.state.sessions.sess_1.status=status;
      const result=h.ctx.getJobStatus(job.id); assert.equal(result.status,'UNKNOWN');
      assert.equal(result.reservationState,'HELD_UNRECONCILED'); assert.equal(h.state.createAttempts,0);
    }
    h.state.sessions.sess_1.status='idle';
    h.state.itemsPages={initial:{data:[{id:'reason',turn_id:'turn_1',type:'reasoning',status:null}],has_more:true,last_id:'page+/=opaque'},
      'page+/=opaque':{data:h.state.items,has_more:false,last_id:'unrelated'}};
    assert.equal(h.ctx.getJobStatus(job.id).status,'OUTPUTS_SAVED');
    assert.equal(h.state.calls.filter((c) => c.url.endsWith('/events')).length,1);
    const changed=harness(); const run=changed.ctx.startJob(changed.request()); changed.readyOutputs();
    changed.state.sessions.sess_1.agent.tools=[{type:'web_search'}];
    assert.equal(changed.ctx.getJobStatus(run.id).status,'REVIEW_REQUIRED'); assert.equal(changed.state.created.length,0);
    for (const bad of ['cycle','duplicate','missing']) {
      const t=harness(); const j=t.ctx.startJob(t.request()); t.readyOutputs();
      t.state.itemsPages={initial:{data:t.state.items,has_more:true,last_id:'cursor'},
        cursor:bad==='missing'?{}:{data:bad==='duplicate'?t.state.items:[{id:'other',turn_id:'turn_1',type:'reasoning',status:null}],has_more:true,last_id:'cursor'}};
      assert.equal(t.ctx.getJobStatus(j.id).status,'REVIEW_REQUIRED',bad); assert.equal(t.state.created.length,0);
    }
  },
  lifecycle_recovery() {
    for (const drift of ['none','expiry','replenished']) {
      const t=harness(); observe(t,'account1',0);
      t.state.onPublicLookup=() => {
        t.state.onPublicLookup=null;
        if (drift==='expiry') t.state.now+=300001;
        if (drift==='replenished') observe(t,'account1',900);
      };
      const req=t.request(); req.publicTopic='rice'; const started=t.ctx.startJob(req);
      assert.equal(t.state.usdaCalls.length,2);
      if (drift==='none') {
        assert.equal(started.status,'RUNNING'); assert.equal(t.state.calls[0].options.headers['OpenAI-Project'],'proj_two');
      } else {
        assert.equal(started.reason,'RESERVATION_RECOVERED_NO_CREATE'); assert.equal(started.reservationState,'HELD_UNRECONCILED');
        assert.equal(t.state.calls.length,0); assert.equal(t.props.has(t.ctx.exposureKey_('org_one')),false);
      }
    }
    for (const change of ['none','account1_id','account2_id','replenished','expired','rotated','limit','binding','disabled']) {
      const t=harness(); observe(t,'account1',0);
      const first=JSON.parse(t.props.get('PP_ACCOUNT_OBSERVATION_account1'));
      const original=t.ctx.admit_;
      t.ctx.admit_=(request,principal) => {
        const admitted=original(request,principal);
        assert.equal(admitted.job.status,'BEFORE_CREATE'); assert.equal(admitted.account.name,'account2');
        if (change==='account1_id'||change==='replenished') {
          observe(t,'account1',change==='replenished'?500:0);
          const current=JSON.parse(t.props.get('PP_ACCOUNT_OBSERVATION_account1'));
          assert.equal(current.checkedAt,first.checkedAt); assert.notEqual(current.observationId,first.observationId);
        }
        if (change==='account2_id') observe(t,'account2',admitted.account.balanceCents);
        if (change==='expired') t.state.now+=300001;
        if (change==='rotated') t.props.set('PP_ACCOUNT2_KEY','replacement-synthetic');
        if (change==='limit') t.props.set('PP_SESSION_LIMIT_CENTS','30');
        if (change==='disabled') t.props.set('PP_ENABLED','false');
        if (change==='binding') {
          const binding=JSON.parse(t.props.get('PP_PRIVATE_BINDINGS')); binding.pilot='input_2';
          t.props.set('PP_PRIVATE_BINDINGS',JSON.stringify(binding));
        }
        return admitted;
      };
      const start=t.ctx.startJob(t.request());
      const originalLedger=JSON.parse(t.props.get(t.ctx.exposureKey_('org_two')));
      assert.equal(originalLedger.committedCents,25); assert.equal(originalLedger.count,1);
      assert.equal(JSON.parse(t.props.get('PP_ADMISSION_STATE')).count,1); assert.equal(t.props.has(t.ctx.exposureKey_('org_one')),false);
      if (change==='none') {
        assert.equal(start.status,'RUNNING'); assert.equal(t.state.calls.filter((c) => c.options.method==='post').length,2);
      } else {
        assert.equal(start.reason,'RESERVATION_RECOVERED_NO_CREATE',change); assert.equal(start.sessionId,null);
        assert.equal(start.reservationState,'HELD_UNRECONCILED'); assert.equal(t.state.calls.length,0,change);
      }
    }
    for (const failure of ['before','after']) {
      const t=harness(); t.readyOutputs(); const start=t.ctx.startJob(t.request()); t.state.turns[0].status='cancelled';
      let injected=false;
      t.state.failSet=(name,text) => {
        if (!injected && name==='PP_JOB_'+start.id && JSON.parse(text).reason==='TURN_STOPPED') {
          injected=true; return failure;
        }
      };
      const initial=t.ctx.getJobStatus(start.id); assert.ok(injected);
      assert.equal(initial.reservationState,'HELD_UNRECONCILED'); assert.equal(initial.turnId,'turn_1');
      assert.equal(initial.status,failure==='before'?'UNKNOWN':'STOPPED');
      if (failure==='before') assert.equal(initial.reason,'CLAIM_STORAGE_UNCERTAIN');
      const terminal=t.ctx.getJobStatus(start.id); assert.equal(terminal.status,'STOPPED');
      assert.equal(terminal.reason,'TURN_STOPPED'); assert.equal(terminal.reservationState,'HELD_UNRECONCILED');
      assert.equal(t.state.calls.filter((call) => call.options.method==='post').length,2); assert.equal(t.state.createAttempts,0);
    }
    const changed=harness(); changed.readyOutputs(); const submitted=changed.ctx.startJob(changed.request());
    let before=null;
    changed.state.onSet=(key) => {
      if (before || key!=='PP_JOB_'+submitted.id) return;
      const job=JSON.parse(changed.props.get(key)); if (job.status!=='PUBLISHING' || job.outputs.length!==3) return;
      const pdf=changed.state.outputs.get(job.outputs[0].id); before=pdf.bytes.slice(); pdf.bytes=[1,2,3];
    };
    const held=changed.ctx.getJobStatus(submitted.id); assert.ok(before);
    assert.equal(held.status,'UNKNOWN'); assert.equal(held.reason,'PUBLICATION_UNCERTAIN'); assert.equal(held.outputs.length,3);
    assert.equal(held.reservationState,'HELD_UNRECONCILED'); assert.equal(changed.state.createAttempts,3);
    assert.throws(() => changed.ctx.getReconciliationSetup(held.id),/RECONCILIATION_UNAVAILABLE/);
    assert.equal(changed.ctx.getJobStatus(held.id).status,'UNKNOWN');
    const receipts=JSON.parse(changed.props.get('PP_JOB_'+held.id)).outputs;
    changed.state.outputs.get(receipts[0].id).bytes=before;
    assert.equal(changed.ctx.getJobStatus(held.id).status,'OUTPUTS_SAVED'); assert.equal(changed.state.createAttempts,3);
    const switching=harness(); observe(switching,'account1',0);
    const key='PP_ACCOUNT_OBSERVATION_account1', first=JSON.parse(switching.props.get(key));
    switching.state.onProbe=(name) => {
      if (name==='model') switching.props.set(key,JSON.stringify({...first,observationId:'replacement_observation'}));
    };
    const refusedSwitch=switching.ctx.startJob(switching.request());
    assert.equal(refusedSwitch.reason,'ACCOUNT_UNAVAILABLE'); assert.equal(refusedSwitch.submission,'NOT_SENT');
    assert.ok(!switching.props.has('PP_ADMISSION_STATE')); assert.ok(!switching.props.has('PP_JOB_'+switching.request().requestId));
    assert.equal(switching.state.calls.length,0);
    for (const variant of ['lost','expired','incomplete','ambiguous']) {
      const h=harness(); h.state.lostCreate=true; const job=h.ctx.startJob(h.request()); assert.equal(job.sessionId,null);
      if (variant==='expired') {
        const stored=JSON.parse(h.props.get('PP_JOB_'+job.id)); stored.status='SUBMITTING';
        h.props.set('PP_JOB_'+job.id,JSON.stringify(stored)); h.state.now+=360001;
      }
      if (variant==='incomplete') h.state.recoveryIncomplete=true;
      if (variant==='ambiguous') h.state.sessions.sess_2={...h.state.sessions.sess_1,id:'sess_2'};
      const result=h.ctx.getJobStatus(job.id);
      assert.equal(result.sessionId,['lost','expired'].includes(variant)?'sess_1':null,variant);
      assert.equal(result.reservationState,'HELD_UNRECONCILED'); assert.equal(h.state.calls.filter((c) => c.options.method==='post').length,1);
    }
    for (const mode of ['before','after']) {
      const h=harness(); let used=false;
      h.state.failSet=(k,v) => {
        if (!used && k.startsWith('PP_JOB_') && JSON.parse(v).status==='SESSION_CREATED') { used=true; return mode; }
      };
      const j=h.ctx.startJob(h.request()); assert.equal(j.sessionId,'sess_1'); assert.equal(j.reservationState,'HELD_UNRECONCILED');
      assert.equal(h.state.calls.filter((c) => c.url.endsWith('/events')).length,0);
    }
    for (const lostAck of [false,true]) {
      const late=harness(); let observed=false, lost=false;
      late.state.beforeCreateReply=() => {
        late.state.now+=360001;
        const prior=late.ctx.getJobStatus(late.request().requestId); assert.equal(prior.status,'UNKNOWN');
        assert.equal(prior.sessionId,null); observed=true;
      };
      late.state.failSet=(name,value) => {
        if (lostAck && !lost && name.startsWith('PP_JOB_') && JSON.parse(value).status==='STOPPED') {
          lost=true; return 'before';
        }
      };
      const recovered=late.ctx.startJob(late.request()); assert.ok(observed); assert.equal(lost,lostAck);
      assert.equal(recovered.status,'STOPPED'); assert.equal(recovered.reason,'MESSAGE_NOT_SENT');
      assert.equal(recovered.sessionId,'sess_1'); assert.equal(recovered.reservationState,'HELD_UNRECONCILED');
      assert.equal(late.state.calls.filter((c) => c.options.method==='post').length,1);
    }
    const invalid=harness(); invalid.readyOutputs(); const started=invalid.ctx.startJob(invalid.request());
    invalid.state.artifacts=invalid.state.artifacts.filter((artifact) => !artifact.path.endsWith('draft.csv'));
    const closed=invalid.ctx.getJobStatus(started.id); assert.equal(closed.status,'STOPPED');
    assert.equal(closed.reason,'OUTPUT_VALIDATION_FAILED'); assert.equal(closed.turnId,'turn_1');
    assert.equal(closed.outputs.length,0); assert.equal(closed.reservationState,'HELD_UNRECONCILED');
    assert.throws(() => invalid.ctx.getReconciliationSetup(closed.id),/RECONCILIATION_UNAVAILABLE/);
    laterObservation(invalid,closed);
    assert.equal(invalid.ctx.getReconciliationSetup(closed.id).sessionId,closed.sessionId);
    assert.equal(invalid.ctx.getJobStatus(closed.id).reservationState,'HELD_UNRECONCILED');
    const stale=harness(); const staleJob=stale.ctx.startJob(stale.request()); stale.readyOutputs();
    stale.ctx.updateJob_(staleJob.id,'owner@example.test',(j) => { j.turnId='turn_1'; });
    stale.state.sessions.sess_1.agent.tools=[{type:'web_search'}];
    const unbound=stale.ctx.getJobStatus(staleJob.id); assert.equal(unbound.status,'REVIEW_REQUIRED');
    assert.throws(() => stale.ctx.getReconciliationSetup(staleJob.id),/RECONCILIATION_UNAVAILABLE/);
    const h=harness(); h.readyOutputs(); h.state.onEvent=() => {
      h.state.now+=360001; h.state.onEvent=null; assert.equal(h.ctx.getJobStatus(h.request().requestId).status,'OUTPUTS_SAVED');
      throw Error('late response');
    };
    const finalized=h.ctx.startJob(h.request()); assert.equal(finalized.status,'OUTPUTS_SAVED'); assert.equal(finalized.outputs.length,3);
    const slow=harness(); slow.readyOutputs(); const j=slow.ctx.startJob(slow.request());
    slow.state.onFile=() => { slow.state.now+=61000; assert.equal(slow.ctx.getJobStatus(j.id).status,'PUBLISHING'); };
    assert.equal(slow.ctx.getJobStatus(j.id).status,'OUTPUTS_SAVED'); assert.equal(slow.state.created.length,3);
    assert.ok([...slow.state.outputs.values()].every((item) => item.name.startsWith(j.id+'-')));
    const flip=harness(); flip.state.onProbe=() => flip.props.set('PP_ENABLED','false');
    assert.equal(flip.ctx.startJob(flip.request()).reason,'DISABLED'); assert.equal(flip.state.calls.length,0);
    assert.equal(flip.ctx.getJobStatus(flip.request().requestId).submission,'NOT_SENT');
    const old=harness(); const evidence=old.ctx.eligibleAccount_(); observe(old,'account1',900);
    old.ctx.recordExhaustion_(evidence); assert.equal(old.ctx.eligibleAccount_().name,'account1');
    const reject=harness(); reject.state.mode='credit'; const refused=reject.ctx.startJob(reject.request()); assert.equal(refused.sessionId,null);
    reject.state.now++; observe(reject,'account1',0); const ticket=reject.ctx.getReconciliationSetup(refused.id);
    const input={jobId:refused.id,ticket:ticket.ticket,reference:'zero_external_record',finalChargeDecimal:'0',hostedStopped:true,
      finalChargeIncluded:true,evidenceConfirmed:true,upperBoundConfirmed:true,completeCostsConfirmed:true,closedAtOrBeforeBalance:true};
    assert.throws(() => reject.ctx.recordReconciliation(input),/RECONCILIATION_UNAVAILABLE/);
    reject.ctx.recordReconciliation({jobId:refused.id,ticket:ticket.ticket,reference:'zero_external_record',
      finalChargeDecimal:'0',noSessionConfirmed:true,evidenceConfirmed:true}); reject.state.mode='ok';
    assert.equal(reject.ctx.startJob(reject.request(jobId(2))).status,'RUNNING');
  },
  auth() {
    const h=harness();
    const handlers=(t) => [() => t.ctx.doGet(), () => t.ctx.startJob(t.request()),
      () => t.ctx.stopPausedJob({}), () => t.ctx.getJobStatus(t.request().requestId), () => t.ctx.getJobResult(t.request().requestId),
      () => t.ctx.getAccountSetup(), () => t.ctx.recordAccountObservation({}),
      () => t.ctx.getContextSetup(), () => t.ctx.recordContextObservation({}),
      () => t.ctx.getOracleDocumentMetadata(), () => t.ctx.getReconciliationSetup(t.request().requestId),
      () => t.ctx.recordReconciliation({}), () => t.ctx.getCreditCycleSetup('account1'),
      () => t.ctx.recordCreditCycle({}), () => t.ctx.getOutputObservationSetup(t.request().requestId),
      () => t.ctx.recordOutputObservation({})];
    function deniesWithoutEffects(t, expected, label, expectScope=false) {
      const scopesBefore=t.state.authorizationRequests.length;
      const before=JSON.stringify([...t.props]), writes=t.state.propertyWrites, reads=t.state.driveReads;
      const calls=t.state.calls.length, probes=t.state.probes.length, creations=t.state.createAttempts;
      const html=t.state.htmlOutputs;
      for (const handler of handlers(t)) assert.throws(handler, expected, label);
      assert.equal(JSON.stringify([...t.props]),before,label);
      assert.equal(t.state.propertyWrites,writes,label); assert.equal(t.state.driveReads,reads,label);
      assert.equal(t.state.calls.length,calls,label); assert.equal(t.state.probes.length,probes,label);
      assert.equal(t.state.createAttempts,creations,label); assert.equal(t.state.htmlOutputs,html,label);
      assert.equal(t.state.authorizationRequests.length,scopesBefore+(expectScope ? handlers(t).length : 0),label);
    }
    assert.equal(h.ctx.doGet(),'HTML:Index');
    h.state.principal='OWNER@EXAMPLE.TEST';
    h.props.set('PP_ALLOWED_USERS',JSON.stringify(['OwNeR@Example.Test']));
    h.props.set('PP_OWNER_EMAIL','OWNER@EXAMPLE.TEST');
    assert.equal(h.ctx.doGet(),'HTML:Index');
    const setup=h.ctx.getContextSetup(); assert.equal(setup.version,'v1');
    h.ctx.readSpaceReference_=h.space;
    h.ctx.recordContextObservation({confirmed:true,snapshotSha256:setup.snapshotSha256});
    assert.equal(h.ctx.freshContext_().freshness,'MANUAL_AS_OF');
    h.state.principal='owner@example.test'; h.props.set('PP_ENABLED','false');
    assert.equal(h.ctx.startJob(h.request()).reason,'DISABLED');
    assert.equal(h.ctx.getJobStatus(h.request().requestId).submission,'NOT_SENT');
    assert.throws(() => h.ctx.getJobResult(h.request().requestId),/JOB_NOT_FOUND/);

    for (const person of [null, '', ' ', 'owner@example.test ', 'owner@', 'other@example.test', 'stranger@example.test']) {
      const t=harness(); t.state.principal=person;
      deniesWithoutEffects(t,/UNAUTHORIZED/,'principal '+String(person));
    }
    const noPrincipal=harness(); noPrincipal.state.sessionUnavailable=true;
    deniesWithoutEffects(noPrincipal,/UNAUTHORIZED/,'unavailable principal');
    const requiredScopes=['https://www.googleapis.com/auth/userinfo.email','https://www.googleapis.com/auth/drive',
      'https://www.googleapis.com/auth/script.external_request'];
    for (const scope of requiredScopes) {
      const t=harness(); t.state.missingScopes=[scope];
      const first=t.state.authorizationRequests.length;
      deniesWithoutEffects(t,/MISSING_SCOPE/,'missing '+scope,true);
      for (const query of t.state.authorizationRequests.slice(first)) {
        assert.equal(query.mode,'FULL'); assert.deepEqual(query.scopes,requiredScopes);
      }
    }
    const cases=[
      ['absent allowed',null,'owner@example.test'], ['bad JSON','[','owner@example.test'],
      ['empty array','[]','owner@example.test'], ['not array','"owner@example.test"','owner@example.test'],
      ['null entry','[null]','owner@example.test'], ['empty entry','[""]','owner@example.test'],
      ['blank entry','["   "]','owner@example.test'], ['entry whitespace','[" owner@example.test"]','owner@example.test'],
      ['entry newline','["owner@example.test\\n"]','owner@example.test'],
      ['invalid local','["owner..x@example.test"]','owner@example.test'],
      ['invalid domain','["owner@example"]','owner@example.test'],
      ['two users','["owner@example.test","other@example.test"]','owner@example.test'],
      ['duplicate users','["owner@example.test","OWNER@example.test"]','owner@example.test'],
      ['absent owner','["owner@example.test"]',null], ['empty owner','["owner@example.test"]',''],
      ['blank owner','["owner@example.test"]',' '], ['owner whitespace','["owner@example.test"]','owner@example.test '],
      ['invalid owner','["owner@example.test"]','owner@'],
      ['mismatch','["other@example.test"]','owner@example.test']
    ];
    for (const [label, allowed, owner] of cases) {
      const t=harness();
      if (allowed===null) t.props.delete('PP_ALLOWED_USERS'); else t.props.set('PP_ALLOWED_USERS',allowed);
      if (owner===null) t.props.delete('PP_OWNER_EMAIL'); else t.props.set('PP_OWNER_EMAIL',owner);
      deniesWithoutEffects(t,/NOT_CONFIGURED/,label);
    }
    for (const length of [64,65]) {
      const t=harness(), address='a'.repeat(length)+'@example.test';
      t.props.set('PP_ALLOWED_USERS',JSON.stringify([address])); t.props.set('PP_OWNER_EMAIL',address);
      t.props.set('PP_PRIVATE_BINDINGS',JSON.stringify({...JSON.parse(t.props.get('PP_PRIVATE_BINDINGS')),owner:address}));
      t.state.principal=address;
      if (length===64) assert.equal(t.ctx.doGet(),'HTML:Index');
      else deniesWithoutEffects(t,/NOT_CONFIGURED/,'local part too long');
    }
    const tagged=harness(), address='owner+pilot@example.test';
    tagged.props.set('PP_ALLOWED_USERS',JSON.stringify([address])); tagged.props.set('PP_OWNER_EMAIL',address);
    tagged.props.set('PP_PRIVATE_BINDINGS',JSON.stringify({...JSON.parse(tagged.props.get('PP_PRIVATE_BINDINGS')),owner:address}));
    tagged.state.principal='OWNER+PILOT@EXAMPLE.TEST'; assert.equal(tagged.ctx.doGet(),'HTML:Index');
    const secret=harness(), secretRequest=secret.request(jobId(3)); secretRequest.question='synthetic-credential-one';
    assert.equal(secret.ctx.startJob(secretRequest).reason,'INVALID_REQUEST');
    assert.equal(secret.state.calls.length,0); assert.equal(secret.props.has('PP_ADMISSION_STATE'),false);
  },
  csv() {
    const h=harness(), result=h.ctx.parseFoodCsv_(h.state.csv,';');
    assert.equal(result.row_count,1); assert.equal(result.records[0].nutrients['Б / 100 г'],1.5);
    assert.equal(result.records[0].nutrients['Ж / 100 г'],0); assert.equal(result.records[0].nutrients['У / 100 г'],null);
    assert.equal(result.records[0].source_verification,'unknown');
    assert.equal(result.blank_source_flags,0);
    const blank=h.originalCsv().replace(';да;USDA SR Legacy 2018',';;USDA SR Legacy 2018');
    assert.equal(h.ctx.parseFoodCsv_(Array.from(Buffer.from(blank)),';').blank_source_flags,1);
    assert.throws(() => h.ctx.parseFoodCsv_(Array.from(Buffer.from(h.originalCsv().replace('1,5','-1'))),';'), /INVALID_NUTRIENT/);
    assert.throws(() => h.ctx.parseFoodCsv_(Array.from(Buffer.from(h.originalCsv().replace('1,5','NaN'))),';'), /INVALID_NUTRIENT/);
    assert.throws(() => h.ctx.parseFoodCsv_(Array.from(Buffer.from(h.originalCsv().replace('1,5','Infinity'))),';'), /INVALID_NUTRIENT/);
    assert.throws(() => h.ctx.parseFoodCsv_(Array.from(Buffer.from(h.originalCsv().replace('Натрий мг / 100 г','Натрий мг / 100 мл'))),';'), /INVALID_CSV_HEADERS/);
    const multiline=h.originalCsv().replace('Овсянка; цельная','Овсянка\nцельная');
    assert.equal(h.ctx.parseFoodCsv_(Array.from(Buffer.from(multiline)),';').row_count,1);
    assert.throws(() => h.ctx.parseFoodCsv_(Array.from(Buffer.from(h.originalCsv().replace('Продукт;Состояние','Продукт;Продукт'))),';'), /INVALID_CSV_HEADERS/);
    assert.throws(() => h.ctx.parseFoodCsv_(Array.from(Buffer.from(h.originalCsv().replace('"Овсянка; цельная"','"Овсянка; цельная'))),';'), /INVALID_CSV_QUOTE/);
    assert.throws(() => h.ctx.parseFoodCsv_([255,254,65],';'), /INVALID_UTF8/);
    const lines=h.originalCsv().replace(/^\uFEFF/,'').trimEnd().split('\r\n');
    assert.throws(() => h.ctx.parseFoodCsv_(Array.from(Buffer.from(lines.concat(lines[1]).join('\r\n'))),';'), /DUPLICATE_PRODUCT_ID/);
    const cells=result.records[0].fields; cells['Продукт']=' \t=HYPERLINK("x")';
    const safe=h.ctx.safeDraftCsv_(result); assert.match(safe, /"' \t=HYPERLINK/); assert.match(safe, /"0"/);
    assert.equal(h.ctx.csvSafeText_('\u0001+cmd'), "'\u0001+cmd");
  },
  context() {
    const h=harness(); const context=h.ctx.freshContext_(); assert.equal(context.freshness,'OBSERVED');
    for (const term of ['planning-first','Canadian Nutrient File','Open Food Facts','Restaurant chains','O03']) assert.ok(context.text.includes(term));
    h.ctx.readSpaceReference_ = () => ({sequence:99,sha256:'a'.repeat(64)});
    assert.throws(() => h.ctx.freshContext_(), /CONTEXT_CHANGED/);
    h.ctx.readSpaceReference_ = h.space;
    assert.throws(() => h.ctx.freshContext_(), /CONTEXT_UNAVAILABLE/);
    const setup=h.ctx.getContextSetup();
    const roleMap=JSON.parse(h.props.get('PP_PRIVATE_BINDINGS')).sources;
    const roles=['nutrition','productGoals','projectAssistant','foodDatabase','literature','menuCalculations'];
    const expected=JSON.stringify(['manual-source-roles-v1',setup.curatedText,roles.map((role) => [role,roleMap[role]])]);
    assert.equal(setup.snapshotSha256,crypto.createHash('sha256').update(expected).digest('hex'));
    h.ctx.recordContextObservation({confirmed:true,snapshotSha256:setup.snapshotSha256});
    const observed=h.ctx.freshContext_(); assert.equal(observed.freshness,'MANUAL_AS_OF');
    assert.ok(!observed.text.includes('owner@example.test'));
    const swapped=harness(); swapped.ctx.readSpaceReference_=swapped.space;
    const initial=swapped.ctx.getContextSetup(); swapped.ctx.recordContextObservation({confirmed:true,snapshotSha256:initial.snapshotSha256});
    const binding=JSON.parse(swapped.props.get('PP_PRIVATE_BINDINGS'));
    [binding.sources.nutrition,binding.sources.literature]=[binding.sources.literature,binding.sources.nutrition];
    swapped.props.set('PP_PRIVATE_BINDINGS',JSON.stringify(binding));
    assert.throws(() => swapped.ctx.freshContext_(),/CONTEXT_STALE/);
    const remapped=swapped.ctx.getContextSetup(); assert.notEqual(remapped.snapshotSha256,initial.snapshotSha256);
    swapped.ctx.recordContextObservation({confirmed:true,snapshotSha256:remapped.snapshotSha256});
    assert.equal(swapped.ctx.freshContext_().freshness,'MANUAL_AS_OF');
    const future=harness({curatedVersion:'pp-food-research-v3'});
    future.props.set('PP_CONTEXT_PACK',h.props.get('PP_CONTEXT_PACK')); future.ctx.readSpaceReference_=future.space;
    assert.throws(() => future.ctx.freshContext_(), /CONTEXT_STALE/);
    const now=h.state.now, pack=JSON.parse(h.props.get('PP_CONTEXT_PACK'));
    pack.observation.expiresAt=new Date(now-1).toISOString(); h.props.set('PP_CONTEXT_PACK',JSON.stringify(pack));
    assert.throws(() => h.ctx.freshContext_(), /CONTEXT_STALE/);
    pack.observation.expiresAt=new Date(now+60000).toISOString(); pack.sources[0].sequence++;
    h.props.set('PP_CONTEXT_PACK',JSON.stringify(pack));
    assert.throws(() => h.ctx.freshContext_(), /CONTEXT_STALE/);
    assert.throws(() => h.ctx.recordContextObservation({confirmed:true,snapshotSha256:setup.snapshotSha256}), /CONTEXT_STALE/);
    for (const change of ['signer','owner','future','expiry','digest','unavailable']) {
      const t=harness(); t.ctx.readSpaceReference_=t.space;
      const reference=t.ctx.getContextSetup();
      t.ctx.recordContextObservation({confirmed:true,snapshotSha256:reference.snapshotSha256});
      const observedPack=JSON.parse(t.props.get('PP_CONTEXT_PACK'));
      if (change==='signer') observedPack.observation.by='other@example.test';
      if (change==='owner') {
        t.props.set('PP_OWNER_EMAIL','other@example.test'); t.props.set('PP_ALLOWED_USERS',JSON.stringify(['other@example.test']));
        const binding=JSON.parse(t.props.get('PP_PRIVATE_BINDINGS')); binding.owner='other@example.test';
        t.props.set('PP_PRIVATE_BINDINGS',JSON.stringify(binding));
        assert.equal(t.ctx.privateBindings_().owner,'other@example.test');
      }
      if (change==='future') {
        observedPack.observation.checkedAt=new Date(t.state.now+1).toISOString();
        observedPack.observation.expiresAt=new Date(t.state.now+60000).toISOString();
      }
      if (change==='expiry') observedPack.observation.expiresAt=observedPack.observation.checkedAt;
      if (change==='digest') observedPack.observation.snapshotSha256='0'.repeat(64);
      if (change==='unavailable') t.state.oracleUnavailable=true;
      t.props.set('PP_CONTEXT_PACK',JSON.stringify(observedPack));
      const diagnostic=['signer','owner','unavailable'].includes(change) ? /^CONTEXT_UNAVAILABLE$/ : /^CONTEXT_STALE$/;
      assert.throws(() => t.ctx.freshContext_(),(error) => diagnostic.test(error.message),change);
    }
    const doc=harness(); doc.state.oracleVersion='8'; assert.throws(() => doc.ctx.freshContext_(), /CONTEXT_CHANGED/);
    doc.state.oracleUnavailable=true; assert.throws(() => doc.ctx.freshContext_(), /CONTEXT_UNAVAILABLE/);
  },
  budget() {
    const h=harness(); assert.equal(h.ctx.eligibleAccount_().name,'account1');
    const exposed=JSON.stringify(h.ctx.getAccountSetup());
    assert.ok(!exposed.includes('synthetic-credential') && !exposed.includes('keyDigest'));
    const receipt=JSON.parse(h.props.get('PP_ACCOUNT_OBSERVATION_account1'));
    assert.throws(() => h.ctx.recordAccountObservation({account:'account1',balanceCents:10,
      dashboardConfirmed:true,fullBalanceConfirmed:true,autoRechargeOff:false,prepaidOnlyConfirmed:true}), /INVALID_REQUEST/);
    assert.throws(() => h.ctx.recordAccountObservation({account:'account1',balanceCents:0,
      dashboardConfirmed:true,autoRechargeOff:true,prepaidOnlyConfirmed:true}), /INVALID_REQUEST/);
    assert.throws(() => h.ctx.recordAccountObservation({account:'account1',balanceCents:10,
      dashboardConfirmed:true,fullBalanceConfirmed:true,autoRechargeOff:true,prepaidOnlyConfirmed:false}), /INVALID_REQUEST/);
    const ticket=h.ctx.getAccountSetup().find((entry) => entry.account==='account1').ticket;
    assert.equal(h.ctx.recordAccountObservation({account:'account1',ticket,balanceCents:0,
      dashboardConfirmed:true,fullBalanceConfirmed:true,autoRechargeOff:true,prepaidOnlyConfirmed:true}).freshness,'MANUAL_AS_OF');
    assert.equal(h.ctx.eligibleAccount_().name,'account2');
    h.props.set('PP_ACCOUNT_OBSERVATION_account1',JSON.stringify(receipt));
    for (const change of ['expired','future','signer','fingerprint','org','project']) {
      const t=harness(); const item=JSON.parse(t.props.get('PP_ACCOUNT_OBSERVATION_account1'));
      if (change==='expired') { item.checkedAt=Date.now()-400000; item.expiresAt=item.checkedAt+300000; }
      if (change==='future') { item.checkedAt=Date.now()+10000; item.expiresAt=item.checkedAt+300000; }
      if (change==='signer') item.signer='other@example.test';
      if (change==='fingerprint') t.props.set('PP_ACCOUNT1_KEY','synthetic-rotated');
      if (change==='org') t.props.set('PP_ACCOUNT1_ORG','org_changed');
      if (change==='project') t.props.set('PP_ACCOUNT1_PROJECT','proj_changed');
      t.props.set('PP_ACCOUNT_OBSERVATION_account1',JSON.stringify(item));
      assert.throws(() => t.ctx.eligibleAccount_(), /BILLING_VERIFICATION_UNAVAILABLE/,change);
    }
    for (const mode of ['timeout','credit','rate','auth','event_timeout','event_credit']) {
      const t=harness(); t.state.mode=mode;
      const job=t.ctx.startJob(t.request()); assert.equal(job.status,mode==='credit'?'STOPPED':'UNKNOWN');
      const previous=t.state.calls.length; t.ctx.startJob(t.request());
      assert.equal(t.state.calls.length,previous);
      assert.ok(t.state.calls.every((call) => call.options.headers['OpenAI-Project'] === 'proj_one'));
      assert.equal(t.props.has('PP_ACCOUNT1_EXHAUSTION'),mode==='credit');
      if (mode==='credit') { t.state.mode='ok';
        const same=t.ctx.startJob(t.request('22222222-2222-4222-8222-222222222222'));
        assert.equal(same.reason,'WORK_UNRESOLVED'); assert.equal(t.state.calls.length,previous);
        const distinct=t.request('33333333-3333-4333-8333-333333333333'); distinct.question='Другой вопрос';
        const next=t.ctx.startJob(distinct);
        assert.equal(next.status,'RUNNING'); assert.equal(t.state.calls.at(-1).options.headers['OpenAI-Project'],'proj_two');
      }
    }
    for (const mode of ['missing_budget','mismatch_budget']) {
      const t=harness(); t.state.mode=mode; const job=t.ctx.startJob(t.request());
      assert.equal(job.status,'STOPPED'); assert.equal(t.state.calls.length,1);
      assert.equal(job.sessionId,'sess_1');
      assert.equal(JSON.parse(t.props.get('PP_JOB_' + job.id)).sessionId,'sess_1');
    }
    const unsupported=harness(); unsupported.state.mode='unsupported_budget';
    assert.equal(unsupported.ctx.startJob(unsupported.request()).status,'UNKNOWN');
    assert.equal(unsupported.state.calls.length,1);
    const recovery=harness(); recovery.readyOutputs(); recovery.state.mode='event_timeout';
    const uncertain=recovery.ctx.startJob(recovery.request());
    assert.equal(uncertain.status,'UNKNOWN'); assert.equal(uncertain.sessionId,'sess_1');
    recovery.state.mode='ok';
    assert.equal(recovery.ctx.getJobStatus(uncertain.id).status,'OUTPUTS_SAVED');
    assert.equal(recovery.state.calls.filter((call) => call.url.endsWith('/events')).length,1);
  },
  concurrency() {
    for (const disabled of [true,false]) {
      const h=harness(); if (disabled) h.props.set('PP_ENABLED','false');
      for (let i=1; i<=120; i++) {
        const req=h.request(jobId(i)); if (!disabled) req.question='';
        try { const response=h.ctx.startJob(req); assert.equal(response.submission,'NOT_SENT'); }
        catch (error) { assert.match(error.message,/RESERVATION_UNKNOWN/); }
      }
      assert.equal([...h.props.keys()].filter((key) => key.startsWith('PP_JOB_')).length,0);
      assert.equal(h.props.has('PP_ADMISSION_STATE'),false); assert.equal(h.state.calls.length,0);
      assert.equal(JSON.parse(h.props.get('PP_REJECTION_FENCES')).length,32);
    }
    const validFirst=harness(), request=validFirst.request(), invalid={...request,question:''};
    let attempted=false;
    validFirst.state.onSet=(key) => { if (key.startsWith('PP_JOB_') && !attempted) {
      attempted=true; assert.equal(validFirst.ctx.startJob(invalid).status,'ADMISSION_BUSY');
    }};
    assert.equal(validFirst.ctx.startJob(request).status,'RUNNING'); validFirst.state.onSet=null;
    const calls=validFirst.state.calls.length;
    const existing=validFirst.ctx.startJob(invalid);
    assert.equal(existing.status,'RUNNING'); assert.notEqual(existing.submission,'NOT_SENT');
    assert.equal(validFirst.state.calls.length,calls);
    const invalidFirst=harness(), bad={...invalidFirst.request(),question:''}; attempted=false;
    invalidFirst.state.onSet=(key) => { if (key==='PP_REJECTION_FENCES' && !attempted) {
      attempted=true; assert.equal(invalidFirst.ctx.startJob(invalidFirst.request()).status,'ADMISSION_BUSY');
    }};
    assert.equal(invalidFirst.ctx.startJob(bad).submission,'NOT_SENT'); invalidFirst.state.onSet=null;
    assert.equal(invalidFirst.ctx.startJob(invalidFirst.request()).submission,'NOT_SENT');
    assert.equal(invalidFirst.state.calls.length,0);
    const quota=harness(); quota.props.set('PP_MONTHLY_REQUEST_LIMIT','1');
    assert.equal(quota.ctx.startJob(quota.request()).status,'RUNNING');
    const q=quota.request(jobId(2)); q.question='new work';
    assert.equal(quota.ctx.startJob(q).reason,'QUOTA_EXHAUSTED');
    const burst=harness(); assert.equal(burst.ctx.startJob(burst.request()).status,'RUNNING');
    const second=burst.request(jobId(2)); second.question='second';
    assert.equal(burst.ctx.startJob(second).status,'RUNNING');
    const third=burst.request(jobId(3)); third.question='third';
    assert.equal(burst.ctx.startJob(third).reason,'RATE_LIMITED');
  },
  reservation() {
    function reserveSize(entries) {
      return [...entries].reduce((size,[key,value]) => size+Buffer.byteLength(key)+Buffer.byteLength(value),0);
    }
    const template=harness(), fixedTime=template.state.now, seed=template.ctx.admit_(template.request(),'owner@example.test').job;
    const key='PP_JOB_'+seed.id, ledger=template.ctx.exposureKey_('org_one'), plan=seed.reserveIntent;
    const successors=new Map(template.props);
    successors.set(ledger,plan.exposureAfter); successors.set('PP_ADMISSION_STATE',plan.admissionAfter);
    const inertTotal=reserveSize(successors);
    const closed=JSON.parse(JSON.stringify(seed)); delete closed.reserveIntent;
    closed.closedReserve=plan; closed.status='STOPPED'; closed.reason='RESERVATION_RECOVERED_NO_CREATE';
    closed.terminal=[Number.MAX_SAFE_INTEGER,null,'STOPPED']; successors.set(key,JSON.stringify(closed));
    delete closed.recoveryRoom; successors.set(key,JSON.stringify(closed));
    assert.ok(reserveSize(successors)<=inertTotal,'terminal recovery fits the durable journal');
    for (const [projectedInert,admitted] of [[511988,true],[512000,true],[512001,false]]) {
      const t=harness({now:fixedTime});
      let remaining=projectedInert-inertTotal;
      for (let i=0;remaining>0;i++) {
        const filler='fixture_filler_'+i, count=Math.min(7000,remaining-filler.length);
        assert.ok(count>=0); t.props.set(filler,'x'.repeat(count)); remaining-=filler.length+count;
      }
      const beforeWrites=t.state.propertyWrites;
      t.state.failSet=(name) => name===ledger ? 'before' : null;
      const launch=t.ctx.startJob(t.request()); t.state.failSet=null;
      assert.equal(t.state.calls.length,0);
      if (admitted) {
        assert.equal(launch.status,'UNKNOWN');
        const result=t.ctx.getJobStatus(seed.id); assert.equal(result.reason,'RESERVATION_RECOVERED_NO_CREATE');
        assert.equal(result.reservationState,'HELD_UNRECONCILED');
        assert.equal(JSON.parse(t.props.get(ledger)).committedCents,25); assert.equal(JSON.parse(t.props.get('PP_ADMISSION_STATE')).count,1);
        assert.equal(t.ctx.getJobStatus(seed.id).reason,result.reason); assert.equal(t.ctx.pendingReservation_(t.ctx.properties_()),false);
      } else {
        if (launch.submission!=='NOT_SENT') {
          const states=[];
          for (let i=0;i<2;i++) {
            try { states.push(t.ctx.getJobStatus(seed.id).status); } catch (error) { states.push(error.message); }
          }
          assert.fail('projected inert '+projectedInert+' should refuse before storage; recovery '+states.join(','));
        }
        assert.equal(launch.reason,'RESERVATION_CAPACITY');
        for (const name of [key,ledger,'PP_ADMISSION_STATE']) assert.equal(t.props.has(name),false);
        assert.equal(t.state.propertyWrites,beforeWrites+1); assert.equal(t.ctx.getJobStatus(seed.id).submission,'NOT_SENT');
        for (const name of t.props.keys()) if (name.startsWith('fixture_filler_')) t.props.delete(name);
        assert.equal(t.ctx.startJob(t.request()).submission,'NOT_SENT');
        assert.equal(t.ctx.startJob(t.request(jobId(990))).status,'RUNNING');
      }
    }
    const h=harness(); observe(h,'account1',30);
    const first=h.ctx.startJob(h.request()); assert.equal(first.status,'RUNNING');
    assert.equal(first.reservedCents,25); const calls=h.state.calls.length;
    const second=h.request('22222222-2222-4222-8222-222222222222'); second.question='Другой вопрос';
    const denied=h.ctx.startJob(second); assert.equal(denied.reason,'RESERVATION_INSUFFICIENT');
    assert.equal(denied.submission,'NOT_SENT'); assert.equal(h.state.calls.length,calls);
    h.state.principal='owner@example.test'; observe(h,'account1',30);
    const third=h.request('33333333-3333-4333-8333-333333333333'); third.question='Третий вопрос';
    assert.equal(h.ctx.startJob(third).reason,'RESERVATION_INSUFFICIENT');
    assert.equal(h.state.calls.length,calls);
    const replay=h.request(); h.state.version='9';
    const expired=JSON.parse(h.props.get('PP_ACCOUNT_OBSERVATION_account1')); expired.expiresAt=expired.checkedAt-1;
    h.props.set('PP_ACCOUNT_OBSERVATION_account1',JSON.stringify(expired));
    assert.equal(h.ctx.startJob(replay).status,'RUNNING'); assert.equal(h.state.calls.length,calls);
    const race=harness(); observe(race,'account1',30);
    const one=race.request(), two=race.request('22222222-2222-4222-8222-222222222222'); two.question='second';
    let contended=false; race.state.onSet=(key) => {
      if (key.startsWith('PP_EXPOSURE_') && !contended) {
        contended=true; assert.equal(race.ctx.startJob(two).status,'ADMISSION_BUSY');
      }
    };
    assert.equal(race.ctx.startJob(one).status,'RUNNING'); race.state.onSet=null;
    assert.equal(race.ctx.startJob(two).reason,'RESERVATION_INSUFFICIENT');

    for (const balance of [0,-1]) {
      const unresolved=harness(); unresolved.state.mode='timeout';
      const previous=unresolved.ctx.startJob(unresolved.request()); assert.equal(previous.status,'UNKNOWN');
      observe(unresolved,'account1',balance); unresolved.state.mode='ok';
      const same=unresolved.ctx.startJob(unresolved.request('22222222-2222-4222-8222-222222222222'));
      assert.equal(same.reason,'WORK_UNRESOLVED'); assert.equal(unresolved.state.calls.length,1);
    }

    for (const prior of ['UNKNOWN','OUTPUTS_SAVED','STOPPED']) {
      const t=harness(); observe(t,'account1',30); t.readyOutputs();
      t.state.mode=prior==='UNKNOWN'?'timeout':prior==='STOPPED'?'missing_budget':'ok';
      const original=t.ctx.startJob(t.request());
      if (prior==='OUTPUTS_SAVED') assert.equal(t.ctx.getJobStatus(original.id).status,'OUTPUTS_SAVED');
      else assert.equal(original.status,prior);
      observe(t,'account1',30); const next=t.request('22222222-2222-4222-8222-222222222222'); next.question='новое задание';
      const calls=t.state.calls.length; assert.equal(t.ctx.startJob(next).reason,'RESERVATION_INSUFFICIENT',prior);
      assert.equal(t.state.calls.length,calls,prior);
    }

    const zero=harness(); observe(zero,'account1',0);
    const selected=zero.ctx.startJob(zero.request()); assert.equal(selected.status,'RUNNING');
    assert.equal(selected.accountSelection,'ACCOUNT1_FULL_BALANCE_ZERO_MANUAL_AS_OF');
    assert.ok(zero.state.calls.every((call) => call.options.headers['OpenAI-Project']==='proj_two'));
    const insufficient=harness(); observe(insufficient,'account1',24);
    assert.equal(insufficient.ctx.startJob(insufficient.request()).reason,'ACCOUNT_UNAVAILABLE');
    assert.equal(insufficient.state.calls.length,0);
    const negative=harness(); assert.equal(observe(negative,'account1',-1).balanceCents,-1);
    const negativeJob=negative.ctx.startJob(negative.request());
    assert.equal(negativeJob.status,'RUNNING'); assert.equal(negativeJob.account1ObservedCents,-1);
    assert.equal(negativeJob.accountSelection,'ACCOUNT1_FULL_BALANCE_NEGATIVE_MANUAL_AS_OF');
    assert.ok(negative.state.calls.every((call) => call.options.headers['OpenAI-Project']==='proj_two'));
    const badSecond=harness(); observe(badSecond,'account1',-1); observe(badSecond,'account2',-5);
    assert.throws(() => badSecond.ctx.eligibleAccount_(), /NEGATIVE_BALANCE/);
    assert.equal(badSecond.ctx.startJob(badSecond.request()).reason,'NEGATIVE_BALANCE');
    assert.equal(badSecond.state.calls.length,0);
    for (const change of ['expired','signer','account','org','project','key']) {
      const t=harness(); observe(t,'account1',-1);
      const item=JSON.parse(t.props.get('PP_ACCOUNT_OBSERVATION_account1'));
      if (change==='expired') { item.checkedAt=Date.now()-400000; item.expiresAt=item.checkedAt+300000; }
      if (change==='signer') item.signer='other@example.test';
      if (change==='account') item.account='account2';
      if (change==='org') t.props.set('PP_ACCOUNT1_ORG','org_changed');
      if (change==='project') t.props.set('PP_ACCOUNT1_PROJECT','proj_changed');
      if (change==='key') t.props.set('PP_ACCOUNT1_KEY','synthetic-rotated');
      t.props.set('PP_ACCOUNT_OBSERVATION_account1',JSON.stringify(item));
      assert.equal(t.ctx.startJob(t.request()).reason,'BILLING_VERIFICATION_UNAVAILABLE',change);
      assert.equal(t.state.calls.length,0,change);
    }

    for (const corruption of ['missing','malformed','overflow']) {
      const t=harness(); t.ctx.startJob(t.request());
      const exposureKey=[...t.props.keys()].find((key) => key.startsWith('PP_EXPOSURE_'));
      if (corruption==='missing') t.props.delete(exposureKey);
      if (corruption==='malformed') t.props.set(exposureKey,'{');
      if (corruption==='overflow') { const state=JSON.parse(t.props.get(exposureKey)); state.committedCents=Number.MAX_SAFE_INTEGER+1; t.props.set(exposureKey,JSON.stringify(state)); }
      const count=t.state.calls.length; const next=t.request('22222222-2222-4222-8222-222222222222'); next.question='другая работа';
      try { const outcome=t.ctx.startJob(next); assert.ok(['RESERVATION_UNKNOWN','OPERATION_FAILED'].includes(outcome.reason),corruption); }
      catch (error) { assert.match(error.message,/RESERVATION_UNKNOWN|OPERATION_FAILED/,corruption); }
      assert.equal(t.state.calls.length,count,corruption);
    }
    function padTo(t,total) {
      let left=total-reserveSize(t.props);
      for (let i=0;left>0;i++) {
        const name='test_space_'+i, count=Math.min(7000,left-name.length);
        assert.ok(count>=0); t.props.set(name,'x'.repeat(count)); left-=name.length+count;
      }
    }
    for (const fault of ['before','after']) {
      const t=harness({now:fixedTime}), request=t.request();
      padTo(t,reserveSize(t.props)+512001-inertTotal);
      t.state.failSet=(name) => name==='PP_REJECTION_FENCES'?fault:null;
      const uncertain=t.ctx.startJob(request); assert.equal(uncertain.status,'UNKNOWN');
      assert.equal(uncertain.id,request.requestId); assert.equal(uncertain.submission,undefined);
      assert.equal(t.props.has(key),false); assert.equal(t.state.calls.length,0);
      t.state.failSet=null;
      if (fault==='after') assert.equal(t.ctx.getJobStatus(request.requestId).submission,'NOT_SENT');
      else assert.throws(() => t.ctx.getJobStatus(request.requestId),/JOB_NOT_FOUND/);
    }
    const probe=harness({now:fixedTime}); const previous=reserveSize(probe.props);
    probe.ctx.getAccountSetup(); const ticketsGrowth=reserveSize(probe.props)-previous; assert.ok(ticketsGrowth>0);
    const pressured=harness({now:fixedTime}); const id=pressured.request().requestId;
    padTo(pressured,reserveSize(pressured.props)+512000-inertTotal-ticketsGrowth);
    pressured.state.failSet=(name,json) => name==='PP_JOB_'+id && JSON.parse(json).status==='SUBMITTING'?'before':null;
    const interrupted=pressured.ctx.startJob(pressured.request()); assert.equal(interrupted.status,'UNKNOWN');
    pressured.state.failSet=null; assert.equal(pressured.ctx.getAccountSetup().length,2);
    assert.equal(reserveSize(pressured.props),512000);
    const closedAfterTicket=pressured.ctx.getJobStatus(id); assert.equal(closedAfterTicket.reason,'RESERVATION_RECOVERED_NO_CREATE');
    assert.equal(closedAfterTicket.reservationState,'HELD_UNRECONCILED'); assert.equal(pressured.state.calls.length,0);
    assert.equal(JSON.parse(pressured.props.get(ledger)).committedCents,25);
    assert.equal(JSON.parse(pressured.props.get('PP_ADMISSION_STATE')).count,1);
    // If either aggregate is still pending, other setters can only consume genuinely free bytes.
    const early=harness({now:fixedTime}); padTo(early,reserveSize(early.props)+512000-inertTotal);
    early.state.failSet=(name) => name===ledger?'before':null;
    assert.equal(early.ctx.startJob(early.request()).status,'UNKNOWN'); early.state.failSet=null;
    assert.throws(() => early.ctx.getAccountSetup(),/RESERVATION_CAPACITY/);
    assert.equal(early.ctx.getJobStatus(id).reason,'RESERVATION_RECOVERED_NO_CREATE'); assert.equal(early.state.calls.length,0);
    const midnight=Date.UTC(2026,11,1), rollover=harness({now:midnight-1});
    rollover.props.set('PP_ADMISSION_STATE',JSON.stringify({month:'2026-11',count:4,timestamps:[midnight-70000]}));
    const prop=rollover.ctx.properties_(), read=prop.getProperty; let reads=0;
    prop.getProperty=(key) => {
      if (key==='PP_ADMISSION_STATE' && ++reads===2) rollover.state.now=midnight;
      return read(key);
    };
    const atMidnight=rollover.ctx.startJob(rollover.request());
    assert.equal(atMidnight.status,'RUNNING'); assert.equal(JSON.parse(rollover.props.get('PP_JOB_'+atMidnight.id)).submittedAt,midnight);
    assert.deepEqual(JSON.parse(rollover.props.get('PP_ADMISSION_STATE')),{month:'2026-12',count:1,timestamps:[midnight]});
    const full=harness();
    for (let i=0;i<64;i++) full.props.set('FILLER_'+i,'x'.repeat(8000));
    const atCapacity=full.ctx.startJob(full.request()); assert.equal(atCapacity.status,'UNKNOWN');
    assert.equal(atCapacity.id,full.request().requestId); assert.equal(atCapacity.reservationState,'UNKNOWN_HELD');
    const page=uiHarness(); page.state.backendStart=() => atCapacity;
    page.elements.get('form').listeners.submit({preventDefault() {}});
    assert.equal(page.state.storage.get('pulseplate_job_id'),atCapacity.id);
    assert.equal(full.state.calls.length,0);
    for (const phase of ['inert','ledger','quota','create_intent']) {
      for (const failure of ['before','after']) {
        const t=harness(), request=t.request(), key='PP_JOB_'+request.requestId;
        const orgKey=t.ctx.exposureKey_('org_one'), quotaKey='PP_ADMISSION_STATE';
        let fired=false;
        t.state.failSet=(name,value) => {
          if (fired) return null;
          const state=JSON.parse(value);
          if ((phase==='inert' && name===key && state.status==='BEFORE_CREATE') ||
              (phase==='ledger' && name===orgKey) || (phase==='quota' && name===quotaKey) ||
              (phase==='create_intent' && name===key && state.status==='SUBMITTING')) {
            fired=true; return failure;
          }
        };
        const failed=t.ctx.startJob(request); t.state.failSet=null;
        assert.ok(fired,phase); assert.equal(failed.status,'UNKNOWN'); assert.equal(t.state.calls.length,0);
        if (phase==='inert' && failure==='before') {
          assert.ok(!t.props.has(key) && !t.props.has(orgKey) && !t.props.has(quotaKey));
          assert.throws(() => t.ctx.getJobStatus(request.requestId),/JOB_NOT_FOUND/); continue;
        }
        const original=JSON.parse(t.props.get(key)), observedMonth=new Date(original.submittedAt).toISOString().slice(0,7);
        t.state.now+=35*86400000; t.props.set('PP_ENABLED','false');
        if (phase==='create_intent' && failure==='after') {
          assert.equal(original.status,'SUBMITTING'); assert.equal(original.reserveIntent,undefined);
          assert.equal(t.ctx.getJobStatus(request.requestId).status,'UNKNOWN');
          assert.equal(t.ctx.getJobStatus(request.requestId).reservationState,'HELD_UNRECONCILED'); continue;
        }
        assert.equal(original.status,'BEFORE_CREATE'); assert.ok(original.reserveIntent);
        const recoveryCalls=t.state.calls.length, recoveryProbes=t.state.probes.length;
        const recovered=t.ctx.getJobStatus(request.requestId);
        assert.equal(recovered.status,'STOPPED'); assert.equal(recovered.reason,'RESERVATION_RECOVERED_NO_CREATE');
        assert.equal(recovered.sessionId,null); assert.equal(recovered.reservationState,'HELD_UNRECONCILED');
        assert.equal(JSON.parse(t.props.get(orgKey)).committedCents,25); assert.equal(JSON.parse(t.props.get(orgKey)).count,1);
        assert.deepEqual(JSON.parse(t.props.get(quotaKey)),{month:observedMonth,count:1,timestamps:[original.submittedAt]});
        const snapshot=JSON.stringify([...t.props]); assert.equal(t.ctx.getJobStatus(recovered.id).status,'STOPPED');
        assert.equal(t.ctx.startJob(request).status,'STOPPED'); assert.equal(JSON.stringify([...t.props]),snapshot);
        assert.equal(t.state.calls.length,recoveryCalls); assert.equal(t.state.probes.length,recoveryProbes);
        assert.equal(t.ctx.pendingReservation_(t.ctx.properties_()),false);
        laterObservation(t,recovered); const setup=t.ctx.getReconciliationSetup(recovered.id);
        const settle={jobId:recovered.id,ticket:setup.ticket,finalChargeDecimal:'0',reference:'independent_zero_evidence',
          hostedStopped:true,finalChargeIncluded:true,evidenceConfirmed:true,upperBoundConfirmed:true,
          completeCostsConfirmed:true,closedAtOrBeforeBalance:true};
        assert.throws(() => t.ctx.recordReconciliation(settle),/RECONCILIATION_UNAVAILABLE/);
        assert.throws(() => t.ctx.recordReconciliation({...settle,noSessionConfirmed:true,finalChargeDecimal:'1'}),/RECONCILIATION_UNAVAILABLE/);
        t.ctx.recordReconciliation({jobId:recovered.id,ticket:setup.ticket,reference:'independent_zero_evidence',
          finalChargeDecimal:'0',noSessionConfirmed:true,evidenceConfirmed:true});
        assert.equal(t.ctx.getJobStatus(recovered.id).reservationState,'OWNER_RECONCILED_AS_OF');
      }
    }
    for (const failure of ['before','after']) {
      const t=harness(), request=t.request();
      t.state.failSet=(name) => name==='PP_ADMISSION_STATE' ? 'before' : null;
      assert.equal(t.ctx.startJob(request).status,'UNKNOWN');
      let interrupted=false;
      t.state.failSet=(key,text) => {
        if (!interrupted && key==='PP_JOB_'+request.requestId && JSON.parse(text).reason==='RESERVATION_RECOVERED_NO_CREATE') {
          interrupted=true; return failure;
        }
      };
      assert.throws(() => t.ctx.getJobStatus(request.requestId),/OPERATION_FAILED|RESERVATION_UNKNOWN/);
      assert.ok(interrupted); t.state.failSet=null;
      const stopped=t.ctx.getJobStatus(request.requestId); assert.equal(stopped.reservationState,'HELD_UNRECONCILED');
      assert.equal(t.state.calls.length,0); assert.equal(JSON.parse(t.props.get('PP_ADMISSION_STATE')).count,1);
    }
    const nonempty=harness(), org=nonempty.ctx.exposureKey_('org_one');
    assert.equal(nonempty.ctx.startJob(nonempty.request()).status,'RUNNING');
    const originalLedger=nonempty.props.get(org), originalQuota=nonempty.props.get('PP_ADMISSION_STATE');
    const interruptedRequest=nonempty.request(jobId(225)); interruptedRequest.question='another distinct question';
    nonempty.state.failSet=(name) => name==='PP_ADMISSION_STATE' ? 'before' : null;
    assert.equal(nonempty.ctx.startJob(interruptedRequest).status,'UNKNOWN'); nonempty.state.failSet=null;
    const journal=JSON.parse(nonempty.props.get('PP_JOB_'+interruptedRequest.requestId)).reserveIntent;
    assert.equal(journal.exposureBefore,originalLedger); assert.equal(journal.admissionBefore,originalQuota);
    const network=nonempty.state.calls.length; nonempty.state.now+=61001;
    assert.equal(nonempty.ctx.getJobStatus(interruptedRequest.requestId).reason,'RESERVATION_RECOVERED_NO_CREATE');
    assert.equal(nonempty.props.get(org),journal.exposureAfter); assert.equal(nonempty.props.get('PP_ADMISSION_STATE'),journal.admissionAfter);
    assert.equal(nonempty.state.calls.length,network);
    const followingRequest=nonempty.request(jobId(226)); followingRequest.question='third independent request';
    assert.equal(nonempty.ctx.startJob(followingRequest).status,'RUNNING');
    assert.equal(JSON.parse(nonempty.props.get(org)).committedCents,75); assert.equal(JSON.parse(nonempty.props.get(org)).count,3);
    const raceStop=harness(), orig=raceStop.ctx.admit_;
    raceStop.ctx.admit_=(request,principal) => {
      const admitted=orig(request,principal);
      assert.equal(raceStop.ctx.getJobStatus(request.requestId).reason,'RESERVATION_RECOVERED_NO_CREATE'); return admitted;
    };
    assert.equal(raceStop.ctx.startJob(raceStop.request()).status,'STOPPED'); assert.equal(raceStop.state.calls.length,0);
    const conflict=harness(), req=conflict.request(), orgKey=conflict.ctx.exposureKey_('org_one');
    conflict.state.failSet=(key) => key===orgKey ? 'before' : null;
    assert.equal(conflict.ctx.startJob(req).status,'UNKNOWN');
    assert.throws(() => conflict.ctx.getJobStatus(req.requestId),/OPERATION_FAILED|RESERVATION_UNKNOWN/);
    conflict.state.failSet=null;
    const initial=JSON.stringify([...conflict.props]);
    conflict.props.set('PP_ADMISSION_STATE',JSON.stringify({month:'2099-01',count:99,timestamps:[]}));
    const contaminated=JSON.stringify([...conflict.props]); assert.throws(() => conflict.ctx.getJobStatus(req.requestId),/RESERVATION_UNKNOWN/);
    assert.equal(JSON.stringify([...conflict.props]),contaminated); conflict.props.delete('PP_ADMISSION_STATE');
    assert.equal(JSON.stringify([...conflict.props]),initial); assert.equal(conflict.ctx.getJobStatus(req.requestId).status,'STOPPED');
    const legacy=harness(), missing=legacy.request();
    legacy.props.set(legacy.ctx.exposureKey_('org_one'),JSON.stringify({schema:2,organization:'org_one',pending:{
      kind:'RESERVATION',id:missing.requestId,workDigest:'a'.repeat(64),amountCents:25}}));
    const before=JSON.stringify([...legacy.props]); assert.equal(legacy.ctx.getJobStatus(missing.requestId).reason,'LEGACY_RESERVATION_PROOF_MISSING');
    assert.equal(legacy.ctx.startJob(legacy.request(jobId(100))).reservationState,'UNKNOWN_HELD');
    assert.equal(JSON.stringify([...legacy.props]),before); assert.equal(legacy.state.calls.length,0);
  },
  accounting() {
    const h=harness(); h.props.set('PP_MONTHLY_REQUEST_LIMIT','1000'); h.props.set('PP_SESSION_LIMIT_CENTS','100');
    observe(h,'account1',20000);
    for (let i=1; i<=200; i++) {
      const request=h.request(jobId(1000+i)); request.question='distinct question '+i;
      const started=h.ctx.startJob(request); assert.equal(started.status,'RUNNING',String(i));
      h.readyOutputs(started.sessionId);
      const completed=h.ctx.getJobStatus(started.id); assert.equal(completed.status,'OUTPUTS_SAVED',String(i));
      observe(h,'account1',20000-i*5);
      assert.equal(reconcile(h,completed,'receipt_'+String(i).padStart(4,'0'),5).state,'MANUAL_AS_OF');
      h.state.now+=61000;
    }
    observe(h,'account1',19000);
    const exposureKey=[...h.props.keys()].find((key) => key.startsWith('PP_EXPOSURE_'));
    let exposure=JSON.parse(h.props.get(exposureKey));
    assert.equal(exposure.openingCents,20000); assert.equal(exposure.committedCents,1000);
    assert.equal(h.ctx.outstandingCents_(h.ctx.allJobs_(h.ctx.properties_()),h.ctx.readAccountEvidence_('account1')),0);
    const next=h.request(jobId(1201)); next.question='201st question';
    assert.equal(h.ctx.startJob(next).status,'RUNNING');
    exposure=JSON.parse(h.props.get(exposureKey)); assert.equal(exposure.committedCents,1100);
    const output=JSON.stringify(h.ctx.getJobStatus(jobId(1001)));
    assert.ok(!output.includes('receipt_0001') && !output.includes('keyDigest'));

    const unsettled=harness(); observe(unsettled,'account1',30);
    unsettled.state.mode='missing_budget'; const stopped=unsettled.ctx.startJob(unsettled.request());
    assert.equal(stopped.status,'STOPPED'); observe(unsettled,'account1',30);
    const other=unsettled.request(jobId(1)); other.question='another';
    assert.equal(unsettled.ctx.startJob(other).reason,'RESERVATION_INSUFFICIENT');
    laterObservation(unsettled,stopped);
    const setup=unsettled.ctx.getReconciliationSetup(stopped.id);
    assert.throws(() => unsettled.ctx.recordReconciliation({ticket:setup.ticket,jobId:stopped.id,
      reference:'receipt_123',finalChargeDecimal:'0.25',hostedStopped:false,finalChargeIncluded:true,evidenceConfirmed:true,
      upperBoundConfirmed:true,completeCostsConfirmed:true,closedAtOrBeforeBalance:true}),/INVALID_REQUEST/);
    unsettled.state.principal='other@example.test';
    assert.throws(() => unsettled.ctx.getReconciliationSetup(stopped.id),/UNAUTHORIZED/);
    unsettled.state.principal='owner@example.test';
    unsettled.state.now+=300001;
    assert.throws(() => unsettled.ctx.recordReconciliation({ticket:setup.ticket,jobId:stopped.id,
      reference:'receipt_123',finalChargeDecimal:'0.25',hostedStopped:true,finalChargeIncluded:true,evidenceConfirmed:true,
      upperBoundConfirmed:true,completeCostsConfirmed:true,closedAtOrBeforeBalance:true}),/BILLING_VERIFICATION_UNAVAILABLE|RECONCILIATION_UNAVAILABLE/);
    const unknown=harness(); unknown.state.mode='timeout'; const pending=unknown.ctx.startJob(unknown.request());
    assert.throws(() => unknown.ctx.getReconciliationSetup(pending.id),/RECONCILIATION_UNAVAILABLE/);
    for (const failure of ['before','after']) {
      const t=harness(); t.state.mode='missing_budget'; const stopped=t.ctx.startJob(t.request());
      laterObservation(t,stopped);
      const setup=t.ctx.getReconciliationSetup(stopped.id); let fired=false;
      t.state.failSet=(key,value) => {
        if (!fired && key.startsWith('PP_JOB_') && JSON.parse(value).reconciliation) { fired=true; return failure; }
        return null;
      };
      assert.throws(() => t.ctx.recordReconciliation({ticket:setup.ticket,jobId:stopped.id,reference:'receipt_123',
        finalChargeDecimal:'0.25',hostedStopped:true,finalChargeIncluded:true,evidenceConfirmed:true,
        upperBoundConfirmed:true,completeCostsConfirmed:true,closedAtOrBeforeBalance:true}),/OPERATION_FAILED/);
      t.state.failSet=null;
      const stored=JSON.parse(t.props.get('PP_JOB_'+stopped.id));
      assert.equal(!!stored.reconciliation,failure==='after');
      const key=[...t.props.keys()].find((entry) => entry.startsWith('PP_EXPOSURE_'));
      assert.equal(JSON.parse(t.props.get(key)).pending.kind,'RECONCILIATION');
      assert.equal(t.ctx.getJobStatus(stopped.id).reservationState,'UNKNOWN_HELD');
    }
  },
  cycles() {
    const h=harness(); observe(h,'account1',50); h.state.mode='missing_budget';
    const one=h.ctx.startJob(h.request()); assert.equal(one.status,'STOPPED');
    observe(h,'account1',25); reconcile(h,one,'receipt_one',25);
    const second=h.request(jobId(2)); second.question='second';
    const two=h.ctx.startJob(second); assert.equal(two.status,'STOPPED');
    h.state.now+=61000; observe(h,'account1',100); reconcile(h,two,'receipt_two',25);
    const exhausted=h.request(jobId(3)); exhausted.question='third';
    assert.equal(h.ctx.startJob(exhausted).reason,'ENVELOPE_EXHAUSTED');
    h.state.now+=1000; observe(h,'account1',100);
    const setup=h.ctx.getCreditCycleSetup('account1');
    const base={account:'account1',ticket:setup.ticket,reference:'grant_unique_1',grantCents:100,
      grantedAt:new Date(h.state.now-500).toISOString(),newGrantConfirmed:true,noPurchaseConfirmed:true,evidenceConfirmed:true};
    assert.throws(() => h.ctx.recordCreditCycle({...base,newGrantConfirmed:false}),/INVALID_REQUEST/);
    const cycle=h.ctx.recordCreditCycle(base); assert.equal(cycle.state,'MANUAL_AS_OF');
    assert.equal(cycle.carriedCents,0); assert.equal(cycle.openingCents,100);
    const next=h.request(jobId(4)); next.question='fourth';
    assert.equal(h.ctx.startJob(next).status,'STOPPED');
    h.state.now+=1000; observe(h,'account1',100);
    const setup2=h.ctx.getCreditCycleSetup('account1');
    assert.throws(() => h.ctx.recordCreditCycle({...base,ticket:setup2.ticket,
      grantedAt:new Date(h.state.now-500).toISOString()}),/CYCLE_UNAVAILABLE/);
    const exposureKey=[...h.props.keys()].find((key) => key.startsWith('PP_EXPOSURE_'));
    const saved=JSON.parse(h.props.get(exposureKey)); h.props.set('PP_ACCOUNT1_KEY','synthetic-rotated');
    observe(h,'account1',100);
    assert.equal(h.ctx.getCreditCycleSetup('account1').cycle,saved.cycle);
    assert.equal(JSON.parse(h.props.get(exposureKey)).committedCents,saved.committedCents);

    for (const kind of ['UNKNOWN','PARTIAL']) {
      const pending=harness(); observe(pending,'account1',100);
      if (kind==='UNKNOWN') pending.state.mode='timeout';
      else { pending.readyOutputs(); pending.state.failCreateAt=2; }
      const created=pending.ctx.startJob(pending.request());
      const result=kind==='UNKNOWN'?created:pending.ctx.getJobStatus(created.id);
      assert.equal(result.status,'UNKNOWN'); assert.throws(() => pending.ctx.getReconciliationSetup(result.id),/RECONCILIATION_UNAVAILABLE/);
      pending.state.now+=2000; observe(pending,'account1',100);
      const cycleSetup=pending.ctx.getCreditCycleSetup('account1');
      const transition=pending.ctx.recordCreditCycle({account:'account1',ticket:cycleSetup.ticket,
        reference:'grant_unique_'+kind,grantCents:100,grantedAt:new Date(pending.state.now-1000).toISOString(),
        newGrantConfirmed:true,noPurchaseConfirmed:true,evidenceConfirmed:true});
      assert.equal(transition.carriedCents,25);
      observe(pending,'account1',0); pending.state.mode='ok';
      const calls=pending.state.calls.length, same=pending.request(jobId(44));
      assert.equal(pending.ctx.startJob(same).reason,'WORK_UNRESOLVED');
      assert.equal(pending.state.calls.length,calls);
    }
    for (const boundary of ['pending_before','pending_after','grant_before','grant_after','finish_before','finish_after']) {
      const t=harness(); t.state.mode='missing_budget'; assert.equal(t.ctx.startJob(t.request()).status,'STOPPED');
      t.state.now+=2000; observe(t,'account1',1000); const setup=t.ctx.getCreditCycleSetup('account1');
      let fired=false;
      t.state.failSet=(key,value) => {
        if (fired) return null;
        const isExposure=key.startsWith('PP_EXPOSURE_'), state=isExposure?JSON.parse(value):null;
        const matches=boundary.startsWith('pending_') ? isExposure && state.pending && state.pending.kind==='CYCLE' :
          boundary.startsWith('grant_') ? key.startsWith('PP_CYCLE_GRANT_') : isExposure && state.cycle===2 && state.pending===null;
        if (matches) { fired=true; return boundary.endsWith('before')?'before':'after'; }
        return null;
      };
      assert.throws(() => t.ctx.recordCreditCycle({account:'account1',ticket:setup.ticket,reference:'grant_failure',
        grantCents:500,grantedAt:new Date(t.state.now-1000).toISOString(),newGrantConfirmed:true,
        noPurchaseConfirmed:true,evidenceConfirmed:true}),/OPERATION_FAILED/);
      t.state.failSet=null; assert.ok(fired,boundary);
      const key=[...t.props.keys()].find((value) => value.startsWith('PP_EXPOSURE_'));
      const persisted=JSON.parse(t.props.get(key));
      if (!['pending_before','finish_after'].includes(boundary)) {
        assert.equal(persisted.pending.kind,'CYCLE');
        const calls=t.state.calls.length, req=t.request(jobId(99)); req.question='different';
        assert.equal(t.ctx.startJob(req).status,'UNKNOWN'); assert.equal(t.state.calls.length,calls);
      } else if (boundary==='finish_after') {
        assert.equal(persisted.cycle,2); assert.equal(persisted.carriedCents,25);
        assert.equal(t.ctx.getCreditCycleSetup('account1').outstandingCents,25);
      } else assert.equal(persisted.cycle,1);
    }
  },
  charge_safety() {
    const sub=harness(); sub.state.mode='missing_budget'; const subJob=sub.ctx.startJob(sub.request());
    laterObservation(sub,subJob);
    const subSetup=sub.ctx.getReconciliationSetup(subJob.id);
    const subInput={ticket:subSetup.ticket,jobId:subJob.id,reference:'subcent_receipt',finalChargeDecimal:'0.051',
      hostedStopped:true,finalChargeIncluded:true,evidenceConfirmed:true,upperBoundConfirmed:true,completeCostsConfirmed:true,closedAtOrBeforeBalance:true};
    assert.throws(() => sub.ctx.recordReconciliation({...subInput,upperBoundConfirmed:false}),/INVALID_REQUEST/);
    assert.throws(() => sub.ctx.recordReconciliation({...subInput,completeCostsConfirmed:false}),/INVALID_REQUEST/);
    assert.equal(JSON.parse(sub.props.get('PP_JOB_'+subJob.id)).reconciliation,undefined);
    assert.equal(sub.ctx.recordReconciliation(subInput).state,'MANUAL_AS_OF');
    const subReceipt=JSON.parse(sub.props.get('PP_JOB_'+subJob.id)).reconciliation;
    assert.equal(subReceipt.reportedChargeDecimal,'0.051'); assert.equal(subReceipt.finalChargeCents,6);
    assert.equal(sub.ctx.upperBoundCents_('0.000001'),1); assert.equal(sub.ctx.upperBoundCents_('0,050000'),5);

    const overrun=harness(); observe(overrun,'account1',30); overrun.state.mode='missing_budget';
    const stopped=overrun.ctx.startJob(overrun.request());
    assert.equal(reconcile(overrun,stopped,'charge_overrun',40).state,'MANUAL_AS_OF');
    const exposureKey=[...overrun.props.keys()].find((key) => key.startsWith('PP_EXPOSURE_'));
    let exposure=JSON.parse(overrun.props.get(exposureKey));
    assert.equal(exposure.openingCents,30); assert.equal(exposure.committedCents,40);
    assert.equal(JSON.parse(overrun.props.get('PP_JOB_'+stopped.id)).reconciliation.finalChargeCents,40);
    const next=overrun.request(jobId(70)); next.question='new work';
    const calls=overrun.state.calls.length;
    assert.equal(overrun.ctx.startJob(next).reason,'ENVELOPE_EXHAUSTED'); assert.equal(overrun.state.calls.length,calls);

    const boundary=harness(); observe(boundary,'account1',30); boundary.state.mode='missing_budget';
    const b=boundary.ctx.startJob(boundary.request()); reconcile(boundary,b,'charge_boundary',30);
    observe(boundary,'account1',100);
    const denied=boundary.request(jobId(71)); denied.question='next';
    assert.equal(boundary.ctx.startJob(denied).reason,'ENVELOPE_EXHAUSTED');

    const unique=harness(); unique.state.mode='missing_budget';
    const first=unique.ctx.startJob(unique.request()); reconcile(unique,first,'receipt_unique',5);
    const secondRequest=unique.request(jobId(2)); secondRequest.question='second';
    const second=unique.ctx.startJob(secondRequest); laterObservation(unique,second); const ticket=unique.ctx.getReconciliationSetup(second.id);
    const input={ticket:ticket.ticket,jobId:second.id,reference:'receipt_unique',finalChargeDecimal:'0.05',
      hostedStopped:true,finalChargeIncluded:true,evidenceConfirmed:true,upperBoundConfirmed:true,completeCostsConfirmed:true,closedAtOrBeforeBalance:true};
    assert.throws(() => unique.ctx.recordReconciliation(input),/RECONCILIATION_UNAVAILABLE/);
    assert.equal(JSON.parse(unique.props.get('PP_JOB_'+second.id)).reconciliation,undefined);
    assert.throws(() => unique.ctx.getReconciliationSetup(first.id),/RECONCILIATION_UNAVAILABLE/);
    const uniqueKey=[...unique.props.keys()].find((key) => key.startsWith('PP_EXPOSURE_'));
    assert.equal(JSON.parse(unique.props.get(uniqueKey)).committedCents,30);
    for (const invalid of ['-1','1.2345678','NaN','Infinity','1000000.000001','9007199254740991',1.5]) {
      assert.throws(() => unique.ctx.recordReconciliation({...input,reference:'another_receipt',finalChargeDecimal:invalid}),/INVALID_REQUEST/);
    }
    observe(unique,'account1',1000);
    assert.throws(() => unique.ctx.recordReconciliation({...input,reference:'another_receipt'}),/RECONCILIATION_UNAVAILABLE/);

    for (const field of ['sessionId','signer','project','observationId','terminalAt','policy','referenceDigest','reportedChargeDecimal','finalChargeCents','appliedCycle']) {
      const t=harness(); t.state.mode='missing_budget'; const job=t.ctx.startJob(t.request());
      reconcile(t,job,'receipt_tamper',5); const saved=JSON.parse(t.props.get('PP_JOB_'+job.id));
      saved.reconciliation[field] = field==='finalChargeCents' ? 1 : field==='appliedCycle' ? 2 : 'different';
      t.props.set('PP_JOB_'+job.id,JSON.stringify(saved));
      assert.equal(t.ctx.getJobStatus(job.id).reservationState,'UNKNOWN_HELD',field);
      const r=t.request(jobId(3)); r.question='new work'; const count=t.state.calls.length;
      try { const outcome=t.ctx.startJob(r); assert.equal(outcome.reason,'RESERVATION_UNKNOWN',field); }
      catch (error) { assert.match(error.message,/RESERVATION_UNKNOWN/,field); }
      assert.equal(t.state.calls.length,count,field);
    }

    const carried=harness(); carried.state.mode='missing_budget'; const old=carried.ctx.startJob(carried.request());
    carried.state.now+=2000; observe(carried,'account1',1000);
    let cycle=carried.ctx.getCreditCycleSetup('account1');
    carried.ctx.recordCreditCycle({account:'account1',ticket:cycle.ticket,reference:'grant_carried1',grantCents:100,
      grantedAt:new Date(carried.state.now-1000).toISOString(),newGrantConfirmed:true,noPurchaseConfirmed:true,evidenceConfirmed:true});
    reconcile(carried,old,'receipt_carried1',5);
    const ck=[...carried.props.keys()].find((key) => key.startsWith('PP_EXPOSURE_'));
    exposure=JSON.parse(carried.props.get(ck)); assert.equal(exposure.carriedCents,25); assert.equal(exposure.committedCents,5);
    const newReq=carried.request(jobId(4)); newReq.question='different';
    const newJob=carried.ctx.startJob(newReq); assert.equal(newJob.status,'STOPPED');
    carried.state.now+=61000; observe(carried,'account1',1000); cycle=carried.ctx.getCreditCycleSetup('account1');
    carried.ctx.recordCreditCycle({account:'account1',ticket:cycle.ticket,reference:'grant_carried2',grantCents:200,
      grantedAt:new Date(carried.state.now-1000).toISOString(),newGrantConfirmed:true,noPurchaseConfirmed:true,evidenceConfirmed:true});
    exposure=JSON.parse(carried.props.get(ck)); assert.equal(exposure.carriedCents,25); assert.equal(exposure.committedCents,25);
    reconcile(carried,newJob,'receipt_carried2',10);
    exposure=JSON.parse(carried.props.get(ck)); assert.equal(exposure.committedCents,10);
    assert.equal(carried.ctx.getCreditCycleSetup('account1').outstandingCents,0);

    const rotation=harness(); rotation.state.mode='missing_budget'; const original=rotation.ctx.startJob(rotation.request());
    rotation.props.set('PP_ACCOUNT1_PROJECT','new_project'); observe(rotation,'account1',1000);
    assert.throws(() => rotation.ctx.getReconciliationSetup(original.id),/RECONCILIATION_UNAVAILABLE/);
    const rotateKey=[...rotation.props.keys()].find((key) => key.startsWith('PP_EXPOSURE_'));
    assert.equal(JSON.parse(rotation.props.get(rotateKey)).committedCents,25);
    rotation.props.set('PP_ACCOUNT1_KEY','synthetic-key-rotated'); observe(rotation,'account1',1000);
    assert.equal(rotation.ctx.getCreditCycleSetup('account1').committedCents,25);
  },
  reconciliation_io() {
    const boundaries=['ticket_before','ticket_after','pending_before','pending_after','job_before','job_after',
      'ledger_before','ledger_after','delete_before','delete_after'];
    for (const boundary of boundaries) {
      const t=harness(); t.state.mode='missing_budget';
      const first=t.ctx.startJob(t.request()); reconcile(t,first,'receipt_prior',5);
      const request=t.request(jobId(2)); request.question='other work';
      const job=t.ctx.startJob(request); assert.equal(job.status,'STOPPED');
      laterObservation(t,job);
      let ticket=null, fired=false;
      if (!boundary.startsWith('ticket_')) ticket=t.ctx.getReconciliationSetup(job.id).ticket;
      t.state.failSet=(key,value) => {
        if (fired) return null;
        const isExposure=key.startsWith('PP_EXPOSURE_');
        const ledger=isExposure?JSON.parse(value):null;
        const matches=boundary.startsWith('ticket_') ? key==='PP_RECONCILIATION_TICKET' :
          boundary.startsWith('pending_') ? isExposure && ledger.pending && ledger.pending.kind==='RECONCILIATION' :
          boundary.startsWith('job_') ? key==='PP_JOB_'+job.id && !!JSON.parse(value).reconciliation :
          boundary.startsWith('ledger_') ? isExposure && ledger.pending===null && ledger.committedCents===11 : false;
        if (matches) { fired=true; return boundary.endsWith('before')?'before':'after'; }
        return null;
      };
      t.state.failDelete=(key) => {
        if (!fired && boundary.startsWith('delete_') && key==='PP_RECONCILIATION_TICKET') {
          fired=true; return boundary.endsWith('before')?'before':'after';
        }
        return null;
      };
      if (boundary.startsWith('ticket_')) assert.throws(() => t.ctx.getReconciliationSetup(job.id),/OPERATION_FAILED/);
      else assert.throws(() => t.ctx.recordReconciliation({ticket,jobId:job.id,reference:'receipt_second',
        finalChargeDecimal:'0.051',hostedStopped:true,finalChargeIncluded:true,evidenceConfirmed:true,
        upperBoundConfirmed:true,completeCostsConfirmed:true,closedAtOrBeforeBalance:true}),/OPERATION_FAILED/);
      t.state.failSet=null; t.state.failDelete=null; assert.ok(fired,boundary);
      const firstStored=JSON.parse(t.props.get('PP_JOB_'+first.id));
      assert.equal(firstStored.reconciliation.finalChargeCents,5,boundary);
      const key=[...t.props.keys()].find((entry) => entry.startsWith('PP_EXPOSURE_'));
      const ledger=JSON.parse(t.props.get(key));
      const completed=['ledger_after','delete_before','delete_after'].includes(boundary);
      const pending=['pending_after','job_before','job_after','ledger_before'].includes(boundary);
      if (pending) {
        assert.equal(ledger.pending.kind,'RECONCILIATION',boundary);
        assert.equal(t.ctx.getJobStatus(job.id).reservationState,'UNKNOWN_HELD',boundary);
        const count=t.state.calls.length, next=t.request(jobId(3)); next.question='third';
        assert.equal(t.ctx.startJob(next).status,'UNKNOWN',boundary); assert.equal(t.state.calls.length,count,boundary);
      } else if (completed) {
        assert.equal(ledger.pending,null,boundary); assert.equal(ledger.committedCents,11,boundary);
        assert.equal(t.ctx.getJobStatus(job.id).reservationState,'OWNER_RECONCILED_AS_OF',boundary);
        assert.throws(() => t.ctx.getReconciliationSetup(job.id),/RECONCILIATION_UNAVAILABLE/);
      } else {
        assert.equal(ledger.pending,null,boundary); assert.equal(ledger.committedCents,30,boundary);
        assert.equal(t.ctx.getJobStatus(job.id).reservationState,'HELD_UNRECONCILED',boundary);
      }
    }
  },
  integration() {
    const h=harness(); h.readyOutputs();
    const first=h.ctx.startJob(h.request()); assert.equal(first.status,'RUNNING');
    const create=JSON.parse(h.state.calls[0].options.payload);
    assert.equal(create.input,undefined); assert.equal(create.stream,false);
    assert.equal(create.metadata.pulseplate_job_id,h.request().requestId);
    assert.equal(create.agent.model,'gpt-6.1-terra'); assert.equal(create.agent.reasoning.effort,'max');
    assert.equal(create.spend_control.limit,25);
    assert.equal(create.environment.network.access,'disabled');
    assert.equal(create.environment.container_size,'small');
    assert.deepEqual(create.agent.tools,[]);
    assert.ok(!JSON.stringify(create).includes('synthetic-credential'));
    assert.equal(h.state.calls[1].options.headers['Idempotency-Key'],h.request().requestId);
    h.props.set('PP_ENABLED','false'); const calls=h.state.calls.length;
    assert.equal(h.ctx.getJobStatus(first.id).status,'OUTPUTS_SAVED'); assert.ok(h.state.calls.slice(calls).every((call) => call.options.method==='get'));
    h.props.set('PP_ENABLED','true');
    const finished=h.ctx.getJobStatus(first.id); assert.equal(finished.status,'OUTPUTS_SAVED');
    assert.equal(finished.formatValidity.pdf,'UNKNOWN'); assert.equal(finished.formatValidity.png,'UNKNOWN');
    assert.equal(finished.outputObservation.state,'UNKNOWN'); assert.equal(finished.integrity,'OBSERVED_MATCH');
    assert.equal(finished.outputs.length,3); assert.equal(finished.findings.sourceVerification,'unknown');
    assert.equal(finished.blankSourceFlags,0);
    assert.equal(h.ctx.getJobResult(first.id).status,'OUTPUTS_SAVED');
    const csv=[...h.state.outputs.values()].find((f) => f.name.endsWith('-draft.csv'));
    assert.ok(Buffer.from(csv.bytes.map((x) => x & 255)).toString('utf8').includes('"да"'));
    assert.equal(h.state.created.length,3);
    assert.equal(h.ctx.getJobResult(first.id).integrity,'OBSERVED_MATCH');
    csv.bytes=[1,2,3];
    assert.equal(h.ctx.getJobResult(first.id).integrity,'CHANGED');
  },
  ui() {
    const first=uiHarness();
    first.elements.get('recovery').value='11111111-1111-4111-8111-111111111111';
    first.elements.get('output-setup').listeners.click();
    first.elements.get('output-pdf-opened').checked=true;
    first.elements.get('output-attest').listeners.click();
    assert.equal(first.state.calls.some((call) => call.method==='recordOutputObservation'),false);
    first.elements.get('output-png-opened').checked=true;
    first.elements.get('output-attest').listeners.click();
    assert.equal(first.state.calls.find((call) => call.method==='recordOutputObservation').input.pdfId,'file_1');
    assert.match(first.elements.get('status').textContent,/не проверен машинным декодером/);
    first.state.calls=[];
    first.elements.get('recovery').value='11111111-1111-4111-8111-111111111111';
    first.elements.get('reconcile-setup').listeners.click();
    first.elements.get('reconcile-charge').value='0.051'; first.elements.get('reconcile-reference').value='receipt_valid';
    first.elements.get('reconcile-stopped').checked=true; first.elements.get('reconcile-included').checked=true;
    first.elements.get('reconcile-evidence').checked=true;
    first.elements.get('reconcile-save').listeners.click();
    assert.equal(first.state.calls.some((call) => call.method==='recordReconciliation'),false);
    first.elements.get('reconcile-upper').checked=true; first.elements.get('reconcile-complete').checked=true;
    first.elements.get('reconcile-save').listeners.click();
    assert.equal(first.state.calls.find((call) => call.method==='recordReconciliation').input.finalChargeDecimal,'0.051');
    assert.equal(first.state.calls.find((call) => call.method==='recordReconciliation').input.closedAtOrBeforeBalance,true);
    assert.ok(fs.readFileSync(path.join(__dirname,'Index.html'),'utf8').includes('остановились не позднее указанного наблюдения баланса'));
    first.state.calls=[];
    first.elements.get('account-setup').listeners.click(); first.elements.get('account').value='account1';
    first.elements.get('confirmed').checked=true; first.elements.get('full-balance').checked=true;
    first.elements.get('recharge-off').checked=true; first.elements.get('prepaid-only').checked=true;
    first.elements.get('balance').value='-1.50'; first.elements.get('attest').listeners.click();
    assert.match(first.elements.get('status').textContent,/-1\.50 USD/);
    assert.match(first.elements.get('status').textContent,/без оплаты долга/);
    first.state.calls=[];
    first.elements.get('form').listeners.submit({preventDefault() {}});
    assert.equal(first.state.calls[0].request.fileId,'PILOT');
    assert.equal(first.elements.get('start').disabled,false);
    assert.match(first.elements.get('status').textContent,/Заголовки CSV/);
    assert.match(first.elements.get('status').textContent,/исправить данные и попробовать снова/);
    assert.equal(first.state.storage.size,0);
    const nonInput=uiHarness(); nonInput.state.backendStart=() =>
      ({status:'REJECTED',submission:'NOT_SENT',reason:'RESERVATION_UNKNOWN'});
    nonInput.elements.get('form').listeners.submit({preventDefault() {}});
    assert.doesNotMatch(nonInput.elements.get('status').textContent,/исправить данные|попробовать снова/);
    first.state.behavior='unknown'; first.elements.get('form').listeners.submit({preventDefault() {}});
    assert.equal(first.elements.get('start').disabled,true);
    assert.equal(first.state.storage.get('pulseplate_job_id'),'11111111-1111-4111-8111-111111111111');
    const reloaded=uiHarness(first.state.storage);
    assert.equal(reloaded.elements.get('start').disabled,true);
    assert.equal(reloaded.elements.get('recovery').value,'11111111-1111-4111-8111-111111111111');
    reloaded.elements.get('refresh').listeners.click();
    assert.equal(reloaded.state.calls[0].method,'getJobStatus');
    assert.equal(reloaded.elements.get('start').disabled,true);
    assert.match(reloaded.elements.get('status').textContent,/не найдено/);
    for (const terminal of ['FAILED','STOPPED']) {
      const page=uiHarness(first.state.storage);
      page.state.lookupJob={id:'11111111-1111-4111-8111-111111111111',status:terminal,
        sessionId:'sess_1',rowCount:1,blankSourceFlags:0,outputs:[],findings:[]};
      page.elements.get('refresh').listeners.click();
      assert.equal(page.elements.get('new-job').disabled,false);
      assert.match(page.elements.get('status').textContent,/sess_1/);
      page.elements.get('new-job').listeners.click();
      assert.equal(page.elements.get('start').disabled,false);
      assert.match(page.elements.get('previous-job').textContent,/11111111/);
      assert.match(page.elements.get('status').textContent,/платной/);
      assert.equal(page.state.calls.length,1);
      const reopened=uiHarness(page.state.storage);
      assert.match(reopened.elements.get('previous-job').textContent,/11111111/);
    }
    const unknown=uiHarness(first.state.storage);
    unknown.state.lookupJob={id:'11111111-1111-4111-8111-111111111111',status:'UNKNOWN',
      sessionId:'sess_1',rowCount:1,blankSourceFlags:0,outputs:[],findings:[]};
    unknown.elements.get('refresh').listeners.click();
    assert.equal(unknown.elements.get('new-job').disabled,true);
    assert.equal(unknown.elements.get('start').disabled,true);
    assert.match(unknown.elements.get('status').textContent,/Не повторяйте ту же работу/);
    assert.match(unknown.elements.get('status').textContent,/не распознаёт все перефразирования/);
    // Run the actual server rejection through the page after an uncertain account-1 submit.
    const server=harness(); server.state.mode='timeout';
    const earlier=server.ctx.startJob(server.request()); assert.equal(earlier.status,'UNKNOWN');
    observe(server,'account1',0); server.state.mode='ok';
    assert.equal(server.ctx.eligibleAccount_().name,'account2');
    const callsBefore=server.state.calls.length, probesBefore=server.state.probes.length;
    const refusal=uiHarness(); refusal.state.backendStart=(request) => server.ctx.startJob(request);
    const rejectedId=jobId(82); refusal.state.requestId=rejectedId;
    refusal.elements.get('source').value='manual'; refusal.elements.get('file').value='input_1';
    refusal.elements.get('separator').value=';'; refusal.elements.get('question').value=server.request().question;
    refusal.elements.get('form').listeners.submit({preventDefault() {}});
    assert.deepEqual(JSON.parse(JSON.stringify(refusal.state.actualResponse)),
      {status:'REJECTED',submission:'NOT_SENT',reason:'WORK_UNRESOLVED'});
    const expected='Новый запрос не отправлен. Сервер не сообщил ни ID, ни статус прежнего задания. ' +
      'Если вы знаете ID, введите его в поле восстановления и проверьте состояние. ' +
      'Не повторяйте ту же работу, даже перефразируя вопрос: проверка точного повтора не распознаёт все перефразирования. ' +
      'Для другой задачи выберите «Подготовить другую задачу».';
    assert.equal(refusal.elements.get('status').textContent,expected);
    assert.doesNotMatch(refusal.elements.get('status').textContent,/исправить данные|попробовать снова/);
    assert.ok(!refusal.elements.get('status').textContent.includes(earlier.id));
    assert.ok(!refusal.elements.get('status').textContent.includes(rejectedId));
    assert.equal(refusal.elements.get('recovery').value,'');
    assert.equal(refusal.state.storage.has('pulseplate_job_id'),false);
    assert.equal(refusal.state.storage.get('pulseplate_unresolved_work'),'true');
    assert.equal(refusal.elements.get('start').disabled,true);
    assert.equal(refusal.elements.get('new-job').disabled,false);
    assert.equal(server.state.calls.length,callsBefore); assert.equal(server.state.probes.length,probesBefore);
    refusal.elements.get('question').value+=' ';
    refusal.elements.get('form').listeners.submit({preventDefault() {}});
    assert.equal(refusal.state.calls.length,1); assert.equal(server.state.calls.length,callsBefore);

    const guarded=uiHarness(refusal.state.storage);
    assert.equal(guarded.elements.get('status').textContent,expected);
    assert.equal(guarded.elements.get('start').disabled,true);
    assert.equal(guarded.elements.get('new-job').disabled,false);
    assert.equal(guarded.elements.get('recovery').value,'');
    guarded.elements.get('form').listeners.submit({preventDefault() {}});
    assert.equal(guarded.state.calls.length,0); assert.equal(server.state.calls.length,callsBefore);
    const unknownId=uiHarness(new Map(refusal.state.storage));
    unknownId.elements.get('recovery').value=jobId(99); unknownId.elements.get('refresh').listeners.click();
    assert.match(unknownId.elements.get('status').textContent,/не найдено/);
    assert.match(unknownId.elements.get('status').textContent,/Не повторяйте ту же работу/);
    assert.equal(unknownId.elements.get('start').disabled,true);
    assert.equal(unknownId.elements.get('new-job').disabled,false);
    guarded.elements.get('recovery').value=earlier.id;
    guarded.state.lookupJob=server.ctx.getJobStatus(earlier.id);
    guarded.elements.get('refresh').listeners.click();
    assert.equal(guarded.state.calls[0].id,earlier.id);
    assert.match(guarded.elements.get('status').textContent,/Не повторяйте ту же работу/);
    assert.equal(guarded.elements.get('start').disabled,true);
    assert.equal(guarded.elements.get('new-job').disabled,false);
    const beforeTransition=guarded.state.calls.length;
    guarded.elements.get('new-job').listeners.click();
    assert.equal(guarded.elements.get('start').disabled,false);
    assert.equal(guarded.elements.get('new-job').disabled,true);
    assert.equal(guarded.elements.get('recovery').value,earlier.id);
    assert.equal(guarded.state.storage.has('pulseplate_unresolved_work'),false);
    assert.equal(guarded.state.storage.has('pulseplate_job_id'),false);
    assert.match(guarded.elements.get('status').textContent,/другую задачу/);
    assert.match(guarded.elements.get('status').textContent,/Не повторяйте/);
    assert.equal(guarded.state.calls.length,beforeTransition);
    assert.equal(server.state.calls.slice(callsBefore).every((call) => call.options.method==='get'),true);
    assert.equal(server.state.probes.length,probesBefore+1);
    assert.ok(server.state.probes.at(-1).url.includes('/sessions?limit=100&metadata'));
    const resumed=uiHarness(guarded.state.storage); assert.equal(resumed.elements.get('start').disabled,false);

    const partial=uiHarness(first.state.storage);
    partial.state.lookupJob={id:'11111111-1111-4111-8111-111111111111',status:'OUTPUTS_SAVED',
      rowCount:130,blankSourceFlags:110,outputs:[],findings:{summary:'Частичный отчёт',sources:[],
        rowsIncluded:100,rowsTotal:130,rowsOmitted:30,blankIncluded:100,blankTotal:110,blankOmitted:10}};
    partial.elements.get('refresh').listeners.click();
    const coverage=partial.elements.get('result').children.map((child) => child.textContent).join('\n');
    assert.match(coverage,/100 из 130 выбранных строк; пропущено 30/);
    assert.match(coverage,/Пустых отметок среди выбранных показано 100 из 110; пропущено 10/);
  },
  failures() {
    for (const mutation of ['pending','failed','cancelled','tool','tool_error','wrong_session','wrong_turn','wrong_path','duplicate','oversize','bad_pdf','page_missing','drive_unknown','readback','partial_drive','source_changed','doc_changed','doc_missing','doc_no_version','invented_zero','changed_state','changed_flag']) {
      const h=harness(); h.readyOutputs();
      if (mutation==='pending') h.state.turns[0].status='in_progress';
      if (mutation==='failed') h.state.turns[0].status='failed';
      if (mutation==='cancelled') h.state.turns[0].status='cancelled';
      if (mutation==='tool') h.state.items.push({id:'bad',turn_id:'turn_1',type:'command_execution',status:'failed',exit_code:1});
      if (mutation==='tool_error') h.state.items.push({id:'bad',turn_id:'turn_1',type:'function_call_output',status:'completed',error:'failed'});
      if (mutation==='wrong_session') h.state.artifacts[2].session_id='sess_other';
      if (mutation==='wrong_turn') h.state.artifacts[2].turn_id='turn_other';
      if (mutation==='wrong_path') h.state.artifacts[2].path='/workspace/outputs/other.csv';
      if (mutation==='duplicate') h.state.artifacts.push({...h.state.artifacts[2],id:'art_99'});
      if (mutation==='oversize') h.state.artifacts[3].size_bytes=2097153;
      if (mutation==='bad_pdf') h.state.conversionMode='bad_pdf';
      if (mutation==='page_missing') h.state.mode='page_missing';
      if (mutation==='drive_unknown') h.state.mode='drive_unknown';
      if (mutation==='readback') h.state.noReadback=true;
      if (mutation==='partial_drive') h.state.failCreateAt=2;
      if (mutation==='invented_zero' || mutation==='changed_state' || mutation==='changed_flag') {
        const parsed=h.ctx.parseFoodCsv_(h.state.csv,';');
        if (mutation==='invented_zero') { parsed.records[0].nutrients['У / 100 г']=0; parsed.records[0].decimals['У / 100 г']='0'; }
        if (mutation==='changed_state') parsed.records[0].fields['Состояние']='приготовленный';
        if (mutation==='changed_flag') parsed.records[0].fields['Проверено']='нет';
        h.state.binary.art_3=Buffer.from(h.ctx.safeDraftCsv_(parsed));
        h.state.artifacts[2].size_bytes=h.state.binary.art_3.length;
      }
      const first=h.ctx.startJob(h.request());
      if (mutation==='source_changed') h.state.version='9';
      if (mutation==='doc_changed') h.state.oracleVersion='8';
      if (mutation==='doc_missing') h.state.oracleUnavailable=true;
      if (mutation==='doc_no_version') h.state.oracleVersion=undefined;
      const after=h.ctx.getJobStatus(first.id);
      const expected=mutation==='pending'?'RUNNING': ['oversize','invented_zero','changed_state','changed_flag'].includes(mutation)?'OUTPUTS_SAVED':
        ['drive_unknown','readback','partial_drive'].includes(mutation)?'UNKNOWN':
        ['doc_missing','doc_no_version'].includes(mutation)?'WAITING_CONTEXT':mutation==='bad_pdf'?'WAITING_CONVERSION':['failed','cancelled','source_changed','doc_changed','wrong_session','wrong_turn','wrong_path','duplicate','page_missing'].includes(mutation)?'STOPPED':'REVIEW_REQUIRED';
      assert.equal(after.status,expected,mutation);
      if (['oversize','invented_zero','changed_state','changed_flag'].includes(mutation)) {
        if (mutation==='oversize') assert.equal(after.findings.proposalStatus,'PROPOSAL_REJECTED');
        else assert.equal(after.findings.draftStatus,'DRAFT_REJECTED');
        assert.equal(after.findings.answerStatus,'PARTIAL');
        const output=[...h.state.outputs.values()].find((file) => file.name.endsWith('-draft.csv'));
        const trusted=h.ctx.parseFoodCsv_(output.bytes,',').records[0];
        assert.equal(trusted.decimals['У / 100 г'],null);
        assert.equal(trusted.fields['Состояние'],'сырой'); assert.equal(trusted.fields['Проверено'],'да');
      }
      if (['doc_changed','doc_missing','doc_no_version'].includes(mutation)) assert.equal(h.state.created.length,0,mutation);
      if (mutation==='partial_drive') assert.equal(after.outputs.length,1);
      const writes=h.state.created.length;
      if (!['bad_pdf','doc_missing','doc_no_version'].includes(mutation)) { h.ctx.getJobStatus(first.id); assert.equal(h.state.created.length,writes,mutation); }
    }
  },
  row_report() {
    const h=harness(), rows=[];
    for (let i=0;i<30;i++) {
      const id=i===0?'oats':i===22?'lemon':'synthetic_'+i;
      const name=i===0?'Овсяные хлопья':i===22?'Лимонный сок':'Продукт '+i;
      const fdc=i===0?'173904':String(200000+i);
      rows.push(rowValues(id,name,'сырой',['100','1.5','0','2','1','5'],fdc,
        'https://fdc.nal.usda.gov/food-details/'+fdc+'/nutrients',i<22?'':i===22?'2026-10-25':'да'));
    }
    h.state.csv=syntheticRows(h,rows); h.readyOutputs();
    const job=h.ctx.startJob(h.request()); const result=h.ctx.getJobStatus(job.id), html=h.state.reports[0];
    assert.equal(result.status,'OUTPUTS_SAVED'); assert.equal(result.findings.rowsTotal,30);
    assert.equal(result.findings.rowsIncluded,30); assert.equal(result.findings.rowsOmitted,0);
    assert.equal(result.findings.blankTotal,22); assert.equal(result.findings.blankIncluded,22);
    assert.equal(result.findings.blankOmitted,0);
    assert.ok(html.includes('Всего строк: 30; показано: 30; пропущено: 0'));
    assert.ok(html.includes('Пустых отметок: 22; показано пустых: 22; пропущено пустых: 0. Заполненных отметок: 8'));
    assert.equal(h.ctx.safeFdcLink_('https://fdc.nal.usda.gov/food-details/173904/nutrients','173904'),
      'https://fdc.nal.usda.gov/food-details/173904/nutrients');
    for (const url of ['javascript:alert(1)','https://fdc.nal.usda.gov.evil.test/food-details/173904/nutrients',
      'https://fdc.nal.usda.gov/food-details/173904/nutrients?x=1','https://fdc.nal.usda.gov/food-details/123/nutrients']) {
      assert.equal(h.ctx.safeFdcLink_(url,'173904'),null);
    }
    for (const value of ['oats','Овсяные хлопья','173904','https://fdc.nal.usda.gov/food-details/173904/nutrients',
      'lemon','Лимонный сок','2026-10-25']) assert.ok(html.includes(value),value);
    const oatsRow=rowFor(html,'oats'), lemonRow=rowFor(html,'lemon');
    for (const value of ['Овсяные хлопья','173904','пустая:',
      'https://fdc.nal.usda.gov/food-details/173904/nutrients']) assert.ok(oatsRow.includes(value),value);
    for (const value of ['Лимонный сок','2026-10-25','заполнена:']) assert.ok(lemonRow.includes(value),value);
    assert.equal((html.match(/<td>пустая:/g) || []).length,22);
    assert.equal((html.match(/<td>заполнена:/g) || []).length,8);
    assert.equal(JSON.stringify(h.state.chartRows),JSON.stringify([['заполнена',8],['пустая',22]]));
    const csv=[...h.state.outputs.values()].find((file) => file.name.endsWith('-draft.csv'));
    assert.equal(h.ctx.parseFoodCsv_(csv.bytes,',').row_count,30);

    const missing=harness();
    missing.state.csv=syntheticRows(missing,[
      rowValues('blank-energy','Ноль и пропуск','сырой',['','0','1','2','3','4'],'11','not-a-url','\t \n'),
      rowValues('blank-protein','Второй','варёный',['0','','1','2','3','4'],'12','javascript:alert(1)','да','')]);
    missing.readyOutputs(); const missingJob=missing.ctx.startJob(missing.request());
    assert.equal(missing.ctx.getJobStatus(missingJob.id).status,'OUTPUTS_SAVED');
    const missingHtml=missing.state.reports[0];
    const first=missingHtml.match(/<tr><td><span[^>]*>blank-energy<\/span>[\s\S]*?<\/tr>/)[0];
    const second=missingHtml.match(/<tr><td><span[^>]*>blank-protein<\/span>[\s\S]*?<\/tr>/)[0];
    assert.ok(first.includes('Ккал / 100 г')); assert.ok(!first.includes('Б / 100 г'));
    assert.ok(first.includes('пустая:') && first.includes('&#9; &#10;'));
    assert.ok(second.includes('Б / 100 г')); assert.ok(!second.includes('Ккал / 100 г'));
    assert.ok(first.includes('synthetic-v1')); assert.ok(second.includes('<td>неизвестно</td>'));
    assert.ok(second.includes('javascript:alert(1)')); assert.ok(!second.includes('href="javascript:'));

    const hostile=harness();
    hostile.state.csv=syntheticRows(hostile,[rowValues('=HYPERLINK("x")','<img src=x onerror=alert(1)>😀',
      '<script>state</script>',['0','0','0','0','0','0'],'99','https://evil.test/?x=<svg>', '<b>нет</b>', '<script>release</script>')]);
    hostile.readyOutputs(); const hostileJob=hostile.ctx.startJob(hostile.request());
    assert.equal(hostile.ctx.getJobStatus(hostileJob.id).status,'OUTPUTS_SAVED');
    const hostileHtml=hostile.state.reports[0];
    assert.ok(hostileHtml.includes('&lt;img src=x onerror=alert(1)&gt;😀'));
    assert.ok(hostileHtml.includes('&lt;script&gt;state&lt;/script&gt;'));
    assert.ok(hostileHtml.includes('&lt;script&gt;release&lt;/script&gt;'));
    assert.ok(hostileHtml.includes('&lt;b&gt;нет&lt;/b&gt;'));
    assert.ok(hostileHtml.includes('https://evil.test/?x=&lt;svg&gt;'));
    assert.ok(!hostileHtml.includes('<script>state</script>') && !hostileHtml.includes('href="https://evil.test/'));
    const hostileCsv=[...hostile.state.outputs.values()].find((file) => file.name.endsWith('-draft.csv'));
    assert.ok(Buffer.from(hostileCsv.bytes.map((value) => value & 255)).toString('utf8').includes('"\'=HYPERLINK'));
    const invalidFdc=syntheticRows(hostile,[rowValues('x','name','сырой',['0','0','0','0','0','0'],
      '<script>','https://example.test/','')]);
    assert.throws(() => hostile.ctx.parseFoodCsv_(invalidFdc,';'),/INVALID_FDC_ID/);

    const large=harness(), many=[];
    for (let i=0;i<130;i++) many.push(rowValues('row_'+i,'Имя '+i,'сырой',['0','0','0','0','0','0'],
      String(300000+i),'https://example.test/'+i,i<110?'':'yes'));
    large.state.csv=syntheticRows(large,many); large.readyOutputs(); const largeJob=large.ctx.startJob(large.request());
    const partial=large.ctx.getJobStatus(largeJob.id); assert.equal(partial.status,'OUTPUTS_SAVED');
    assert.equal(partial.findings.rowsIncluded,100); assert.equal(partial.findings.rowsTotal,130);
    assert.equal(partial.findings.rowsOmitted,30); assert.equal(partial.findings.blankIncluded,100);
    assert.equal(partial.findings.blankTotal,110); assert.equal(partial.findings.blankOmitted,10);
    assert.ok(large.state.reports[0].includes('ТАБЛИЦА ЧАСТИЧНАЯ'));
    assert.ok(Buffer.byteLength(large.state.reports[0])<=65536);
    const largeCsv=[...large.state.outputs.values()].find((file) => file.name.endsWith('-draft.csv'));
    assert.equal(large.ctx.parseFoodCsv_(largeCsv.bytes,',').row_count,130);

    const wide=harness(), marker='<'.repeat(4096);
    wide.state.csv=syntheticRows(wide,[rowValues('small','normal','сырой',['0','0','0','0','0','0'],'1','source',''),
      rowValues(marker,marker,marker,['0','0','0','0','0','0'],'2',marker,marker)]);
    wide.readyOutputs(); const wideJob=wide.ctx.startJob(wide.request());
    const wideResult=wide.ctx.getJobStatus(wideJob.id); assert.equal(wideResult.status,'OUTPUTS_SAVED');
    assert.equal(wideResult.findings.rowsIncluded,1); assert.equal(wideResult.findings.rowsOmitted,1);
    assert.ok(wide.state.reports[0].includes('ТАБЛИЦА ЧАСТИЧНАЯ'));
    assert.ok(Buffer.byteLength(wide.state.reports[0])<=65536);
  },
  question_analysis() {
    const rows=[
      rowValues('chicken','Курица','cooked',['165','31.02','3','0','0','74'],'171477','https://fdc.nal.usda.gov/food-details/171477/nutrients','да'),
      rowValues('tofu','Тофу','ready',['100','15,7','3','1','0','8'],'100002','source',''),
      rowValues('oats','Овёс','raw',['100','','2','4','1','2'],'100003','source',''),
      rowValues('zero','Ноль','dry',['1','0','0','0','0','0'],'100004','source','да')
    ];
    const execute=(question,proposal,input=rows) => {
      const h=harness(); h.state.csv=syntheticRows(h,input); h.state.proposal=proposal; h.readyOutputs();
      const request=h.request(); request.question=question;
      const started=h.ctx.startJob(request), result=h.ctx.getJobStatus(started.id);
      assert.equal(result.status,'OUTPUTS_SAVED'); assert.equal(result.findings.answerStatus,'PARTIAL');
      assert.equal(result.findings.interpretation,'MODEL_PROPOSED_UNCONFIRMED');
      return {h,result,html:h.state.reports[0],event:JSON.parse(h.state.calls.find((call) => call.url.endsWith('/events')).options.payload)};
    };
    const first=execute('у каких отсутствует отметка',questionProposal('blank_verification'));
    const protein=execute('у какого продукта больше белка',questionProposal('max','Б / 100 г'));
    assert.notEqual(JSON.stringify(first.event),JSON.stringify(protein.event));
    assert.equal(first.event.events[0].input[0].content[0].text,'у каких отсутствует отметка');
    assert.equal(protein.event.events[0].input[0].content[0].text,'у какого продукта больше белка');
    assert.equal(first.h.ctx.sha256_(first.h.state.csv),protein.h.ctx.sha256_(protein.h.state.csv));
    assert.equal(first.result.findings.operation,'blank_verification'); assert.equal(first.result.findings.resultCount,2);
    assert.equal(protein.result.findings.operation,'max'); assert.equal(protein.result.findings.field,'Б / 100 г');
    assert.equal(protein.result.findings.resultCount,1); assert.equal(protein.result.findings.excludedUnknown,1);
    const chicken=rowFor(protein.html,'chicken');
    for (const term of ['Курица','cooked','31.02 г/100 г','171477']) assert.ok(chicken.includes(term),term);
    assert.ok(!protein.html.includes('>tofu</span>')); assert.ok(!protein.html.includes('у какого продукта больше белка'));
    assert.ok(protein.html.includes('Неподтверждённая интерпретация модели'));
    assert.equal(JSON.stringify(first.h.state.chartRows),JSON.stringify([['заполнена',2],['пустая',2]]));
    assert.equal(JSON.stringify(protein.h.state.chartRows),JSON.stringify([['№1: 31.02',31.02]]));
    const mismatch=execute('у каких отсутствует отметка',questionProposal('max','Б / 100 г'));
    assert.equal(mismatch.result.findings.interpretation,'MODEL_PROPOSED_UNCONFIRMED');
    assert.equal(mismatch.result.findings.answerStatus,'PARTIAL');
    assert.ok(mismatch.html.includes('Неподтверждённая интерпретация модели'));

    const close=[
      rowValues('a','<script>A</script>','raw',['1','0,100000000000000001','0','0','0','0'],'11','javascript:bad',''),
      rowValues('c','Гамма','dry',['1','0.100000000000000002','0','0','0','0'],'13','source','да'),
      rowValues('b','Бета','cooked',['1','0,100000000000000002','0','0','0','0'],'12','source',''),
      rowValues('d','Неизвестно','ready',['1','','0','0','0','0'],'14','source','да'),
      rowValues('e','Ноль','raw',['1','0','0','0','0','0'],'15','source','да')
    ];
    const top=execute('топ один белок',questionProposal('top','Б / 100 г',1),close);
    assert.equal(top.result.findings.resultCount,2); assert.equal(top.result.findings.rowsIncluded,2);
    assert.equal(Number('0.100000000000000001'),Number('0.100000000000000002'));
    assert.equal(top.result.findings.excludedUnknown,1); assert.ok(rowFor(top.html,'b').includes('0.100000000000000002 г/100 г'));
    assert.ok(rowFor(top.html,'c').includes('0.100000000000000002 г/100 г')); assert.ok(!top.html.includes('>a</span>'));
    assert.ok(top.html.indexOf('>b</span>') < top.html.indexOf('>c</span>'));
    assert.equal(top.result.findings.chartTotal,2); assert.ok(top.html.includes('графике приблизительны'));
    const maximum=execute('максимум белка',questionProposal('max','Б / 100 г'),close);
    assert.equal(maximum.result.findings.resultCount,2);
    assert.ok(maximum.html.indexOf('>b</span>') < maximum.html.indexOf('>c</span>'));
    const minimum=execute('минимум белка',questionProposal('min','Б / 100 г'),close);
    assert.equal(minimum.result.findings.resultCount,1); assert.ok(rowFor(minimum.html,'e').includes('0 г/100 г'));
    const minTies=close.concat([rowValues('f','Другой ноль','raw',['1','0.000','0','0','0','0'],'16','source','да')]);
    const minimumTies=execute('минимум белка',questionProposal('min','Б / 100 г'),minTies);
    assert.equal(minimumTies.result.findings.resultCount,2);
    assert.ok(rowFor(minimumTies.html,'e').includes('0 г/100 г') && rowFor(minimumTies.html,'f').includes('0 г/100 г'));
    const missing=execute('нет белка в данных',questionProposal('missing_nutrients','Б / 100 г'),close);
    assert.equal(missing.result.findings.resultCount,1); assert.ok(rowFor(missing.html,'d').includes('Б / 100 г'));
    const allMissing=execute('нет каких-либо значений',questionProposal('missing_nutrients'),close);
    assert.equal(allMissing.result.findings.resultCount,1); assert.ok(rowFor(allMissing.html,'d').includes('Б / 100 г'));
    const none=close.map((row) => { const copy=row.slice(); copy[4]=''; return copy; });
    const unknown=execute('максимум белка',questionProposal('max','Б / 100 г'),none);
    assert.equal(unknown.result.findings.noKnown,true); assert.equal(unknown.result.findings.resultCount,0);
    assert.equal(unknown.result.findings.excludedUnknown,5); assert.ok(unknown.html.includes('числовой ответ недоступен'));
    const noState=execute('максимум белка',questionProposal('max','Б / 100 г'),[
      rowValues('state_unknown','Продукт','',['1','2','0','0','0','0'],'17','source','')]);
    assert.ok(rowFor(noState.html,'state_unknown').includes('неизвестно / 100 г'));
    const draft=[...top.h.state.outputs.values()].find((file) => file.name.endsWith('-draft.csv'));
    const draftText=Buffer.from(draft.bytes.map((value) => value & 255)).toString('utf8');
    assert.ok(draftText.includes('0.100000000000000001') && draftText.includes('0.100000000000000002'));
    const tooPrecise=syntheticRows(top.h,[rowValues('long','long','raw',['1','1'.repeat(65),'0','0','0','0'],'99','source','')]);
    assert.throws(() => top.h.ctx.parseFoodCsv_(tooPrecise,';'),/INVALID_NUTRIENT/);
    for (const proposal of [questionProposal('unsupported'),questionProposal('other'),
      {...questionProposal('max','Б / 100 г'),extra:'<script>alert(1)</script>'},
      questionProposal('top','Б / 100 г',21),questionProposal('top','Б / 100 г','1'),
      questionProposal('max','Б / 100 г',1),questionProposal('max',null),questionProposal('max','<script>')]) {
      const rejected=execute('неподдерживаемый вопрос',proposal,close);
      assert.equal(rejected.result.findings.operation,'unsupported');
      assert.equal(rejected.result.findings.resultCount,0); assert.ok(rejected.html.includes('требуется проверка человеком'));
      assert.ok(!rejected.html.includes('<script>') && !rejected.html.includes('>b</span>'));
    }
    for (const [field,unit] of [['Ккал / 100 г','ккал/100 г'],['Б / 100 г','г/100 г'],['Ж / 100 г','г/100 г'],
      ['У / 100 г','г/100 г'],['Клетчатка / 100 г','г/100 г'],['Натрий мг / 100 г','мг/100 г']]) {
      const result=execute('максимум',questionProposal('max',field));
      assert.equal(result.result.findings.field,field); assert.ok(result.html.includes(unit),field);
    }
    const ties=[];
    for (let i=0;i<130;i++) ties.push(rowValues('tie_'+i,'Продукт '+i,'cooked',['1','5','0','0','0','0'],String(300000+i),'source',''));
    const bounded=execute('топ один белок',questionProposal('top','Б / 100 г',1),ties);
    assert.equal(bounded.result.findings.resultCount,130); assert.equal(bounded.result.findings.rowsIncluded,100);
    assert.equal(bounded.result.findings.rowsOmitted,30); assert.equal(bounded.result.findings.chartShown,20);
    assert.equal(bounded.result.findings.chartTotal,130); assert.ok(bounded.html.includes('ТАБЛИЦА ЧАСТИЧНАЯ'));
  },
  replay_boundary() {
    function uncertain() {
      const h=harness(); h.state.mode='timeout';
      const original=h.ctx.startJob(h.request()); assert.equal(original.status,'UNKNOWN');
      const stored=JSON.parse(h.props.get('PP_JOB_'+original.id));
      assert.equal(stored.replayVersion,'csv-utf8-question-v1');
      assert.equal(stored.sourceId,'input_1'); assert.equal(stored.sourceVersion,'8');
      assert.equal(stored.sourceDigest,h.ctx.sha256_(h.state.csv)); assert.equal(stored.contextVersion,'v1');
      assert.ok(!JSON.stringify(original).includes(stored.workDigest));
      const previous=h.state.calls.length;
      assert.equal(h.ctx.startJob(h.request()).status,'UNKNOWN'); assert.equal(h.state.calls.length,previous);
      observe(h,'account1',0); h.state.mode='ok';
      return {h,original,stored};
    }
    for (const variant of ['version','file','context','all']) {
      const {h,stored}=uncertain(), next=h.request(jobId(2));
      if (['version','all'].includes(variant)) h.state.version='9';
      if (['file','all'].includes(variant)) next.fileId='input_2';
      if (['context','all'].includes(variant)) {
        const pack=JSON.parse(h.props.get('PP_CONTEXT_PACK')); pack.version='v2';
        h.props.set('PP_CONTEXT_PACK',JSON.stringify(pack));
      }
      const calls=h.state.calls.length, probes=h.state.probes.length;
      const blocked=h.ctx.startJob(next);
      assert.equal(blocked.reason,'WORK_UNRESOLVED',variant);
      assert.equal(h.state.calls.length,calls,variant); assert.equal(h.state.probes.length,probes,variant);
      assert.ok(!JSON.stringify(blocked).includes(stored.workDigest));
    }
    for (const change of ['bytes','question','paraphrase']) {
      const {h}=uncertain(), next=h.request(jobId(3));
      if (change==='bytes') {
        const before=Buffer.from(h.state.csv).toString('utf8'), after=before.replace(';100;',';101;');
        assert.notEqual(after,before); h.state.csv=Array.from(Buffer.from(after)); h.state.version='9';
      }
      if (change==='question') next.question+='!';
      if (change==='paraphrase') next.question='Какие записи не имеют флага?';
      const result=h.ctx.startJob(next); assert.equal(result.status,'RUNNING',change);
      assert.equal(h.state.calls.at(-1).options.headers['OpenAI-Project'],'proj_two');
    }
    const sample=harness(), digest=sample.ctx.sha256_(sample.state.csv), question=sample.request().question;
    assert.notEqual(sample.ctx.replayDigest_(digest,';',question),sample.ctx.replayDigest_(digest,',',question));
    assert.notEqual(sample.ctx.replayDigest_(digest,';',question),sample.ctx.replayDigest_(digest,';',question+'!'));

    for (const status of ['RUNNING','WAITING_CONTEXT','WAITING_SOURCE','WAITING_CONVERSION','REVIEW_REQUIRED','COLLECTING','PUBLISHING','UNKNOWN','STOPPED','FAILED']) {
      const h=harness(); h.state.mode=status==='STOPPED'?'missing_budget':'ok';
      const job=h.ctx.startJob(h.request());
      h.ctx.updateJob_(job.id,'owner@example.test',(value) => { value.status=status; if (status==='PUBLISHING') value.pendingPath='report.pdf'; });
      observe(h,'account1',0); h.state.mode='ok';
      const count=h.state.calls.length, next=h.request(jobId(4));
      assert.equal(h.ctx.startJob(next).reason,'WORK_UNRESOLVED',status); assert.equal(h.state.calls.length,count,status);
    }
    const finished=harness(); finished.readyOutputs(); const original=finished.ctx.startJob(finished.request());
    assert.equal(finished.ctx.getJobStatus(original.id).status,'OUTPUTS_SAVED');
    const same=finished.request(jobId(5));
    assert.equal(finished.ctx.startJob(same).status,'RUNNING');
    const finishedOther=harness(); finishedOther.readyOutputs(); const completed=finishedOther.ctx.startJob(finishedOther.request());
    assert.equal(finishedOther.state.calls[0].options.headers['OpenAI-Project'],'proj_one');
    assert.equal(finishedOther.ctx.getJobStatus(completed.id).status,'OUTPUTS_SAVED');
    observe(finishedOther,'account1',0);
    assert.equal(finishedOther.ctx.eligibleAccount_().name,'account2');
    const cross=finishedOther.request(jobId(6));
    const callsBefore=finishedOther.state.calls.length, probesBefore=finishedOther.state.probes.length;
    const refusal=uiHarness();
    refusal.state.backendStart=(request) => finishedOther.ctx.startJob(request);
    refusal.state.requestId=cross.requestId;
    refusal.elements.get('source').value='manual';
    refusal.elements.get('file').value=cross.fileId;
    refusal.elements.get('separator').value=cross.delimiter;
    refusal.elements.get('question').value=cross.question;
    assert.equal(refusal.state.calls.length,0);
    refusal.elements.get('form').listeners.submit({preventDefault() {}});
    assert.deepEqual(JSON.parse(JSON.stringify(refusal.state.actualResponse)),
      {status:'REJECTED',submission:'NOT_SENT',reason:'WORK_UNRESOLVED'});
    const notice=refusal.elements.get('status').textContent;
    assert.match(notice,/^Новый запрос не отправлен\. Сервер не сообщил ни ID, ни статус прежнего задания\./);
    assert.doesNotMatch(notice,/выполняется|результат неизвестен|OUTPUTS_SAVED/);
    assert.ok(!notice.includes(completed.id));
    assert.equal(refusal.elements.get('recovery').value,'');
    assert.equal(refusal.elements.get('start').disabled,true);
    assert.equal(refusal.elements.get('new-job').disabled,false);
    assert.equal(finishedOther.state.calls.length,callsBefore);
    assert.equal(finishedOther.state.probes.length,probesBefore);
    refusal.elements.get('new-job').listeners.click();
    assert.equal(refusal.elements.get('start').disabled,false);
    assert.equal(refusal.state.calls.length,1);
    assert.match(refusal.elements.get('status').textContent,/Не повторяйте ту же работу/);
    assert.equal(finishedOther.state.calls.length,callsBefore);
    assert.equal(finishedOther.state.probes.length,probesBefore);
    const genuinelyNew=finishedOther.request(jobId(60)); genuinelyNew.question='Другая точная задача';
    assert.equal(finishedOther.ctx.startJob(genuinelyNew).status,'RUNNING');
    const incomplete=harness(); incomplete.readyOutputs(); const bad=incomplete.ctx.startJob(incomplete.request());
    const saved=incomplete.ctx.getJobStatus(bad.id); incomplete.state.outputs.delete(saved.outputs[0].url.split('/')[5]);
    const failed=incomplete.request(jobId(7)); assert.equal(incomplete.ctx.startJob(failed).reason,'WORK_UNRESOLVED');
    const legacy=uncertain(), legacyJob=JSON.parse(legacy.h.props.get('PP_JOB_'+legacy.original.id));
    delete legacyJob.replayVersion; legacy.h.props.set('PP_JOB_'+legacy.original.id,JSON.stringify(legacyJob));
    const different=legacy.h.request(jobId(8)); different.question='Новая работа';
    assert.equal(legacy.h.ctx.startJob(different).reason,'WORK_UNRESOLVED');
    const malformed=uncertain(), malformedJob=JSON.parse(malformed.h.props.get('PP_JOB_'+malformed.original.id));
    malformedJob.replayVersion='unrecognized'; malformed.h.props.set('PP_JOB_'+malformed.original.id,JSON.stringify(malformedJob));
    assert.equal(malformed.h.ctx.startJob(malformed.h.request(jobId(9))).reason,'RESERVATION_UNKNOWN');
    for (const field of ['sourceDigest','sourceVersion','delimiter','contextDigest']) {
      const {h,original}=uncertain(), bad=JSON.parse(h.props.get('PP_JOB_'+original.id));
      bad[field]='malformed'; h.props.set('PP_JOB_'+original.id,JSON.stringify(bad));
      const calls=h.state.calls.length, probes=h.state.probes.length;
      assert.throws(() => h.ctx.startJob(h.request(jobId(91))),/RESERVATION_UNKNOWN/,field);
      assert.equal(h.state.calls.length,calls,field); assert.equal(h.state.probes.length,probes,field);
    }
    const invalidRejected=uncertain(), rejectedJob=JSON.parse(invalidRejected.h.props.get('PP_JOB_'+invalidRejected.original.id));
    rejectedJob.status='REJECTED'; delete rejectedJob.replayVersion;
    invalidRejected.h.props.set('PP_JOB_'+invalidRejected.original.id,JSON.stringify(rejectedJob));
    assert.equal(invalidRejected.h.ctx.startJob(invalidRejected.h.request(jobId(92))).reason,'RESERVATION_UNKNOWN');
    const legacyFinished=harness(); legacyFinished.readyOutputs(); const first=legacyFinished.ctx.startJob(legacyFinished.request());
    assert.equal(legacyFinished.ctx.getJobStatus(first.id).status,'OUTPUTS_SAVED');
    const old=JSON.parse(legacyFinished.props.get('PP_JOB_'+first.id)); delete old.replayVersion;
    legacyFinished.props.set('PP_JOB_'+first.id,JSON.stringify(old)); observe(legacyFinished,'account1',0);
    assert.equal(legacyFinished.ctx.startJob(legacyFinished.request(jobId(10))).reason,'WORK_UNRESOLVED');
    const changed=legacyFinished.request(jobId(11));
    const text=Buffer.from(legacyFinished.state.csv).toString('utf8');
    legacyFinished.state.csv=Array.from(Buffer.from(text.replace(';100;',';101;'))); legacyFinished.state.version='9';
    assert.equal(legacyFinished.ctx.startJob(changed).status,'RUNNING');

    const partial=harness(); partial.readyOutputs(); partial.state.failCreateAfter=true;
    const started=partial.ctx.startJob(partial.request()), uncertainResult=partial.ctx.getJobStatus(started.id);
    assert.equal(uncertainResult.status,'UNKNOWN'); observe(partial,'account1',0);
    const attempts=partial.state.createAttempts, providerCalls=partial.state.calls.length;
    assert.equal(partial.ctx.startJob(partial.request(jobId(12))).reason,'WORK_UNRESOLVED');
    assert.equal(partial.state.createAttempts,attempts); assert.equal(partial.state.calls.length,providerCalls);

    const pending=harness(); let fail=true;
    pending.state.failSet=(name,value) => {
      if (fail && name.startsWith('PP_JOB_') && JSON.parse(value).status==='SUBMITTING') { fail=false; return 'before'; }
      return null;
    };
    assert.equal(pending.ctx.startJob(pending.request()).status,'UNKNOWN'); pending.state.failSet=null;
    observe(pending,'account1',0); const pendingRequest=pending.request(jobId(13)); pendingRequest.question='different';
    assert.equal(pending.ctx.startJob(pendingRequest).reason,'RESERVATION_UNKNOWN'); assert.equal(pending.state.calls.length,0);

    const race=harness(); race.state.mode='timeout'; let contested=false;
    race.state.onSet=(name) => {
      if (!contested && name.startsWith('PP_JOB_')) {
        contested=true; assert.equal(race.ctx.startJob(race.request(jobId(14))).status,'ADMISSION_BUSY');
      }
    };
    assert.equal(race.ctx.startJob(race.request()).status,'UNKNOWN'); race.state.onSet=null;
    observe(race,'account1',0);
    assert.equal(race.ctx.startJob(race.request(jobId(14))).reason,'WORK_UNRESOLVED');
    race.state.principal='stranger@example.test'; const probes=race.state.probes.length;
    assert.throws(() => race.ctx.startJob(race.request(jobId(15))),/UNAUTHORIZED/);
    assert.equal(race.state.probes.length,probes);
  },
  historical_owner() {
    for (const mode of ['timeout','event_timeout']) {
      const h=harness(); h.state.mode=mode;
      const original=h.ctx.startJob(h.request()); assert.equal(original.status,'UNKNOWN',mode);
      const key='PP_JOB_'+original.id, seeded=JSON.parse(h.props.get(key));
      assert.equal(seeded.reservation.account,'account1'); assert.equal(seeded.reservation.amountCents,25);
      if (mode==='event_timeout') assert.ok(seeded.sessionId);
      // Create the legacy fixture with its former principal; the application must not migrate it.
      seeded.principal='other@example.test'; h.props.set(key,JSON.stringify(seeded));
      const originalRecord=h.props.get(key), exposureKey=[...h.props.keys()].find((v) => v.startsWith('PP_EXPOSURE_'));
      const originalExposure=h.props.get(exposureKey);
      h.state.principal='other@example.test';
      assert.throws(() => h.ctx.startJob(h.request(jobId(40))),/UNAUTHORIZED/);
      assert.throws(() => h.ctx.getJobStatus(original.id),/UNAUTHORIZED/);
      assert.throws(() => h.ctx.getJobResult(original.id),/UNAUTHORIZED/);
      h.state.principal='owner@example.test';
      assert.throws(() => h.ctx.getJobStatus(original.id),/JOB_NOT_FOUND/);
      assert.throws(() => h.ctx.getJobResult(original.id),/JOB_NOT_FOUND/);
      assert.throws(() => h.ctx.startJob(h.request(original.id)),/REQUEST_CONFLICT/);
      observe(h,'account1',0); assert.equal(h.ctx.eligibleAccount_().name,'account2'); h.state.mode='ok';
      for (const [index,variant] of ['unchanged','version','file','context','all'].entries()) {
        h.state.version='8'; const pack=JSON.parse(h.props.get('PP_CONTEXT_PACK')); pack.version='v1';
        h.props.set('PP_CONTEXT_PACK',JSON.stringify(pack));
        const next=h.request(jobId(50+index));
        if (variant==='version' || variant==='all') h.state.version='9';
        if (variant==='file' || variant==='all') next.fileId='input_2';
        if (variant==='context' || variant==='all') {
          const changed=JSON.parse(h.props.get('PP_CONTEXT_PACK')); changed.version='v2';
          h.props.set('PP_CONTEXT_PACK',JSON.stringify(changed));
        }
        const calls=h.state.calls.length, probes=h.state.probes.length;
        assert.equal(h.ctx.startJob(next).reason,'WORK_UNRESOLVED',mode+' '+variant);
        assert.equal(h.state.calls.length,calls,variant); assert.equal(h.state.probes.length,probes,variant);
        assert.equal(h.props.get(key),originalRecord,variant); assert.equal(h.props.get(exposureKey),originalExposure,variant);
      }
    }
    const terminal=harness(); terminal.state.mode='missing_budget';
    const stopped=terminal.ctx.startJob(terminal.request()); assert.equal(stopped.status,'STOPPED');
    const key='PP_JOB_'+stopped.id, historical=JSON.parse(terminal.props.get(key));
    historical.principal='other@example.test'; terminal.props.set(key,JSON.stringify(historical));
    laterObservation(terminal,stopped);
    const ticket=terminal.ctx.getReconciliationSetup(stopped.id);
    assert.equal(terminal.ctx.recordReconciliation({ticket:ticket.ticket,jobId:stopped.id,
      reference:'historic_receipt',finalChargeDecimal:'0.25',hostedStopped:true,finalChargeIncluded:true,
      evidenceConfirmed:true,upperBoundConfirmed:true,completeCostsConfirmed:true,closedAtOrBeforeBalance:true}).state,'MANUAL_AS_OF');
    assert.equal(JSON.parse(terminal.props.get(key)).principal,'other@example.test');
    assert.throws(() => terminal.ctx.getJobStatus(stopped.id),/JOB_NOT_FOUND/);
  },
  reconciliation_chronology() {
    const h=harness(); observe(h,'account1',30); const initial=JSON.parse(h.props.get('PP_ACCOUNT_OBSERVATION_account1')).checkedAt;
    h.state.now+=1000; h.state.mode='missing_budget'; const job=h.ctx.startJob(h.request());
    assert.equal(job.status,'STOPPED'); let stored=JSON.parse(h.props.get('PP_JOB_'+job.id));
    assert.equal(stored.terminal[0],h.state.now); assert.equal(stored.terminal[1],job.sessionId);
    assert.ok(initial<stored.terminal[0]); const key=[...h.props.keys()].find((name) => name.startsWith('PP_EXPOSURE_'));
    assert.throws(() => h.ctx.getReconciliationSetup(job.id),/RECONCILIATION_UNAVAILABLE/);
    assert.equal(JSON.parse(h.props.get(key)).committedCents,25);
    observe(h,'account1',30);
    assert.equal(JSON.parse(h.props.get('PP_ACCOUNT_OBSERVATION_account1')).checkedAt,stored.terminal[0]);
    assert.throws(() => h.ctx.getReconciliationSetup(job.id),/RECONCILIATION_UNAVAILABLE/);
    h.state.now+=1; observe(h,'account1',30); const setup=h.ctx.getReconciliationSetup(job.id);
    const payload={ticket:setup.ticket,jobId:job.id,reference:'chronology_receipt',finalChargeDecimal:'0',
      hostedStopped:true,finalChargeIncluded:true,evidenceConfirmed:true,upperBoundConfirmed:true,
      completeCostsConfirmed:true,closedAtOrBeforeBalance:true};
    assert.throws(() => h.ctx.recordReconciliation({...payload,closedAtOrBeforeBalance:false}),/INVALID_REQUEST/);
    const calls=h.state.calls.length;
    assert.equal(h.ctx.recordReconciliation(payload).state,'MANUAL_AS_OF');
    assert.equal(JSON.parse(h.props.get(key)).committedCents,0); assert.equal(h.state.calls.length,calls);
    stored=JSON.parse(h.props.get('PP_JOB_'+job.id));
    assert.ok(stored.reconciliation.balanceCheckedAt>stored.terminal[0]);
    const damaged=JSON.parse(JSON.stringify(stored)); damaged.terminal[1]='different_session';
    h.props.set('PP_JOB_'+job.id,JSON.stringify(damaged));
    assert.equal(h.ctx.getJobStatus(job.id).reservationState,'UNKNOWN_HELD');
    assert.throws(() => h.ctx.getCreditCycleSetup('account1'),/RESERVATION_UNKNOWN/);

    for (const variant of ['missing','wrong_session','wrong_status','future','before_session']) {
      const t=harness(); t.state.mode='missing_budget'; const stopped=t.ctx.startJob(t.request());
      t.state.now+=1; observe(t,'account1',1000); const value=JSON.parse(t.props.get('PP_JOB_'+stopped.id));
      if (variant==='missing') delete value.terminal;
      if (variant==='wrong_session') value.terminal[1]='other';
      if (variant==='wrong_status') value.terminal[2]='OUTPUTS_SAVED';
      if (variant==='future') value.terminal[0]=t.state.now+1;
      if (variant==='before_session') value.terminal[0]=value.sessionCreatedAt-1;
      t.props.set('PP_JOB_'+stopped.id,JSON.stringify(value));
      assert.throws(() => t.ctx.getReconciliationSetup(stopped.id),/RECONCILIATION_UNAVAILABLE/,variant);
      const exposure=[...t.props.keys()].find((name) => name.startsWith('PP_EXPOSURE_'));
      assert.equal(JSON.parse(t.props.get(exposure)).committedCents,25,variant);
    }
    for (const boundary of ['before','after']) {
      const t=harness(); t.state.mode='missing_budget'; let fired=false;
      t.state.failSet=(name,value) => {
        if (!fired && name.startsWith('PP_JOB_') && JSON.parse(value).status==='STOPPED') { fired=true; return boundary; }
        return null;
      };
      const uncertain=t.ctx.startJob(t.request()); t.state.failSet=null;
      assert.ok(fired); assert.equal(uncertain.status,boundary==='before'?'UNKNOWN':'STOPPED');
      t.state.now+=1; observe(t,'account1',1000);
      if (boundary==='before') assert.throws(() => t.ctx.getReconciliationSetup(uncertain.id),/RECONCILIATION_UNAVAILABLE/);
      else assert.equal(t.ctx.getReconciliationSetup(uncertain.id).sessionId,uncertain.sessionId);
      const createCount=t.state.calls.filter((call) => call.url==='https://api.openai.com/v1/agents/sessions').length;
      const eventCount=t.state.calls.filter((call) => call.url.endsWith('/events')).length;
      t.ctx.getJobStatus(uncertain.id);
      assert.equal(t.state.calls.filter((call) => call.url==='https://api.openai.com/v1/agents/sessions').length,createCount);
      assert.equal(t.state.calls.filter((call) => call.url.endsWith('/events')).length,eventCount);
    }
    for (const boundary of ['before','after']) {
      const t=harness(); t.readyOutputs(); const started=t.ctx.startJob(t.request()); let fired=false;
      t.state.failSet=(name,value) => {
        if (!fired && name.startsWith('PP_JOB_') && JSON.parse(value).status==='OUTPUTS_SAVED') { fired=true; return boundary; }
        return null;
      };
      const result=t.ctx.getJobStatus(started.id); t.state.failSet=null;
      assert.ok(fired); assert.equal(result.status,'OUTPUTS_SAVED');
      const persisted=JSON.parse(t.props.get('PP_JOB_'+started.id));
      assert.equal(persisted.terminal[1],persisted.sessionId); assert.equal(persisted.terminal[2],'OUTPUTS_SAVED');
      assert.throws(() => t.ctx.getReconciliationSetup(started.id),/RECONCILIATION_UNAVAILABLE/);
      const writes=t.state.createAttempts; t.ctx.getJobStatus(started.id); assert.equal(t.state.createAttempts,writes);
    }
    const clock=harness(); clock.state.mode='missing_budget'; const done=clock.ctx.startJob(clock.request());
    clock.state.now-=1;
    assert.throws(() => clock.ctx.getReconciliationSetup(done.id),/BILLING_VERIFICATION_UNAVAILABLE|RECONCILIATION_UNAVAILABLE/);
  },
  probes() {
    for (const mode of ['sessions401','sessions403','sessions404','sessions_timeout','sessions_malformed',
      'sessions_mismatch','model401','model403','model404','model_timeout','model_malformed','model_mismatch']) {
      const h=harness(); h.state.probeMode=mode;
      const result=h.ctx.startJob(h.request());
      assert.equal(result.reason,'ACCESS_UNVERIFIED',mode); assert.equal(result.submission,'NOT_SENT',mode);
      assert.equal(h.state.calls.length,0,mode); assert.equal(h.props.has('PP_ADMISSION_STATE'),false,mode);
    }
    const h=harness(); h.state.onProbe=(which) => { if (which==='model') h.props.set('PP_ACCOUNT1_KEY','synthetic-changed'); };
    const rejected=h.ctx.startJob(h.request()); assert.equal(rejected.reason,'BILLING_VERIFICATION_UNAVAILABLE');
    assert.equal(h.state.calls.length,0);
    const success=harness(); assert.equal(success.ctx.startJob(success.request()).status,'RUNNING');
    assert.equal(success.state.timeline[0].method,'get'); assert.match(success.state.timeline[0].url,/metadata%5Bpulseplate_job_id%5D=/);
    assert.equal(success.state.timeline[1].url,'https://api.openai.com/v1/models/gpt-6.1-terra');
    assert.equal(success.state.timeline[2].url,'https://api.openai.com/v1/agents/sessions');
    assert.equal(success.state.timeline[2].method,'post');
    for (const probe of success.state.probes) {
      assert.equal(probe.options.headers['OpenAI-Organization'],'org_one');
      assert.equal(probe.options.headers['OpenAI-Project'],'proj_one');
      assert.equal(probe.options.headers.Authorization,'Bearer synthetic-credential-one');
      assert.equal(probe.options.followRedirects,false);
    }
    const disabled=harness(); disabled.props.set('PP_ENABLED','false'); disabled.ctx.startJob(disabled.request());
    assert.equal(disabled.state.probes.length,0);
  },
  safe_publication() {
    const cases=[
      JSON.stringify({summary:'а'.repeat(4200),sources:[]}),
      JSON.stringify({summary:'😀'.repeat(2400),sources:[]}),
      JSON.stringify({summary:'\\"\n'.repeat(2500),sources:[]}),
      JSON.stringify({summary:'непроверено',sources:Array.from({length:40},(_,i) => ({title:'x'.repeat(300),url:'https://fdc.nal.usda.gov/'+i+'x'.repeat(1900)}))}),
      JSON.stringify({summary:'Принимайте ибупрофен по 300 мг ежедневно после тренировки.',sources:[]}),
      JSON.stringify({summary:'<img src=x onerror=alert(1)>',sources:[]}),
      JSON.stringify({version:1,rowCount:1,blankSourceFlags:0,facts:[{kind:'zero',field:'У / 100 г',count:1}],sourceIds:['USDA']})
    ];
    for (const [index, text] of cases.entries()) {
      const h=harness(); h.readyOutputs(); h.state.binary.art_4=Buffer.from(text); h.state.artifacts[3].size_bytes=h.state.binary.art_4.length;
      h.state.binary.art_1=Buffer.from('unsafe model pdf'); h.state.binary.art_2=Buffer.from('unsafe model image');
      const started=h.ctx.startJob(h.request()); const result=h.ctx.getJobStatus(started.id);
      assert.equal(result.status,'OUTPUTS_SAVED',String(index)); assert.equal(result.findings.answerStatus,'PARTIAL');
      assert.equal(result.findings.proposalStatus,'PROPOSAL_REJECTED');
      assert.ok(!JSON.stringify(result).includes('ибупрофен') && !JSON.stringify(result).includes('onerror'));
      assert.ok(!h.state.reports[0].includes('ибупрофен') && !h.state.reports[0].includes('onerror'));
      const pdf=[...h.state.outputs.values()].find((item) => item.name.endsWith('-report.pdf'));
      const png=[...h.state.outputs.values()].find((item) => item.name.endsWith('-chart.png'));
      assert.deepEqual(Buffer.from(pdf.bytes.map((n) => n & 255)),PDF_FIXTURE);
      assert.deepEqual(Buffer.from(png.bytes.map((n) => n & 255)),PNG_FIXTURE);
      assert.ok(Buffer.byteLength(h.props.get('PP_JOB_'+started.id)) < 8000);
    }
    for (const length of [131072,131073]) {
      const h=harness(); h.readyOutputs();
      const prefix='{"summary":"', suffix='"}';
      h.state.binary.art_4=Buffer.from(prefix+'a'.repeat(length-prefix.length-suffix.length)+suffix);
      h.state.artifacts[3].size_bytes=h.state.binary.art_4.length;
      const job=h.ctx.startJob(h.request()); const result=h.ctx.getJobStatus(job.id);
      assert.equal(result.status,'OUTPUTS_SAVED'); assert.equal(result.findings.proposalStatus,'PROPOSAL_REJECTED');
      assert.equal(h.state.calls.some((call) => call.url.endsWith('/artifacts/art_4/content')),length===131072);
    }
    const capacity=harness();
    const oversizedActor='a'.repeat(1500)+'@example.test';
    capacity.props.set('PP_ALLOWED_USERS',JSON.stringify([oversizedActor]));
    capacity.props.set('PP_OWNER_EMAIL',oversizedActor); capacity.state.principal=oversizedActor;
    assert.throws(() => capacity.ctx.startJob(capacity.request()),/NOT_CONFIGURED/);
    assert.equal(capacity.state.probes.length,0); assert.equal(capacity.state.calls.length,0);
    for (const mode of ['throw','bad_pdf','pdf_mime','bad_png','corrupt_png','png_mime']) {
      const h=harness(); h.readyOutputs(); h.state.conversionMode=mode;
      const job=h.ctx.startJob(h.request()); assert.equal(h.ctx.getJobStatus(job.id).status,'WAITING_CONVERSION',mode);
      assert.equal(h.state.createAttempts,0,mode); const creates=h.state.calls.filter((call) => call.url==='https://api.openai.com/v1/agents/sessions').length;
      const events=h.state.calls.filter((call) => call.url.endsWith('/events')).length;
      h.state.conversionMode=null; assert.equal(h.ctx.getJobStatus(job.id).status,'OUTPUTS_SAVED',mode);
      assert.equal(h.state.calls.filter((call) => call.url==='https://api.openai.com/v1/agents/sessions').length,creates);
      assert.equal(h.state.calls.filter((call) => call.url.endsWith('/events')).length,events);
    }
    const sourceText=harness();
    sourceText.state.csv=Array.from(Buffer.from(sourceText.originalCsv().replace('Овсянка; цельная','<img src=x onerror=alert(1)>')));
    sourceText.readyOutputs(); const sourceJob=sourceText.ctx.startJob(sourceText.request());
    assert.equal(sourceText.ctx.getJobStatus(sourceJob.id).status,'OUTPUTS_SAVED');
    assert.ok(!sourceText.state.reports[0].includes('<img src=x onerror=alert(1)>'));
    assert.ok(sourceText.state.reports[0].includes('&lt;img src=x onerror=alert(1)&gt;'));
  },
  context_recovery() {
    const h=harness(); h.ctx.readSpaceReference_=h.space; const setup=h.ctx.getContextSetup();
    h.ctx.recordContextObservation({confirmed:true,snapshotSha256:setup.snapshotSha256});
    h.readyOutputs(); const job=h.ctx.startJob(h.request()); h.state.now+=1800001;
    const calls=h.state.calls.filter((call) => call.url.endsWith('/events')).length;
    let waiting=h.ctx.getJobStatus(job.id); assert.equal(waiting.status,'WAITING_CONTEXT');
    assert.equal(waiting.reason,'CONTEXT_CONFIRMATION_REQUIRED'); assert.equal(waiting.turnId,'turn_1');
    assert.equal(waiting.sessionId,job.sessionId); assert.equal(h.state.created.length,0);
    h.ctx.recordContextObservation({confirmed:true,snapshotSha256:setup.snapshotSha256});
    assert.equal(h.ctx.getJobStatus(job.id).status,'OUTPUTS_SAVED');
    assert.equal(h.state.calls.filter((call) => call.url.endsWith('/events')).length,calls);
    assert.equal(h.state.calls.filter((call) => call.url==='https://api.openai.com/v1/agents/sessions').length,1);

    const source=harness(); source.readyOutputs(); const one=source.ctx.startJob(source.request());
    source.state.csvUnavailable=true; assert.equal(source.ctx.getJobStatus(one.id).status,'WAITING_SOURCE');
    source.state.csvUnavailable=false; assert.equal(source.ctx.getJobStatus(one.id).status,'OUTPUTS_SAVED');
    assert.equal(source.state.calls.filter((call) => call.url.endsWith('/events')).length,1);
    const unavailable=harness(); unavailable.readyOutputs(); const two=unavailable.ctx.startJob(unavailable.request());
    unavailable.state.oracleUnavailable=true; assert.equal(unavailable.ctx.getJobStatus(two.id).status,'WAITING_CONTEXT');
    unavailable.state.oracleUnavailable=false; assert.equal(unavailable.ctx.getJobStatus(two.id).status,'OUTPUTS_SAVED');
    assert.equal(unavailable.state.calls.filter((call) => call.url.endsWith('/events')).length,1);
    const changed=harness(); changed.readyOutputs(); const three=changed.ctx.startJob(changed.request());
    changed.state.oracleVersion='8'; const stopped=changed.ctx.getJobStatus(three.id);
    assert.equal(stopped.status,'STOPPED'); assert.equal(stopped.reason,'CONTEXT_CHANGED');
    assert.equal(changed.state.created.length,0); assert.equal(changed.state.calls.filter((call) => call.url.endsWith('/events')).length,1);
    for (const field of ['context','source']) {
      const t=harness(); t.readyOutputs(); const started=t.ctx.startJob(t.request());
      t.state.onChart=() => { if (field==='context') t.state.oracleVersion='8'; else t.state.version='9'; t.state.onChart=null; };
      const after=t.ctx.getJobStatus(started.id); assert.equal(after.status,'STOPPED',field);
      assert.equal(t.state.createAttempts,0,field); assert.equal(t.state.calls.filter((call) => call.url.endsWith('/events')).length,1);
    }
  },
  leases() {
    const h=harness(); h.readyOutputs(); const job=h.ctx.startJob(h.request());
    const a=h.ctx.claimCollection_(job.id,'owner@example.test'); assert.ok(a);
    assert.equal(h.ctx.getJobStatus(job.id).status,'COLLECTING');
    h.state.now+=60001; const completed=h.ctx.getJobStatus(job.id); assert.equal(completed.status,'OUTPUTS_SAVED');
    assert.equal(h.state.createAttempts,3);
    assert.throws(() => h.ctx.publishFile_(job.id,'owner@example.test',a.token,{name:'report.pdf',mime:'application/pdf',bytes:Array.from(PDF_FIXTURE)},'turn_1',{}),/CLAIM_LOST/);
    assert.equal(h.state.createAttempts,3);
    for (const failure of ['marker_after','wrong_folder','wrong_parent','create_before','create_after','readback','receipt_before','receipt_after']) {
      const t=harness(); t.readyOutputs(); const started=t.ctx.startJob(t.request()); let fired=false;
      if (failure==='create_before') t.state.mode='drive_unknown';
      if (failure==='create_after') t.state.failCreateAfter=true;
      if (failure==='readback') t.state.noReadback=true;
      if (failure==='wrong_folder') t.state.wrongFolder=true;
      if (failure==='wrong_parent') t.state.wrongParent=true;
      t.state.failSet=(key,value) => {
        if (fired || !key.startsWith('PP_JOB_')) return null;
        const valueObj=JSON.parse(value);
        if (failure==='marker_after' && valueObj.status==='PUBLISHING' && valueObj.pendingPath==='report.pdf' && valueObj.outputs.length===0) {
          fired=true; return 'after';
        }
        if (failure.startsWith('receipt_') && valueObj.status==='PUBLISHING' && !valueObj.pendingPath && valueObj.outputs.length===1) {
          fired=true; return failure.endsWith('before')?'before':'after';
        }
        return null;
      };
      const result=t.ctx.getJobStatus(started.id); t.state.failSet=null;
      assert.equal(result.status,'UNKNOWN',failure); const attempts=t.state.createAttempts;
      t.state.now+=120000; t.ctx.getJobStatus(started.id);
      assert.equal(t.state.createAttempts,attempts,failure); assert.ok(attempts<=1,failure);
    }
    const intent=harness(); intent.state.mode='event_timeout'; const stopped=intent.ctx.startJob(intent.request());
    intent.ctx.updateJob_(stopped.id,'owner@example.test',(jobValue) => {
      jobValue.status='MESSAGE_INTENT'; jobValue.messageIntentAt=intent.state.now-360001;
    });
    intent.state.mode='ok'; intent.readyOutputs(stopped.sessionId);
    const events=intent.state.calls.filter((call) => call.url.endsWith('/events')).length;
    assert.equal(intent.ctx.getJobStatus(stopped.id).status,'OUTPUTS_SAVED');
    assert.equal(intent.state.calls.filter((call) => call.url.endsWith('/events')).length,events);
    for (const boundary of ['before','after']) {
      const t=harness(); let fired=false;
      t.state.failSet=(key,value) => {
        if (!fired && key.startsWith('PP_JOB_') && JSON.parse(value).status==='MESSAGE_INTENT') { fired=true; return boundary; }
        return null;
      };
      const unknown=t.ctx.startJob(t.request()); t.state.failSet=null;
      assert.equal(unknown.status,'UNKNOWN',boundary); assert.ok(unknown.sessionId,boundary);
      assert.equal(t.state.calls.filter((call) => call.url.endsWith('/events')).length,0,boundary);
      const creates=t.state.calls.filter((call) => call.url==='https://api.openai.com/v1/agents/sessions').length;
      t.ctx.getJobStatus(unknown.id);
      assert.equal(t.state.calls.filter((call) => call.url.endsWith('/events')).length,0,boundary);
      assert.equal(t.state.calls.filter((call) => call.url==='https://api.openai.com/v1/agents/sessions').length,creates,boundary);
    }
    const empty=harness(); empty.state.mode='missing_budget'; const emptyJob=empty.ctx.startJob(empty.request());
    empty.ctx.updateJob_(emptyJob.id,'owner@example.test',(value) => { value.status='SESSION_CREATED'; value.sessionCreatedAt=empty.state.now; });
    assert.equal(empty.ctx.getJobStatus(emptyJob.id).status,'SESSION_CREATED'); empty.state.now+=360001;
    const noMessage=empty.ctx.getJobStatus(emptyJob.id); assert.equal(noMessage.status,'STOPPED');
    assert.equal(noMessage.reason,'MESSAGE_NOT_SENT'); assert.equal(empty.state.calls.filter((call) => call.url.endsWith('/events')).length,0);
  },
  format_observation() {
    assert.equal(INVALID_PDF.length,250); assert.equal(INVALID_PNG.length,62);
    for (const mode of ['invalid_xref','invalid_zlib','counterexamples']) {
      const h=harness(); h.readyOutputs(); h.state.conversionMode=mode;
      assert.equal(h.ctx.pdfStructure_(Array.from(INVALID_PDF)),true);
      assert.equal(h.ctx.pngStructure_(Array.from(INVALID_PNG)),true);
      const job=h.ctx.startJob(h.request()), result=h.ctx.getJobStatus(job.id);
      assert.equal(result.status,'OUTPUTS_SAVED',mode); assert.notEqual(result.status,'COMPLETE');
      assert.equal(result.formatValidity.pdf,'UNKNOWN'); assert.equal(result.formatValidity.png,'UNKNOWN');
      assert.equal(result.integrity,'OBSERVED_MATCH'); assert.equal(result.outputObservation.state,'UNKNOWN');
      assert.equal(result.findings.answerStatus,'PARTIAL'); assert.equal(result.findings.sourceVerification,'unknown');
      assert.equal(result.findings.humanReview,'pending'); assert.equal(result.outputs.length,3);
    }
    for (const order of ['accounting_first','opened_first']) {
      const h=harness(); h.readyOutputs(); const start=h.ctx.startJob(h.request());
      const saved=h.ctx.getJobStatus(start.id); assert.equal(saved.status,'OUTPUTS_SAVED');
      const terminalBefore=JSON.stringify(JSON.parse(h.props.get('PP_JOB_'+saved.id)).terminal);
      const key=[...h.props.keys()].find((name) => name.startsWith('PP_EXPOSURE_'));
      if (order==='accounting_first') reconcile(h,saved,'receipt_output',5);
      const priorCommit=JSON.parse(h.props.get(key)).committedCents;
      const setup=h.ctx.getOutputObservationSetup(saved.id);
      assert.equal(setup.jobId,saved.id); assert.ok(setup.pdfId && setup.pngId);
      const request={ticket:setup.ticket,jobId:saved.id,pdfId:setup.pdfId,pngId:setup.pngId,pdfOpened:true,pngOpened:true};
      h.state.principal='other@example.test';
      assert.throws(() => h.ctx.recordOutputObservation(request),/UNAUTHORIZED/);
      assert.throws(() => h.ctx.getOutputObservationSetup(saved.id),/UNAUTHORIZED/);
      h.state.principal='owner@example.test';
      assert.throws(() => h.ctx.recordOutputObservation({...request,pdfId:'other_id'}),/OUTPUT_OBSERVATION_UNAVAILABLE/);
      assert.throws(() => h.ctx.recordOutputObservation({...request,pngId:'other_id'}),/OUTPUT_OBSERVATION_UNAVAILABLE/);
      assert.throws(() => h.ctx.recordOutputObservation({...request,jobId:jobId(999)}),/OUTPUT_OBSERVATION_UNAVAILABLE/);
      assert.throws(() => h.ctx.recordOutputObservation({...request,pdfOpened:false}),/INVALID_REQUEST/);
      assert.equal(h.ctx.recordOutputObservation(request).state,'OWNER_REPORTED_OPENED_AS_OF');
      assert.equal(JSON.stringify(JSON.parse(h.props.get('PP_JOB_'+saved.id)).terminal),terminalBefore);
      let current=h.ctx.getJobResult(saved.id);
      assert.equal(current.status,'OUTPUTS_SAVED'); assert.equal(current.outputObservation.state,'OWNER_REPORTED_OPENED_AS_OF');
      assert.equal(current.formatValidity.pdf,'UNKNOWN'); assert.equal(current.formatValidity.png,'UNKNOWN');
      assert.equal(JSON.parse(h.props.get(key)).committedCents,priorCommit);
      if (order==='opened_first') {
        assert.equal(current.reservationState,'HELD_UNRECONCILED');
        reconcile(h,saved,'receipt_after_open',5); current=h.ctx.getJobStatus(saved.id);
      }
      assert.equal(current.reservationState,'OWNER_RECONCILED_AS_OF');
      assert.equal(current.outputObservation.state,'OWNER_REPORTED_OPENED_AS_OF');
      assert.equal(JSON.parse(h.props.get(key)).committedCents,5);
      const old=h.state.outputs.get(setup.pdfId).bytes.slice(); h.state.outputs.get(setup.pdfId).bytes=[1,2,3];
      current=h.ctx.getJobStatus(saved.id); assert.equal(current.integrity,'CHANGED');
      assert.equal(current.outputObservation.state,'UNKNOWN'); assert.equal(current.reservationState,'OWNER_RECONCILED_AS_OF');
      h.state.outputs.get(setup.pdfId).bytes=old;
      h.state.now+=1800001; current=h.ctx.getJobStatus(saved.id);
      assert.equal(current.outputObservation.state,'EXPIRED'); assert.equal(current.formatValidity.pdf,'UNKNOWN');
    }
    const changed=harness(); changed.readyOutputs(); const start=changed.ctx.startJob(changed.request());
    const saved=changed.ctx.getJobStatus(start.id), setup=changed.ctx.getOutputObservationSetup(saved.id);
    const request={ticket:setup.ticket,jobId:saved.id,pdfId:setup.pdfId,pngId:setup.pngId,pdfOpened:true,pngOpened:true};
    changed.state.outputs.get(setup.pngId).bytes=[1,2,3];
    assert.throws(() => changed.ctx.recordOutputObservation(request),/OUTPUT_OBSERVATION_UNAVAILABLE/);
    assert.equal(changed.ctx.getJobStatus(saved.id).integrity,'CHANGED');
    assert.equal(changed.ctx.getJobStatus(saved.id).outputObservation.state,'UNKNOWN');
    for (const mode of ['wrong_parent','wrong_id','wrong_mime','readback_missing']) {
      const h=harness(); h.readyOutputs(); const started=h.ctx.startJob(h.request());
      const done=h.ctx.getJobStatus(started.id);
      if (mode==='wrong_parent') h.state.wrongParent=true;
      if (mode==='wrong_id') h.state.wrongId=true;
      if (mode==='wrong_mime') h.state.outputs.get(done.outputs[0].url.split('/')[5]).mime='text/plain';
      if (mode==='readback_missing') h.state.outputs.delete(done.outputs[0].url.split('/')[5]);
      const after=h.ctx.getJobStatus(done.id);
      assert.ok(['CHANGED','UNKNOWN'].includes(after.integrity),mode);
      assert.equal(after.outputObservation.state,'UNKNOWN');
      assert.throws(() => h.ctx.getOutputObservationSetup(done.id),/OUTPUT_OBSERVATION_UNAVAILABLE/);
    }
    for (const field of ['signer','jobId','pdfId','pngId','bindingDigest','checkedAt','expiresAt']) {
      const t=harness(); t.readyOutputs(); const started=t.ctx.startJob(t.request());
      const saved=t.ctx.getJobStatus(started.id), ticket=t.ctx.getOutputObservationSetup(saved.id);
      t.ctx.recordOutputObservation({ticket:ticket.ticket,jobId:saved.id,pdfId:ticket.pdfId,pngId:ticket.pngId,
        pdfOpened:true,pngOpened:true});
      const stored=JSON.parse(t.props.get('PP_JOB_'+saved.id));
      stored.outputObservation[field] = ['checkedAt','expiresAt'].includes(field) ? -1 : 'tampered';
      t.props.set('PP_JOB_'+saved.id,JSON.stringify(stored));
      const after=t.ctx.getJobStatus(saved.id);
      assert.equal(after.outputObservation.state,'UNKNOWN',field); assert.equal(after.formatValidity.pdf,'UNKNOWN');
      assert.equal(after.reservationState,'HELD_UNRECONCILED');
    }
    const stale=harness(); stale.readyOutputs(); const staleStart=stale.ctx.startJob(stale.request());
    const staleJob=stale.ctx.getJobStatus(staleStart.id), oldTicket=stale.ctx.getOutputObservationSetup(staleJob.id);
    stale.state.now+=300001;
    assert.throws(() => stale.ctx.recordOutputObservation({ticket:oldTicket.ticket,jobId:staleJob.id,
      pdfId:oldTicket.pdfId,pngId:oldTicket.pngId,pdfOpened:true,pngOpened:true}),/OUTPUT_OBSERVATION_UNAVAILABLE/);
    stale.props.delete('PP_OUTPUT_OBSERVATION_TICKET');
    assert.throws(() => stale.ctx.recordOutputObservation({ticket:oldTicket.ticket,jobId:staleJob.id,
      pdfId:oldTicket.pdfId,pngId:oldTicket.pngId,pdfOpened:true,pngOpened:true}),/OUTPUT_OBSERVATION_UNAVAILABLE/);
    for (const boundary of ['before','after']) {
      const t=harness(); t.readyOutputs(); const start=t.ctx.startJob(t.request());
      const saved=t.ctx.getJobStatus(start.id), ticket=t.ctx.getOutputObservationSetup(saved.id);
      const key=[...t.props.keys()].find((name) => name.startsWith('PP_EXPOSURE_'));
      const committed=JSON.parse(t.props.get(key)).committedCents; let fired=false;
      t.state.failSet=(name,value) => {
        if (!fired && name==='PP_JOB_'+saved.id && JSON.parse(value).outputObservation) { fired=true; return boundary; }
        return null;
      };
      assert.throws(() => t.ctx.recordOutputObservation({ticket:ticket.ticket,jobId:saved.id,
        pdfId:ticket.pdfId,pngId:ticket.pngId,pdfOpened:true,pngOpened:true}),/OPERATION_FAILED/);
      t.state.failSet=null; assert.ok(fired,boundary);
      const after=t.ctx.getJobStatus(saved.id);
      assert.equal(after.outputObservation.state,boundary==='after'?'OWNER_REPORTED_OPENED_AS_OF':'UNKNOWN');
      assert.equal(after.formatValidity.pdf,'UNKNOWN'); assert.equal(after.reservationState,'HELD_UNRECONCILED');
      assert.equal(JSON.parse(t.props.get(key)).committedCents,committed);
    }
    const partial=harness(); partial.readyOutputs(); partial.state.failCreateAfter=true;
    const initial=partial.ctx.startJob(partial.request()), failed=partial.ctx.getJobStatus(initial.id);
    assert.equal(failed.status,'UNKNOWN'); const attempts=partial.state.createAttempts;
    assert.throws(() => partial.ctx.getOutputObservationSetup(failed.id),/OUTPUT_OBSERVATION_UNAVAILABLE/);
    partial.ctx.getJobStatus(failed.id); assert.equal(partial.state.createAttempts,attempts);

    const collaborator=harness(); collaborator.readyOutputs();
    const theirJob=collaborator.ctx.startJob(collaborator.request());
    const theirResult=collaborator.ctx.getJobStatus(theirJob.id);
    assert.equal(theirResult.status,'OUTPUTS_SAVED'); assert.equal(theirResult.outputs.length,3);
    // Seed an already-saved historical record under the former principal; runtime never relabels it.
    const historical=JSON.parse(collaborator.props.get('PP_JOB_'+theirJob.id));
    historical.principal='other@example.test'; collaborator.props.set('PP_JOB_'+theirJob.id,JSON.stringify(historical));
    assert.throws(() => collaborator.ctx.getJobResult(theirJob.id),/JOB_NOT_FOUND/);
    const ownerTicket=collaborator.ctx.getOutputObservationSetup(theirJob.id);
    assert.equal(collaborator.ctx.recordOutputObservation({ticket:ownerTicket.ticket,jobId:theirJob.id,
      pdfId:ownerTicket.pdfId,pngId:ownerTicket.pngId,pdfOpened:true,pngOpened:true}).state,'OWNER_REPORTED_OPENED_AS_OF');
    assert.equal(JSON.parse(collaborator.props.get('PP_JOB_'+theirJob.id)).principal,'other@example.test');
    collaborator.state.principal='other@example.test';
    assert.throws(() => collaborator.ctx.getJobResult(theirJob.id),/UNAUTHORIZED/);

    const legacy=harness(); legacy.readyOutputs(); const legacyStart=legacy.ctx.startJob(legacy.request());
    const legacySaved=legacy.ctx.getJobStatus(legacyStart.id);
    legacy.ctx.updateJob_(legacySaved.id,'owner@example.test',(jobValue) => { jobValue.status='COMPLETE'; delete jobValue.terminal; });
    legacy.state.now+=1; observe(legacy,'account1',1000);
    assert.throws(() => legacy.ctx.getReconciliationSetup(legacySaved.id),/RECONCILIATION_UNAVAILABLE/);
    const legacyTicket=legacy.ctx.getOutputObservationSetup(legacySaved.id);
    legacy.ctx.recordOutputObservation({ticket:legacyTicket.ticket,jobId:legacySaved.id,pdfId:legacyTicket.pdfId,
      pngId:legacyTicket.pngId,pdfOpened:true,pngOpened:true});
    const legacyAfter=legacy.ctx.getJobStatus(legacySaved.id);
    assert.equal(legacyAfter.status,'OUTPUTS_SAVED');
    assert.equal(legacyAfter.reservationState,'HELD_UNRECONCILED');
    assert.equal(legacyAfter.outputObservation.state,'OWNER_REPORTED_OPENED_AS_OF');
  }
};
const selected = process.argv[2];
if (selected==='pilot_snapshot') {
  const file=process.argv[3], expected=process.argv[4];
  assert.ok(file && /^[a-f0-9]{64}$/.test(expected || ''));
  const bytes=fs.readFileSync(file), digest=crypto.createHash('sha256').update(bytes).digest('hex');
  assert.equal(digest,expected);
  const h=harness(); h.state.csv=Array.from(bytes); h.readyOutputs('sess_1',',');
  const request=h.request(); request.delimiter=',';
  const started=h.ctx.startJob(request), result=h.ctx.getJobStatus(started.id), html=h.state.reports[0];
  assert.equal(result.status,'OUTPUTS_SAVED'); assert.equal(result.findings.rowsTotal,30);
  assert.equal(result.findings.operation,'blank_verification'); assert.equal(result.findings.resultCount,22);
  assert.equal(result.findings.rowsIncluded,30); assert.equal(result.findings.rowsOmitted,0);
  assert.equal(result.findings.blankTotal,22); assert.equal(result.findings.blankIncluded,22);
  assert.equal((html.match(/<td>пустая:/g) || []).length,22);
  assert.equal((html.match(/<td>заполнена:/g) || []).length,8);
  assert.equal((html.match(/<td>нет<\/td><\/tr>/g) || []).length,30);
  const parsed=h.ctx.parseFoodCsv_(h.state.csv,',');
  for (const record of parsed.records) {
    const fields=record.fields, row=rowFor(html,h.ctx.htmlEscape_(fields['ID продукта']));
    assert.ok(fields['Источник'].trim());
    for (const name of ['Продукт','FDC ID','Источник','Проверено']) {
      assert.ok(row.includes(h.ctx.htmlEscape_(fields[name])),name);
    }
    assert.ok(row.includes(fields['Выпуск данных'].trim()?h.ctx.htmlEscape_(fields['Выпуск данных']):'неизвестно'));
    assert.ok(row.includes(fields['Проверено'].trim()?'заполнена:':'пустая:'));
  }
  for (const value of ['oats','Овсяные хлопья','173904','https://fdc.nal.usda.gov/food-details/173904/nutrients',
    'lemon','Лимонный сок','2026-10-25']) assert.ok(html.includes(value),value);
  const oatsRow=rowFor(html,'oats'), lemonRow=rowFor(html,'lemon');
  for (const value of ['Овсяные хлопья','173904','пустая:',
    'https://fdc.nal.usda.gov/food-details/173904/nutrients']) assert.ok(oatsRow.includes(value),value);
  for (const value of ['Лимонный сок','167747','заполнена:','2026-10-25',
    'https://fdc.nal.usda.gov/food-details/167747/nutrients']) assert.ok(lemonRow.includes(value),value);
  assert.equal(JSON.stringify(h.state.chartRows),JSON.stringify([['заполнена',8],['пустая',22]]));
  const maximum=harness(); maximum.state.csv=Array.from(bytes);
  maximum.state.proposal=questionProposal('max','Б / 100 г'); maximum.readyOutputs('sess_1',',');
  const question=maximum.request(); question.delimiter=','; question.question='у какого продукта больше белка';
  const maxJob=maximum.ctx.startJob(question), maxResult=maximum.ctx.getJobStatus(maxJob.id), maxHtml=maximum.state.reports[0];
  assert.equal(maxResult.status,'OUTPUTS_SAVED'); assert.equal(maxResult.findings.operation,'max');
  assert.equal(maxResult.findings.field,'Б / 100 г'); assert.equal(maxResult.findings.resultCount,1);
  assert.equal(maxResult.findings.excludedUnknown,0);
  const chicken=rowFor(maxHtml,'chicken');
  for (const value of ['Куриная грудка без кожи','cooked','31.02 г/100 г','171477',
    'https://fdc.nal.usda.gov/food-details/171477/nutrients']) assert.ok(chicken.includes(value),value);
  assert.equal(JSON.stringify(maximum.state.chartRows),JSON.stringify([['№1: 31.02',31.02]]));
  const firstEvent=h.state.calls.find((call) => call.url.endsWith('/events')).options.payload;
  const maxEvent=maximum.state.calls.find((call) => call.url.endsWith('/events')).options.payload;
  assert.notEqual(firstEvent,maxEvent); assert.equal(maxResult.findings.answerStatus,'PARTIAL');
  process.stdout.write('PASS pilot_snapshot sha256='+digest+' rows=30 blank=22 filled=8 missing_nutrient_rows=0 protein_max=chicken:31.02_g_per_100g:cooked\n');
  process.exit(0);
}
if (selected==='emit_fixtures' || selected==='emit_counterexamples') {
  const h=harness(); h.readyOutputs();
  if (selected==='emit_counterexamples') h.state.conversionMode='counterexamples';
  const started=h.ctx.startJob(h.request());
  assert.equal(h.ctx.getJobStatus(started.id).status,'OUTPUTS_SAVED');
  const files=[...h.state.outputs.values()];
  const find=(name) => Buffer.from(files.find((item) => item.name.endsWith('-'+name)).bytes.map((value) => value & 255)).toString('base64');
  process.stdout.write(JSON.stringify({pdf:find('report.pdf'),png:find('chart.png')}));
  process.exit(0);
}
if (!Object.hasOwn(scenarios, selected)) throw Error('unknown scenario');
scenarios[selected]();
process.stdout.write('PASS ' + selected + '\n');
