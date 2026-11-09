import tempfile
from pathlib import Path
import pytest
from backend.release_policy import approved_dev_target, validate_release, claim_release, recorded_policy
from backend.app2docker_config import resolve_variables


def test_formal_release_policy_and_durable_claim(tmp_path):
    (tmp_path/'VERSION').write_text('py-7.3-20261102.1\n')
    policy={'enabled':True,'mainline':'py-7.3','platform':'jbm'}
    args=dict(source_dir=tmp_path,source_mode='git',branch='py-7.3',git_tag='py-7.3-20261102.1',commit='a'*40,images=['registry/jbm:py-7.3-20261102.1'])
    proof=validate_release(policy,**args)
    for change in [dict(source_mode='local'),dict(branch='fix/x'),dict(git_tag=None),dict(images=['registry/jbm:latest']),dict(commit='a'*7)]:
        with pytest.raises(ValueError):validate_release(policy,**{**args,**change})
    db=tmp_path/'claims.db'
    claim_release(db,proof,git_url='https://host/repo.git',task_id='first')
    recovered=recorded_policy(db,'https://host/repo',None)
    assert recovered['enabled'] and recovered['mainline']=='py-7.3'
    assert recorded_policy(db,'https://host/repo.git',{'enabled':False,'mainline':'py-7.3','platform':'jbm'})['enabled']
    with pytest.raises(ValueError):recorded_policy(db,'https://host/repo.git',{'enabled':True,'mainline':'dev','platform':'jbm'})
    claim_release(db,proof,git_url='https://host/repo.git',task_id='first')
    with pytest.raises(ValueError,match='已占用'):
        claim_release(db,proof,git_url='https://host/repo.git',task_id='second')
    assert resolve_variables('{full_commit}',{'commit':'b'*40})=='b'*40


def test_component_catalog_blocks_wrong_image_or_build_stage(tmp_path):
    import json
    (tmp_path/'VERSION').write_text('py-7.3-20261102.2')
    (tmp_path/'deploy').mkdir()
    (tmp_path/'deploy/release-catalog.json').write_text(json.dumps({'platform':'jbm','mainline':'py-7.3','components':{
        'job':{'image':'registry/jbm-job','target':'job','dockerfile':'Dockerfile.app2docker'}}}))
    args=dict(source_dir=tmp_path,source_mode='git',branch='py-7.3',git_tag='py-7.3-20261102.2',commit='c'*40,
              images=['registry/jbm-job:py-7.3-20261102.2'],build_args={'RELEASE_TARGET':'job'},dockerfile_name='Dockerfile.app2docker')
    policy={'enabled':True,'mainline':'py-7.3','platform':'jbm'}
    assert validate_release(policy,**args)['components']==['job']
    for change in [dict(build_args={'RELEASE_TARGET':'web'}),dict(dockerfile_name='Dockerfile'),dict(images=['registry/other:py-7.3-20261102.2'])]:
        with pytest.raises(ValueError):validate_release(policy,**{**args,**change})


def test_dev_image_push_is_bound_to_webhook_pipeline_repository_and_tag(monkeypatch):
    task = {"pipeline_id": "building-dev", "trigger_source": "webhook"}
    args = {
        "git_url": "https://codeup.example/okc/smart-building-platform.git",
        "image": "registry.example/okc/smart-building-app",
        "tag": "dev",
        "commit": "a" * 40,
    }
    assert approved_dev_target(task, **args) is None
    monkeypatch.setenv("APP2DOCKER_DEV_PIPELINE_ID", task["pipeline_id"])
    monkeypatch.setenv("APP2DOCKER_DEV_GIT_URL", args["git_url"])
    monkeypatch.setenv("APP2DOCKER_DEV_IMAGE", args["image"])
    assert approved_dev_target(task, **args) == "smart-building-app"

    for overrides in (
        {"git_url": "https://codeup.example/other.git"},
        {"image": "registry.example/okc/smart-building-data-batch"},
        {"tag": "latest"},
        {"tag": "py-2.0-20261109.1"},
        {"commit": "a" * 7},
    ):
        assert approved_dev_target(task, **{**args, **overrides}) is None
    assert approved_dev_target({**task, "pipeline_id": "another"}, **args) is None
    assert approved_dev_target({**task, "trigger_source": "cli"}, **args) is None
