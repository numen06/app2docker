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
