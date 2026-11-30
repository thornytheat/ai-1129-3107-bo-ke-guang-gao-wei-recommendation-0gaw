from dataclasses import dataclass
from itertools import islice

from .brief_parser.service import parse,describe_request
from .episode_inventory.service import snapshot,snapshot_receipt
from .audience_overlap.service import retrieve
from .sponsor_exclusion.service import assess,review_matrix
from .campaign_pacing.service import select,shortlist_tradeoffs,text_baseline
from .placement_audit.service import trace,evaluate_results
from .reach_planning.feed import parse_overlap_feed
from .reach_planning.service import plan_bundle,replay_bundle,feed_staleness
from .settings import case_records,source_records


@dataclass(frozen=True,slots=True)
class EvidenceChain:
    request: object
    view: object
    recall: object
    eligibility: object
    selection: object

    def receipt(self):
        order=self.request
        chosen=self.selection.as_receipt()
        denied=[item.as_receipt() for item in self.eligibility.rejected]
        ruling=trace(order,self.view,self.recall,self.eligibility,self.selection)
        comparison=text_baseline(self.eligibility,self.recall,order.top_k)
        scope=review_matrix(self.eligibility)
        details=shortlist_tradeoffs(self.selection)
        return {'audit':ruling,'baseline':comparison,'rejections':denied,'tradeoffs':details,'review_by_dimension':scope,**chosen}

    def stage(self,name):
        if name=='audit':
            return self.receipt()
        if name in ('recall','eligibility','ranking'):
            return getattr(self,{'ranking':'selection'}.get(name,name)).as_receipt()
        return {'request':lambda:describe_request(self.request),'snapshot':lambda:snapshot_receipt(self.view)}[name]()


def assemble(payload, input_feed):
    order=parse(payload)
    yield order
    input_view=snapshot(input_feed,order.as_of)
    yield input_view
    recalled=retrieve(order,input_view)
    yield recalled
    qualified=assess(order,input_view,recalled)
    yield qualified
    yield select(order,qualified)


def run_search(body,data):
    return EvidenceChain(*assemble(body,data))


def replay(casebook,feed,cutoff=5):
    if cutoff<1 or cutoff>30 or len(casebook)>60:
        raise ValueError('评估请求超出截位或批量限制')
    outcomes={}
    for sample in casebook:
        payload=sample['request'].copy()
        payload['top_k']=cutoff
        evaluation=run_search(payload,feed)
        outcomes[sample['key']]=evaluation.receipt()
    result=evaluate_results(outcomes,casebook,cutoff)
    result.update(cutoff=cutoff,funnel_by_case={key:case['audit']['counts'] for key,case in outcomes.items()})
    return result


def sample_case(label):
    choices=[entry for entry in case_records() if entry['key']==label]
    if not choices:
        raise KeyError(label)
    return choices[0]


def sample_run(label):
    archived=sample_case(label)
    return run_search(archived['request'],source_records())


def run_bundle_plan(body, data, overlap_payload, weights=None):
    """在既有资格裁决之上，结合重合证据产出整组可购买档位。"""
    chain=run_search(body,data)
    feed=parse_overlap_feed(overlap_payload)
    plan=plan_bundle(chain.request,chain.view,chain.eligibility,feed,weights)
    return chain,plan


def sample_bundle_plan(label, overlap_payload=None, weights=None):
    from .settings import overlap_feed_records
    payload=overlap_feed_records() if overlap_payload is None else overlap_payload
    return run_bundle_plan(sample_case(label)['request'],source_records(),payload,weights)


def replay_archived_bundle(archived_receipt, body, data, current_overlap_payload=None, weights=None):
    """按复核单冻结的原版证据回放，并报告当前上游证据是否已更新。"""
    chain=run_search(body,data)
    replay=replay_bundle(archived_receipt,chain.request,chain.view,chain.eligibility,weights)
    if current_overlap_payload is not None:
        current_feed=parse_overlap_feed(current_overlap_payload)
        replay['staleness']=feed_staleness(archived_receipt,current_feed)
    return replay
