"""Расчёт кейса 1. Порядок запуска приведён в README.md."""
from pathlib import Path
from collections import Counter
import argparse,json
import pandas as pd
CUTOFF = pd.Timestamp('2026-07-01T00:00:00+03:00')

def working_hours(start, end):
    """Пн–пт, 09:00–18:00. Праздники и обед не исключаются."""
    hours = 0.0
    day = start.normalize()
    while day <= end:
        if day.weekday() < 5:
            left = max(start, day + pd.Timedelta(hours=9))
            right = min(end, day + pd.Timedelta(hours=18))
            hours += max(0, (right-left).total_seconds()) / 3600
        day += pd.Timedelta(days=1)
    return hours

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

def case1(source, out):
    out.mkdir(parents=True, exist_ok=True)
    raw = read_log(source)
    late = raw[raw.time > CUTOFF]
    save_csv(late.drop(columns='time'), out/'events_after_cutoff.csv')
    data = raw[raw.time <= CUTOFF].copy()
    created = data[data.EventType == 'task_created'].set_index('TaskId')
    completed = data[data.EventType == 'task_completed'].set_index('TaskId')
    assert created.index.is_unique and completed.index.is_unique
    assert set(completed.index) <= set(created.index)
    for task_id, row in completed.iterrows():
        origin = created.loc[task_id]
        assert origin.ProcessInstanceId == row.ProcessInstanceId
        assert origin.ActivityId == row.ActivityId
        assert row.time >= origin.time
    tasks = created[['ProcessInstanceId','ActivityName','ActivityId','RequestType','time']].join(
        completed[['time','Role','UserId']], rsuffix='_end')
    tasks['OpenAtCutoff'] = tasks.time_end.isna()
    tasks['CalendarHours'] = (tasks.time_end.fillna(CUTOFF)-tasks.time).dt.total_seconds()/3600
    tasks['WorkingHours'] = [working_hours(a, b if pd.notna(b) else CUTOFF)
                             for a,b in zip(tasks.time,tasks.time_end)]
    baseline = tasks[~tasks.OpenAtCutoff].groupby(['RequestType','ActivityName']).WorkingHours.agg(
        Count='count', Median='median', Q1=lambda s:s.quantile(.25), Q3=lambda s:s.quantile(.75))
    baseline['UpperThreshold'] = baseline.apply(lambda r:max(5*r.Median, r.Q3+3*(r.Q3-r.Q1)), axis=1)
    save_csv(baseline.reset_index(), out/'duration_baseline.csv')
    save_csv(tasks.reset_index(), out/'task_metrics.csv')
    anomalies = []
    def flag(pid, kind, explanation):
        anomalies.append((pid,kind,explanation))
    role_map = {'Проверка заявки':'specialist','Согласование руководителем':'manager',
        'Согласование бюджета':'finance','Проверка договора':'legal',
        'Исполнение заявки':'procurement','Доработка заявки':'requester','Внеплановая проверка':'auditor'}
    process_rows = []
    for pid, group in data.groupby('ProcessInstanceId', sort=True):
        done = group[group.EventType == 'task_completed']
        route = done.ActivityName.tolist()
        result = group.iloc[-1].Result if group.iloc[-1].EventType == 'process_completed' else 'open'
        req = group.iloc[0].RequestType
        returns = int((done.Result == 'return').sum())
        if result == 'fulfilled':
            needed = ['Проверка заявки','Согласование руководителем','Согласование бюджета']
            if req == 'contract': needed.append('Проверка договора')
            needed.append('Исполнение заявки')
            missing = [s for s in needed if s not in route]
            if missing:
                flag(pid,'Пропуск обязательного этапа',f'Заявка {req} завершена с fulfilled; нет этапа: {"; ".join(missing)}. Маршрут: {" > ".join(route)}.')
            # Для повторяющихся этапов важен последний проход перед исполнением.
            last_positions = {s:max(i for i,a in enumerate(route) if a==s) for s in needed if s in route}
            wrong = [(a,b) for a,b in zip(needed,needed[1:]) if a in last_positions and b in last_positions and last_positions[a]>last_positions[b]]
            if wrong:
                flag(pid,'Нарушение порядка',f'Заявка {req} завершена успешно; этапы стоят в обратном порядке: '+ '; '.join(f'{b} раньше {a}' for a,b in wrong)+'. Маршрут: '+' > '.join(route)+'.')
        for _, row in done.iterrows():
            expected = role_map.get(row.ActivityName)
            if expected and row.Role != expected:
                flag(pid,'Неожиданная роль',f'Этап «{row.ActivityName}», TaskId={row.TaskId}, EventIndex={row.EventIndex}: Role={row.Role}; ожидается {expected}. Фактический UserId={row.UserId}. Нужна проверка делегирования и прав.')
        repeated = [(a,b) for a,b in zip(done.to_dict('records'),done.to_dict('records')[1:]) if a['ActivityId']==b['ActivityId']]
        if repeated:
            a,b=repeated[0]
            flag(pid,'Повтор без возврата',f'«{a["ActivityName"]}» выполнена два раза подряд, индексы {a["EventIndex"]} и {b["EventIndex"]}. TaskId разные: {a["TaskId"]} и {b["TaskId"]}; доработки между ними нет. Проверить основание повторного задания.')
        if returns >= 3:
            flag(pid,'Много возвратов',f'Руководитель вернул заявку {returns} раз; столько же циклов доработки. В журнале у большинства заявок возвратов нет, при обычной доработке — один. Это кандидат на ручную проверку, а не доказанное нарушение.')
        audits = done[done.ActivityName=='Внеплановая проверка']
        if len(audits):
            flag(pid,'Внеплановые проверки',f'Зафиксировано проверок auditor: {len(audits)}; EventIndex: '+', '.join(map(str,audits.EventIndex))+'. Действие не входит в основной маршрут. Нужна причина проверок; редкость сама по себе не доказывает ошибку.')
        tt = tasks[tasks.ProcessInstanceId==pid]
        fast=[]
        for task_id, row in tt.iterrows():
            stats = baseline.loc[(req,row.ActivityName)]
            if row.WorkingHours > stats.UpperThreshold:
                kind = 'Долгое открытое задание' if row.OpenAtCutoff else 'Долгое задание'
                limit = 'не менее ' if row.OpenAtCutoff else ''
                flag(pid,kind,f'«{row.ActivityName}», TaskId={task_id}: {limit}{row.WorkingHours:.2f} рабочих ч и {row.CalendarHours:.2f} календарных ч. Для {req} медиана {stats.Median:.2f} ч; порог max(5×медиана; Q3+3×IQR)={stats.UpperThreshold:.2f} ч. '+('Закрытия до 01.07.2026 00:00 +03:00 нет.' if row.OpenAtCutoff else 'Причину задержки нужно уточнить.'))
            if not row.OpenAtCutoff and row.CalendarHours*3600<60 and row.WorkingHours<.1*stats.Median:
                fast.append(f'{row.ActivityName}: {row.CalendarHours*3600:.0f} с (TaskId={task_id})')
        if len(fast)>=2:
            flag(pid,'Слишком быстрое закрытие',f'{len(fast)} человеческих заданий закрыты быстрее минуты и быстрее 10% медианы своего этапа и типа: '+ '; '.join(fast)+'. Проверить автоматическое закрытие или формальное согласование; нарушения по одному времени не доказаны.')
        process_rows.append({'ProcessInstanceId':pid,'RequestType':req,'ResultAtCutoff':result,'Returns':returns,
            'Route':' > '.join(route),'CalendarHours':(group.iloc[-1].time-group.iloc[0].time).total_seconds()/3600 if result!='open' else (CUTOFF-group.iloc[0].time).total_seconds()/3600,
            'WorkingHours':working_hours(group.iloc[0].time,group.iloc[-1].time if result!='open' else CUTOFF)})
    result=pd.DataFrame(anomalies,columns=['ProcessInstanceId','AnomalyType','Explanation']).drop_duplicates().sort_values(['AnomalyType','ProcessInstanceId'])
    assert set(result.ProcessInstanceId)<=set(raw.ProcessInstanceId)
    save_csv(result,out/'anomalies.csv')
    processes=pd.DataFrame(process_rows)
    save_csv(processes,out/'process_metrics.csv')
    summary={'raw_rows':len(raw),'analysis_rows':len(data),'processes':len(processes),'late_rows':len(late),
        'late_processes':late.ProcessInstanceId.nunique(),'results':processes.ResultAtCutoff.value_counts().to_dict(),
        'types':processes.RequestType.value_counts().to_dict(),'anomaly_rows':len(result),
        'candidate_processes':result.ProcessInstanceId.nunique(),'categories':result.AnomalyType.value_counts().to_dict(),
        'returns':processes.Returns.value_counts().sort_index().to_dict(),
        'first_examples':result.groupby('AnomalyType').first().reset_index().to_dict('records'),
        'baseline':baseline.reset_index().to_dict('records')}
    (out/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
    return summary

if __name__ == '__main__':
    base=Path(__file__).resolve().parent
    parser=argparse.ArgumentParser()
    parser.add_argument('--input',type=Path,default=base/'students.csv')
    parser.add_argument('--out',type=Path,default=base/'_расчёт')
    args=parser.parse_args()
    result=case1(args.input,args.out)
    print('Расчёт завершён:',args.out)
