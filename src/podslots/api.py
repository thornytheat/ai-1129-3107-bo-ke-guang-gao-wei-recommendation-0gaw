from collections.abc import Callable
from typing import Annotated,Literal

from fastapi import Body,Depends,FastAPI,HTTPException,Query
from fastapi.responses import JSONResponse

from .brief_parser.contracts import RequestError
from .brief_parser.service import FIELD_RULES
from .flow import run_search,replay,run_bundle_plan,replay_archived_bundle
from .settings import TITLE,ROLE,FORM,SCENARIO,case_records,source_records,overlap_feed_records

app=FastAPI(title=TITLE,description=SCENARIO,version='1.0.0',redoc_url=None)
Category=Literal['request','snapshot','recall','eligibility','ranking','audit']


@app.exception_handler(RequestError)
def issue(_:object,error:RequestError):
    return JSONResponse(content=dict(code='REQUEST_INVALID',fields=error.errors),status_code=422)


@app.get('/healthz')
def health():
    entries=source_records()
    return {'status':'ok','records_loaded':len(entries),'service':TITLE}


@app.get('/api/v1/schema')
def input_spec():
    fields=[]
    for code,description in FIELD_RULES.items():
        kind,caption=description
        fields.append(dict(name=code,type=kind,label=caption))
    return {'fields':fields,'form':FORM,'title':TITLE}


def cases_by_key():
    return {case['key']:case for case in case_records()}


@app.get('/api/v1/cases')
def list_forms(data:Annotated[dict,Depends(cases_by_key)]):
    return [dict(request=sample['request'],key=ref,label=sample['label']) for ref,sample in data.items()]


def active_feed():
    return source_records()


def requested_run(form:Annotated[dict,Body()],feed:Annotated[list,Depends(active_feed)]):
    return run_search(form,feed)


def presentation(phase):
    def expose(run=Depends(requested_run)):
        return run.stage(phase)
    expose.__name__=f'show_{phase}'
    return expose


for column,phase in (('brief_parser', 'request'), ('episode_inventory', 'snapshot'), ('audience_overlap', 'recall'), ('sponsor_exclusion', 'eligibility'), ('campaign_pacing', 'ranking'), ('placement_audit', 'audit'), ('search', 'audit')):
    app.post('/api/v1/'+column,operation_id=column)(presentation(phase))


@app.get('/api/v1/cases/{key}/result')
def trace_case(key:str,stage:Category='audit',data:dict=Depends(cases_by_key)):
    form=data.get(key)
    if form is None:
        raise HTTPException(status_code=404,detail=f'无法找到样例 {key}')
    outcome=run_search(form['request'],source_records())
    return outcome.stage(stage)


@app.get('/api/v1/evaluate')
def batch_score(cutoff:Annotated[int,Query(ge=1,le=30)]=5):
    benchmark=case_records()
    return replay(benchmark,source_records(),cutoff)


@app.get('/api/v1/overlap/feed')
def overlap_feed():
    return overlap_feed_records()


@app.post('/api/v1/reach_plan')
def reach_plan(form:Annotated[dict,Body()],
               feed:Annotated[list,Depends(active_feed)],
               overlap:Annotated[dict,Depends(overlap_feed_records)]):
    """结合当前重合证据，给一张投放单出一组可购买档位。"""
    _,plan=run_bundle_plan(form,feed,overlap)
    return plan.as_receipt()


@app.post('/api/v1/reach_plan/replay')
def reach_plan_replay(package:Annotated[dict,Body()],
                      feed:Annotated[list,Depends(active_feed)],
                      overlap:Annotated[dict,Depends(overlap_feed_records)]):
    """按复核单冻结的原版证据回放，并标注当前上游证据是否已更新。"""
    return replay_archived_bundle(package['receipt'],package['request'],feed,overlap)
