import assert from 'node:assert/strict';
import { applyPipelineYaml, pipelineYaml } from '../src/utils/pipelineFlow.js';
const base = {
  name: 'example', pipeline_id: 'local', project_type: 'java', branch: 'dev',
  webhook_secret: 'sensitive-test', webhook_branch_strategy: 'select_branches',
  branch_tag_mapping: [{ branch: 'dev', tag: 'test', _rowId: 'ui-only' }],
};
const cases = [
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
console.log('Pipeline YAML · 5 roundtrips and rejection checks passed');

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
const imported = importedGraph({jobs:['build','build','deploy'].map((stage,i)=>({stage,name:'Job '+i,steps:[{name:'checkout'}]}))});
assert.equal(imported.nodes.length,3);
assert.equal(imported.nodes[1].data.fields.length,2);
assert.equal(imported.edges.length,2);
console.log('Pipeline graph · preview, fan-out, callback evidence, Android and imported stages passed');
