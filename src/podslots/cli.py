import argparse
import json
import sys

from .settings import TITLE,case_records,read_json,source_records,overlap_feed_records
from .flow import replay,run_search,sample_case,run_bundle_plan,replay_archived_bundle
from .brief_parser.contracts import RequestError

STAGES=('request','snapshot','recall','eligibility','ranking','audit')


def parser():
    arguments=argparse.ArgumentParser(description=TITLE)
    commands=arguments.add_subparsers(dest='command',required=True)
    commands.add_parser('cases',help='列出内置单据')
    search=commands.add_parser('search',help='运行单据并输出业务复核单')
    search.add_argument('case',nargs='?',default='primary')
    search.add_argument('--stage',choices=STAGES,default='audit')
    search.add_argument('--ledger',help='指定业务台账 JSON')
    inspect=commands.add_parser('inspect',help='从外部 JSON 读取查询表单')
    inspect.add_argument('request')
    inspect.add_argument('--ledger',help='指定业务台账 JSON')
    inspect.add_argument('--stage',choices=STAGES,default='audit')
    assess=commands.add_parser('evaluate',help='与过滤后的关键词基线比较')
    assess.add_argument('--cutoff',type=int,default=5)
    assess.add_argument('--ledger',help='指定业务台账 JSON')
    plan=commands.add_parser('plan',help='结合重合证据出一组可购买档位')
    plan.add_argument('case',nargs='?',default='primary')
    plan.add_argument('--ledger',help='指定业务台账 JSON')
    plan.add_argument('--overlap',help='指定听众重合证据 JSON')
    plan.add_argument('--reach-weight',type=float,default=0.6,help='净触达权重')
    plan.add_argument('--completion-weight',type=float,default=0.4,help='预计完播权重')
    replay_cmd=commands.add_parser('replay',help='按复核单冻结的原版证据回放整组方案')
    replay_cmd.add_argument('receipt',help='保存的整组方案复核单 JSON')
    replay_cmd.add_argument('--ledger',help='指定业务台账 JSON')
    replay_cmd.add_argument('--overlap',help='当前上游重合证据 JSON，用于判断是否过期')
    return arguments


def execute(options):
    if options.command=='cases':
        return [{key:entry[key] for key in ('key','label','request')} for entry in case_records()]
    source=source_records(options.ledger)
    if options.command=='evaluate':
        return replay(case_records(),source,options.cutoff)
    if options.command=='plan':
        request=sample_case(options.case)['request']
        overlap=overlap_feed_records(options.overlap)
        weights={'reach':options.reach_weight,'completion':options.completion_weight}
        _,plan=run_bundle_plan(request,source,overlap,weights)
        return plan.as_receipt()
    if options.command=='replay':
        package=read_json(options.receipt)
        current=overlap_feed_records(options.overlap) if options.overlap else None
        return replay_archived_bundle(package['receipt'],package['request'],source,current)
    request=read_json(options.request) if options.command=='inspect' else sample_case(options.case)['request']
    return run_search(request,source).stage(options.stage)


def main(argv=None):
    options=parser().parse_args(argv)
    try:
        report=execute(options)
    except RequestError as error:
        print(json.dumps({'code':'REQUEST_INVALID','fields':error.errors},ensure_ascii=False),file=sys.stderr)
        return 2
    except (ValueError,KeyError,OSError) as error:
        print(json.dumps({'code':'OPERATION_FAILED','reason':str(error)},ensure_ascii=False),file=sys.stderr)
        return 2
    print(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False))
    return 0


if __name__=='__main__':
    sys.exit(main())
