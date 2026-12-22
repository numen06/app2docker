import assert from 'node:assert/strict';
import { applyPipelineYaml, pipelineYaml } from '../src/utils/pipelineFlow.js';
const base = {
  name: 'example', pipeline_id: 'local', project_type: 'java', branch: 'dev',
  webhook_secret: 'sensitive-test', webhook_branch_strategy: 'select_branches',
  branch_tag_mapping: [{ branch: 'dev', tag: 'test', _rowId: 'ui-only' }],
};
const cases = [
  {cache:{mode:"custom", presets:["gradle","dart-pub"], paths:[".cache/compiler"]}},
  {cache:{mode:"off"}}, {cache:{mode:"auto"}},
  {publish:[{ref:'android-test',artifact:'apk',mode:'manual'}]},
  {deploy:['a','b'].map(ref=>({ref,artifact:'image',mode:'auto'}))},
  {downstream:[{ref:'web',artifact:'dist.zip',mode:'manual'}]},
  {deploy:[{ref:'stack',artifacts:{api:'svc',worker:'worker'},mode:'manual'}]},
  {downstream:[{ref:'builder',artifact:'backend.jar',mode:'auto'}]},
];
for (const flow of cases) {
  const form = structuredClone({...base,flow});
  const yaml = pipelineYaml(form);
  assert.doesNotMatch(yaml,/sensitive-test|ui-only/);
  applyPipelineYaml(yaml,form);
  assert.deepEqual(form.flow,{source:'platform',...flow});
  assert.equal(pipelineYaml(form),yaml);
  const saved = structuredClone(form);
  assert.throws(()=>applyPipelineYaml(yaml+'\nunsupported: 1',form));
  assert.throws(()=>applyPipelineYaml(yaml.replace('ref: local','ref: different'),form));
  assert.throws(()=>applyPipelineYaml(yaml+'\nname: duplicated',form));
  assert.deepEqual(form,saved);
}
console.log('Pipeline YAML · 8 roundtrips and rejection checks passed');

const {pipelineGraph, importedGraph} = await import('../src/utils/pipelineGraph.js');
const targets = ['agent','ssh','portainer'].map(type => ({type, name:'app'}));
const options = {deploy:{stack:{name:'Stack', targets}}, publish:{}, downstream:{}};
const form = {...base,flow:{deploy:[{ref:'stack',artifact:'image',mode:'auto'}]}};
const links = (graph, source) => graph.edges.filter(edge=>edge.source === source).map(edge=>edge.target);
const preview = pipelineGraph(form,{options});
assert.deepEqual(links(preview,'outputs'),['deploy-0']);
assert.equal(links(preview,'deploy-0').length,3);
assert.equal(preview.edges.filter(edge=>edge.preview).length,4);
const hook = {ref:'stack', enabled:true, status:'ignored'};
const old = pipelineGraph(form,{options,hooks:[hook],run:{plan:{}}});
assert.deepEqual(links(old,'build'),['outputs','hook-0']);
assert.deepEqual(links(old,'outputs'),[]);
assert.deepEqual(links(old,'hook-0'),[]);
const run = pipelineGraph(form,{options,run:{plan:{}},hooks:[{...hook, status:'started',
  deploy_task_id:'job',deployment_status:'failed',results:[{...targets[0],status:'failed',health:'failed'}]}]});
assert.deepEqual(links(run,'deployment-0'),['deployment-0-target-0']);
assert.equal(run.nodes.at(-1).data.status,'failed');
assert.equal(run.nodes.at(-2).data.link,'/app/tasks/deploy/job');
const android = pipelineGraph(form,{options,run:{plan:{},project:'feige-android',
  publications:[{name:'DEBUG', status:'success'}]}});
assert.deepEqual(links(android,'outputs'),['release-0']);
const {pipelineLayout} = await import('../src/utils/pipelineLayout.js');
const {elapsed, label} = await import('../src/utils/pipelineGraph.js');
const job = (stage, name) => ({stage, name, steps:[{name,kind:'JavaBuild'}]});
const imported = importedGraph({jobs:[job('build','java'),
  ...Array.from({length:9},(_,i)=>job('docker','container-' + i)), job('notify','done')]});
assert.equal(imported.nodes.length,12);
assert.equal(links(imported,imported.nodes[1].id).length,9);
assert.equal(imported.edges.filter(e=>e.target===imported.nodes.at(-1).id).length,9);
for (const mobile of [true,false]) {
  const positions = pipelineLayout(imported,mobile).nodes.filter(n=>n.type==='stage');
  assert.equal(positions.length,12);
  assert.equal(new Set(positions.map(n=>JSON.stringify(n.position))).size,12);
  if (mobile) assert.ok(positions.slice(1).every((n,i)=>n.position.y>positions[i].position.y));
  else assert.equal(new Set(positions.filter(n=>n.data.parallel).map(n=>n.position.x)).size,1);
}
const firmware = importedGraph({jobs:[{stage:'esp32',name:'esp',steps:[
  {kind:'Command',name:'编译并归档 OTA 镜像'}, {kind:'Command',name:'签名并验签'},
  {kind:'ArtifactUpload',name:'上传制品'}, {kind:'Command',name:'登记 OTA 并回读'},
]}]});
assert.deepEqual(firmware.nodes.map(n=>n.data.kind),['trigger','build','sign','artifact','publish']);
assert.equal(firmware.edges.length,4);
const evidence = pipelineGraph(form,{options,run:{task_id:'t',plan:{},project:'feige-android',
  status:'failed',jobs:[{name:'build',status:'success',duration_ms:120000,steps:[{name:'校验与归档',duration_ms:0}]},
  {name:'QA',duration_ms:3412}],artifacts:[{files:{'a.apk':{},'b.txt':{}}}],
  publications:[{name:'QA',status:'failure'}]}});
assert.equal(evidence.nodes[1].data.status,'success');
assert.equal(evidence.nodes[2].data.caption,'2 个文件');
assert.equal(elapsed(evidence.nodes[2].data.duration),'0 ms');
assert.equal(elapsed(evidence.nodes.at(-1).data.duration),'3.4 秒');
assert.equal(evidence.nodes.at(-1).data.link,'/app/tasks/t');
assert.equal(label('failure'),'失败');
assert.equal(run.nodes.at(-1).data.link,'/app/tasks/deploy/job');
assert.equal(elapsed(null),'');
console.log('Pipeline graph · run evidence, nine jobs, mobile merge, firmware, log links and targets passed');
const {expandOutputs} = await import('../src/utils/pipelineArtifacts.js');
const names = ['SHA256SUMS','build.txt','linux-arm','rescue/linux-arm/feige-supervisor',
  ...['runit-shim','runsvdir','runsv','sv'].map(n=>'rescue/linux-arm/runit/bin/'+n)];
const files = Object.fromEntries(names.map(name=>[name,{size:2048,sha256:'a'.repeat(64)}]));
const gateway = pipelineGraph(form,{options,run:{project:'feige-gateway',task_id:'g',artifacts:[{id:'bundle',platform:'linux-arm',files}]}});
assert.equal(gateway.nodes[2].data.title,'Linux ARM');
assert.equal(gateway.nodes[2].data.companions.length,5);
assert.equal(gateway.outputs.length,0);
assert.ok(links(expandOutputs(evidence),'outputs').includes('release-0'));
const matrix = [{platform:'browser',file:'site.zip'}, {platform:'board',file:'app.bin',companions:['boot.bin']}];
const generic = {...form,project_type:'matrix',flow:{source:'platform',build:{
  directory:'out',run:'make "$MATRIX_PLATFORM"',strategy:{matrix:{include:matrix}}}}};
const y = pipelineYaml(generic);
const edited = {...generic,flow:{}};
applyPipelineYaml(y,edited);
assert.deepEqual(edited.flow,generic.flow);
const graph = pipelineGraph(generic,{options});
assert.deepEqual(links(graph,'build'),['platform-0','platform-1']);
assert.deepEqual(links(graph,'platform-1'),[]);
const past = pipelineGraph(generic,{options,run:{project:'matrix',matrix:[matrix[0]],status:'failed',
  jobs:[{steps:[{platform:'browser',status:'failure',duration_ms:99}]}]}});
assert.equal(past.nodes[2].data.status,'failure');
assert.equal(past.nodes.at(-1).data.status,'skipped');
assert.equal(past.nodes.filter(n=>n.data.kind==='platform').length,1);
const {fileGroups} = await import('../src/utils/pipelineArtifacts.js');
assert.deepEqual(fileGroups({matrix,files:{'site.zip':{},'app.bin':{},'boot.bin':{},'build.txt':{}}})
  .map(g=>g.names.length),[1,2,1]);
console.log('Matrix graph · historical isolation, YAML round trip, companion grouping and failures passed');

assert.equal(preview.nodes[2].data.caption,'1 个镜像');
assert.equal(pipelineGraph({...form,project_type:'feige-android'},{options}).nodes[2].data.caption,'apk · symbols');
assert.equal(evidence.duration,123412);
assert.equal(evidence.durationLabel,'作业累计');

const once = {...generic, flow: {source:'platform',build: {
  directory:'out',name:'Package',run:'./package.sh',outputs:matrix,
  prepare:[{name:'Check',run:'make test'}]}}};
const byFile = {...once,flow:{}};
applyPipelineYaml(pipelineYaml(once),byFile);
assert.deepEqual(byFile.flow,once.flow);
const onceGraph = pipelineGraph(once,{options});
assert.deepEqual(links(onceGraph,'build'),['platform-0','platform-1']);
assert.equal(onceGraph.nodes.filter(n=>n.data.kind==='build').length,1);
assert.equal(onceGraph.nodes[1].data.title,'Package');
const onceRun = pipelineGraph(generic,{options,run:{project:'matrix',build_name:'Package',outputs:matrix,
  status:'completed',jobs:[{steps:[{kind:'build',status:'success',duration_ms:17}]}],
  artifacts:[{id:'x',outputs:matrix,files:{'site.zip':{size:123},'app.bin':{size:456},'boot.bin':{size:12}}}]}});
assert.equal(onceRun.nodes[1].data.duration,17);
assert.equal(onceRun.nodes[2].data.status,'archived');
assert.equal(onceRun.nodes[2].data.duration,undefined);
assert.equal(onceRun.nodes[3].data.companions[0].size,12);
assert.throws(()=>applyPipelineYaml(pipelineYaml({...once,flow:{build:{...once.flow.build,strategy:generic.flow.build.strategy}}}),byFile));
console.log('Single build with multiple declared outputs, archived evidence and YAML round trip passed');

const archiveJob = {name:'制品归档',status:'success',duration_ms:80,steps:[{name:'校验与归档'}]};
const ciJobs = [{name:'build',status:'success',duration_ms:101,steps:[{kind:'build',name:'package',duration_ms:95}]},archiveJob];
const compactRun = pipelineGraph(once,{options,run:{project:'matrix',build_name:'Package',
  outputs:matrix,jobs:ciJobs,artifacts:[{id:'bundle',outputs:matrix,files:{'site.zip':{},'app.bin':{},'boot.bin':{}}}]}});
assert.equal(compactRun.nodes[1].data.duration,95);
assert.equal(compactRun.nodes.at(-1).data.duration,80);
const actionsRun = pipelineGraph(form,{options,run:{project:'github_actions',jobs:ciJobs,status:'completed',
  artifacts:['browser','board'].map(name=>({id:'id-'+name,name,files:{[name+'.tar']:{size:40,sha256:name}}}))}});
assert.equal(actionsRun.nodes[1].data.title,'GitHub Actions');
assert.equal(actionsRun.nodes[2].data.fields.find(([k])=>k==='归档')[1],'id-browser');
assert.equal(actionsRun.nodes[3].data.fields.find(([k])=>k==='归档')[1],'id-board');
assert.equal(actionsRun.outputs.length,0);
console.log('Shared plan · named Actions artifacts and compact bundle traced without duplicate files');

const failedMatrix = pipelineGraph(generic,{options,run:{project:'matrix',matrix,status:'failed',
  jobs:[{name:'build',status:'failure',duration_ms:42,steps:[
    {kind:'build',platform:'browser',duration_ms:10,status:'success'},
    {kind:'build',platform:'board',duration_ms:20,status:'failure'},
    {uses:'actions/upload-artifact@v4',artifact:'board',status:'skipped'},
  ]}]}});
assert.equal(failedMatrix.nodes[1].data.duration,42);
assert.deepEqual(failedMatrix.nodes.slice(1).map(n=>n.data.status),['failure','unarchived','failure','skipped']);
const failedUpload = pipelineGraph(once,{options,run:{project:'matrix',outputs:matrix,status:'failed',
  jobs:[{name:'build',status:'failure',steps:[
    {kind:'build',status:'success'},
    {uses:'actions/upload-artifact@v4',artifact:'board',status:'failure'},
  ]}]}});
assert.deepEqual(failedUpload.nodes.slice(1).map(n=>n.data.status),['failure','unarchived','failure','skipped']);
const apkRun = pipelineGraph(form,{options,run:{project:'feige-android',jobs:ciJobs,status:'completed'}});
assert.deepEqual(apkRun.nodes[1].data.jobs,[ciJobs[0]]);
assert.deepEqual(apkRun.nodes[2].data.jobs,[archiveJob]);
assert.equal(apkRun.nodes[2].data.duration,80);
console.log('Flow · failed later targets, upload errors and separate archive jobs passed');

const splitRun = {project:'matrix', task_id:'task', archive_mode:'platform', outputs:matrix, status:'running',
  plan:{flow:{downstream:[{ref:'builder',artifact:'browser'},{ref:'firmware',artifact:'board'}]}}};
const liveGraph = pipelineGraph(once,{options,run:splitRun});
const splitGraph = pipelineGraph(once,{options,run:{...splitRun,status:'completed',
  archive_bindings:{browser:'web-id',board:'board-id'}, artifacts:[
    {platform:'board',outputs:[matrix[1]],id:'board-id',files:{'app.bin':{},'boot.bin':{size:23}}},
    {platform:'browser',outputs:[matrix[0]],id:'web-id',files:{'site.zip':{}}},
  ]}});
assert.deepEqual(splitGraph.nodes.map(n=>n.id), liveGraph.nodes.map(n=>n.id));
assert(!splitGraph.nodes.some(n=>n.id==='outputs'));
assert.deepEqual(links(splitGraph,'platform-0'),['downstream-0']);
assert.deepEqual(links(splitGraph,'platform-1'),['downstream-1']);
assert.equal(splitGraph.nodes[2].data.archive.id,'web-id');
assert.equal(splitGraph.nodes[3].data.archive.id,'board-id');
assert.equal(splitGraph.nodes[3].data.companions[0].size,23);
assert.equal(splitGraph.nodes[4].data.fields.find(([k])=>k==='browser 归档')[1],'web-id');
assert.equal(onceRun.nodes.at(-1).id,'outputs');
assert.deepEqual(links(onceRun,'platform-1'),['outputs']);
console.log('Platform archives · stable live graph, workflow routing, companions and historical bundles passed');

const {flowReader,isLiveFlow} = await import('../src/utils/flowPolling.js');
assert(isLiveFlow({run:{status:'completed'},hooks:[{deployment_status:'deploying'}]}));
assert(!isLiveFlow({run:{status:'failed'}}));
assert(!isLiveFlow({}));
const visible = new EventTarget();
let tick, delay, resolveLoad, calls = 0, updates = 0, failed = false, signal;
const original = [globalThis.setTimeout,globalThis.clearTimeout];
globalThis.setTimeout = (fn,ms)=>{ tick=fn; delay=ms; return 1; };
globalThis.clearTimeout = ()=>{ tick=null; };
try {
  const reader=flowReader({visible,load: async abort=>{
    signal=abort;
    calls++;
    if(calls===3) throw Error('offline');
    if(calls===4) return {run:{status:'completed'}};
    return new Promise(resolve=>{resolveLoad=resolve});
  },update:()=>updates++,error:e=>{failed=!!e}});
  const initial=reader.refresh();
  await reader.refresh();
  assert.equal(calls,1);
  resolveLoad({run:{status:'running'}});
  await initial;
  assert.equal(delay,4000);
  visible.hidden=true;
  visible.dispatchEvent(new Event('visibilitychange'));
  assert.equal(tick,null);
  visible.hidden=false;
  visible.dispatchEvent(new Event('visibilitychange'));
  assert.equal(calls,2);
  resolveLoad({run:{status:'running'}});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(updates,1);
  await tick();
  assert.equal(failed,true);
  assert.equal(delay,10000);
  assert.equal(updates,1);
  await tick();
  assert(!failed && !tick);
  assert.equal(updates,2);
  const late=reader.refresh();
  reader.stop();
  assert(signal.aborted);
  resolveLoad({run:{status:'running'}});
  await late;
  assert(!tick && updates===2);
} finally {
  [globalThis.setTimeout,globalThis.clearTimeout]=original;
}
console.log('Flow polling · single flight, hidden tab, reconnect, unchanged data, terminal and cancellation passed');
