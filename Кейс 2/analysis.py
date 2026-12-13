"""Расчёт кейса 2. Порядок запуска приведён в README.md."""
from pathlib import Path
from collections import Counter
import argparse,json
import pandas as pd

def read_log(path):
    data = pd.read_csv(path, encoding='utf-8-sig', keep_default_na=False)
    data['EventIndex'] = pd.to_numeric(data.EventIndex)
    data['time'] = pd.to_datetime(data.Timestamp)
    assert not data.EventId.duplicated().any(), 'Повтор EventId'
    assert not data.duplicated(['ProcessInstanceId','EventIndex']).any(), 'Повтор индекса'
    data = data.sort_values(['ProcessInstanceId','EventIndex'])
    for _, group in data.groupby('ProcessInstanceId'):
        assert group.EventIndex.tolist() == list(range(1, len(group)+1))
        assert group.time.is_monotonic_increasing
        assert group.TemplateVersion.nunique() == 1
        assert group.Amount.nunique() == 1
        assert group.iloc[0].EventType == 'process_started'
    return data

def save_csv(data, path):
    data.to_csv(path, index=False, encoding='utf-8-sig', lineterminator='\n')

def case2(source,out):
    out.mkdir(parents=True,exist_ok=True)
    data=read_log(source)
    groups=list(data.groupby('ProcessInstanceId',sort=True))
    assert all(g.iloc[-1].EventType=='process_completed' for _,g in groups)
    routes={pid:tuple(g.ActivityName) for pid,g in groups}
    frequencies=Counter(routes.values())
    ordered=sorted(frequencies.items(),key=lambda x:(-x[1],x[0]))
    variants=pd.DataFrame([{'Variant':f'V{i}','Route':' > '.join(route),'NumberOfCases':n,'Share':n/len(groups)}
        for i,(route,n) in enumerate(ordered,1)])
    assert variants.NumberOfCases.sum()==len(groups)
    assert abs(variants.Share.sum()-1)<1e-12
    save_csv(variants,out/'variants.csv')
    route_numbers={route:f'V{i}' for i,(route,_) in enumerate(ordered,1)}
    examples=pd.DataFrame([{'Variant':route_numbers[r],'ProcessInstanceId':pid} for pid,r in routes.items()])
    save_csv(examples,out/'process_variants.csv')
    edges=Counter()
    for route in routes.values(): edges.update(zip(route,route[1:]))
    transitions=pd.DataFrame([(a,b,n) for (a,b),n in sorted(edges.items())],columns=['SourceActivity','TargetActivity','Frequency'])
    assert transitions.Frequency.sum()==len(data)-len(groups)
    save_csv(transitions[['SourceActivity','TargetActivity']],out/'student_transitions.csv')
    save_csv(transitions,out/'transition_counts.csv')
    activity=data.groupby('ActivityName').agg(EventCount=('EventId','count'),Cases=('ProcessInstanceId','nunique')).reset_index()
    save_csv(activity,out/'activities.csv')
    processes=pd.DataFrame([{'ProcessInstanceId':pid,'Amount':g.iloc[0].Amount,'Result':g.iloc[-1].Result,
        'Additional':bool((g.ActivityName=='Дополнительное согласование').any()),'Returns':int((g.Result=='return').sum())} for pid,g in groups])
    fulfilled=processes[processes.Result=='fulfilled']
    summary={'rows':len(data),'processes':len(groups),'activity_count':data.ActivityName.nunique(),'edge_count':len(edges),
        'results':processes.Result.value_counts().to_dict(),'returns':processes.Returns.value_counts().sort_index().to_dict(),
        'variants':variants.to_dict('records'),'examples':examples.groupby('Variant').first().reset_index().to_dict('records'),
        'amount_without_additional_max':float(fulfilled[~fulfilled.Additional].Amount.max()),
        'amount_with_additional_min':float(fulfilled[fulfilled.Additional].Amount.min()),
        'successful_threshold_mismatches':int(((fulfilled.Amount>=150000)!=fulfilled.Additional).sum())}
    save_csv(processes,out/'process_metrics.csv')
    (out/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
    return summary

if __name__ == '__main__':
    base=Path(__file__).resolve().parent
    parser=argparse.ArgumentParser()
    parser.add_argument('--input',type=Path,default=base/'students.csv')
    parser.add_argument('--out',type=Path,default=base/'_расчёт')
    args=parser.parse_args()
    result=case2(args.input,args.out)
    print('Расчёт завершён:',args.out)
