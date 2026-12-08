import asyncio
import time
from pathlib import Path
import pytest
from cua_lab.protocol import Decision, Verification
from cua_lab.runtime import fill_target, scale_coordinates
from cua_lab.store import Store
from cua_lab.learning import LearningBank

class Driver:
    schemas={'press_key':{'type':'object','properties':{'key':{'type':'string'},'target':{'type':'object'}},'required':['key','target'],'additionalProperties':False}}
    def __init__(self):self.actions=[];self.value='0';self.observations=0
    async def observe(self,sid,fresh=False):
        self.observations+=1
        return {'window':{'pid':1,'window_id':2,'app_name':'Calculator','window_title':'Calculator','elements':[{'label':'Display','value':self.value}]},'windows':[],'screenshot':None,'latency':{}}
    async def execute(self,a):self.actions.append(a);self.value='437';return {'result':{},'execution_ms':1}
    def invalidate(self):pass
    async def close(self):pass

class Provider:
    model='test-only'
    def __init__(self):self.calls=0;self.entered=asyncio.Event();self.hold=False
    async def decide(self,ctx,schemas,image=None):
        self.calls+=1;self.entered.set()
        if self.hold:await asyncio.Event().wait()
        done=ctx['observation']['window']['elements'][0]['value']=='437'
        return Decision(status='completed' if done else 'continue',observation='Calculator',user_message='Read result' if done else 'Press Enter',action=None if done else {'tool':'press_key','arguments':{'key':'enter','target':{'kind':'window','pid':1,'window_id':2}}},expected_result='437',requires_approval=False,evidence='437' if done else ''),{'input_tokens':1,'output_tokens':1,'cost':None}
    async def verify(self,ctx,image=None):return Verification(satisfied=True,evidence='437'),{'input_tokens':1,'output_tokens':1,'cost':None}

async def until(predicate):
    async with asyncio.timeout(2):
        while not predicate():await asyncio.sleep(.005)

def setup(tmp_path):
    from cua_lab.runtime import Runtime
    store=Store(tmp_path);driver=Driver();provider=Provider()
    runtime=Runtime(store,driver,provider,LearningBank(store,Path(tmp_path)))
    return runtime,driver,provider

async def test_stop_cancels_model_and_all_future_actions(tmp_path):
    r,d,p=setup(tmp_path);p.hold=True
    await r.start('test',mode='auto')
    await p.entered.wait();await r.stop()
    await until(lambda:r.worker.done())
    assert r.status=='stopped' and d.actions==[] and p.calls==1
    p.hold=False
    await r.start('test',mode='auto');await r.worker
    assert r.status=='completed'

async def test_step_mode_waits_and_executes_exactly_once(tmp_path):
    r,d,p=setup(tmp_path)
    await r.start('test',mode='step')
    await until(lambda:r.pending is not None)
    assert d.actions==[]
    r.resolve(r.pending['id'],'execute')
    await r.worker
    assert len(d.actions)==1 and r.status=='completed'

def test_scaled_screenshot_coordinates_map_back_to_window_pixels():
    action={'tool':'click','arguments':{'x':100,'y':50,'target':{'kind':'window','pid':1,'window_id':2}}}
    scale_coordinates(action,0.5)
    assert action['arguments']['x']==200 and action['arguments']['y']==100
    identity={'tool':'click','arguments':{'x':10,'y':20}}
    scale_coordinates(identity,1.0)
    assert identity['arguments']['x']==10 and identity['arguments']['y']==20

def test_desktop_coordinates_are_not_scaled_from_a_window_image():
    action={'tool':'click','arguments':{'x':100,'y':50,'target':{'kind':'desktop','display_id':'primary'}}}
    scale_coordinates(action,0.5)
    assert action['arguments']['x']==100 and action['arguments']['y']==50

def test_task_deadline_allows_slow_local_models(tmp_path,monkeypatch):
    from cua_lab.runtime import Runtime
    monkeypatch.delenv('CUA_LAB_TASK_DEADLINE',raising=False)
    store=Store(tmp_path);provider=Provider()
    runtime=Runtime(store,Driver(),provider,LearningBank(store,Path(tmp_path)))
    runtime.max_steps=40
    assert runtime.task_deadline()==900
    provider.local=True;provider.timeout=180
    assert runtime.task_deadline()==2*3600
    runtime.max_steps=2
    assert runtime.task_deadline()==900
    monkeypatch.setenv('CUA_LAB_TASK_DEADLINE','1200')
    assert runtime.task_deadline()==1200
    store.close()

async def test_driver_timeout_is_not_blamed_on_the_task_deadline(tmp_path):
    from cua_lab.runtime import Runtime
    class SlowDriver(Driver):
        async def observe(self,sid,fresh=False):raise TimeoutError
    store=Store(tmp_path);provider=Provider()
    runtime=Runtime(store,SlowDriver(),provider,LearningBank(store,Path(tmp_path)))
    sid=await runtime.start('test')
    await runtime.worker
    assert runtime.status=='failed'
    errors=[e for e in store.events(sid) if e['type']=='error']
    assert errors and 'timed out' in errors[-1]['data']['message']
    assert 'deadline' not in errors[-1]['data']['message'].lower()
    store.close()

async def test_human_review_time_is_excluded_from_the_deadline(tmp_path):
    r,d,p=setup(tmp_path)
    r.deadline=60.0;r.run_started=time.monotonic()-120;r.human_seconds=120
    assert r.remaining()>50
    r.human_seconds=0
    assert r.remaining()<0
    r.run_started=time.monotonic();r.deadline=10.0
    await r._wait_human(asyncio.sleep(0.02))
    assert r.human_seconds>=0.02 and r.remaining()>9

def test_fill_target_uses_only_the_observed_window():
    schemas={'click':{'type':'object','properties':{'x':{'type':'number'},'target':{'type':'object'}},'required':['x','target']}}
    action={'tool':'click','arguments':{'x':5,'target':{'kind':'window'}}}
    fill_target(action,schemas,{'window':{'pid':7,'window_id':9}})
    assert action['arguments']['target']=={'kind':'window','pid':7,'window_id':9}
    without_target={'tool':'click','arguments':{'x':5}}
    fill_target(without_target,schemas,{'window':{'pid':7,'window_id':9}})
    assert without_target['arguments']['target']=={'kind':'window','pid':7,'window_id':9}
    untouched={'tool':'click','arguments':{'x':1}}
    assert fill_target(untouched,{}, {'window':{'pid':7,'window_id':9}})=={'tool':'click','arguments':{'x':1}}

async def test_local_vision_click_is_targeted_and_rescaled_before_execution(tmp_path):
    from cua_lab.runtime import Runtime
    class VisionDriver:
        schemas={'click':{'type':'object','properties':{'x':{'type':'number'},'y':{'type':'number'},'target':{'type':'object'}},'required':['x','y','target'],'additionalProperties':False}}
        def __init__(self):self.actions=[]
        async def observe(self,sid,fresh=False):
            return {'window':{'pid':1,'window_id':2,'app_name':'Paint','window_title':'Paint','elements':[]},'windows':[],'screenshot':None,'latency':{}}
        async def execute(self,a):self.actions.append(a);return {'result':{},'execution_ms':1}
        def invalidate(self):pass
        async def close(self):pass
    class VisionProvider:
        model='local-test';local=True
        def __init__(self):self.calls=0
        async def decide(self,ctx,schemas,image=None):
            self.calls+=1
            usage={'input_tokens':1,'output_tokens':1,'cost':None,'image_scale':0.5}
            if self.calls>1:
                return Decision(status='completed',observation='Paint',user_message='Done',action=None,expected_result='a dot',requires_approval=False,evidence='Paint'),usage
            return Decision(status='continue',observation='Paint canvas',user_message='Click the canvas',action={'tool':'click','arguments':{'x':100,'y':50}},expected_result='a dot',requires_approval=False,evidence=''),usage
        async def verify(self,ctx,image=None):return Verification(satisfied=True,evidence='Paint'),{'input_tokens':1,'output_tokens':1,'cost':None}
    store=Store(tmp_path);driver=VisionDriver();provider=VisionProvider()
    runtime=Runtime(store,driver,provider,LearningBank(store,Path(tmp_path)))
    await runtime.start('draw a dot')
    await until(lambda:runtime.pending is not None)
    runtime.resolve(runtime.pending['id'],'execute')
    await runtime.worker
    assert runtime.status=='completed'
    assert driver.actions[0]['arguments']=={'x':200,'y':100,'target':{'kind':'window','pid':1,'window_id':2}}
    store.close()

async def test_pause_invalidates_pending_approval(tmp_path):
    r,d,p=setup(tmp_path)
    await r.start('test',mode='step');await until(lambda:r.pending is not None)
    old=r.pending['id'];r.pause()
    with pytest.raises(ValueError):r.resolve(old,'execute')
    assert d.actions==[]
    await r.stop();await until(lambda:r.worker.done())
