"""Кейс 3: таблицы и клиентские журналы из исходного db.zip.
Пять итоговых CSV соответствуют пяти гипотезам PDF. Порядок запуска - в README.md.
"""
from pathlib import Path
import argparse,os,gc


def profile():
    import os
    from pathlib import Path
    from zipfile import ZipFile
    import pandas as pd
    import json,sys
    sys.stdout.reconfigure(encoding='utf-8')
    out=Path(os.environ['CASE3_WORK']);out.mkdir(parents=True,exist_ok=True)
    archive=ZipFile(os.environ['CASE3_ARCHIVE'])
    fields={
    'users':['id','created_at','updated_at','trial_used_at','deleted_at','is_was_guest','is_verified'],
    'devices':['id','user_id','device_identifier','client_type','os','brand'],
    'orders':['id','user_id','product_id','amount','status','created_at','updated_at','trial','period_id','provider_id'],
    'subscribe':['id','user_id','product_id','expired_time','created_at','order_id','disabled_at'],
    'transactions':['id','order_id','amount','status','created_at','updated_at'],
    'product':['id','name','amount','currency'],
    'product_trial':['id','product_id','amount','currency','duration','enabled','duration_days'],
    }
    summary={}
    for name,cols in fields.items():
        schema=archive.read('db/db_structure/'+name+'.csv').decode('utf-8-sig').splitlines()[0].split(';')
        with archive.open('db/'+name+'.csv') as f:
            df=pd.read_csv(f,sep=';',header=None,names=schema,usecols=cols,dtype=str,keep_default_na=False)
        df=df[df.id!='id'].copy()
        df.to_pickle(out/(name+'.pkl'))
        info={'rows':len(df),'unique_id':df.id.nunique(),'nulls':{c:int((df[c]=='').sum()) for c in cols}}
        for col in ['created_at','updated_at','trial_used_at','deleted_at']:
            if col in df:
                vals=df.loc[df[col]!='',col]
                info[col+'_range']=[vals.min(),vals.max()] if len(vals) else []
        for col in ['status','trial','product_id','provider_id','is_was_guest','client_type','os','brand']:
            if col in df:info[col+'_counts']=df[col].value_counts().head(20).to_dict()
        summary[name]=info
        print(name,json.dumps(info,ensure_ascii=False),flush=True)
    (out/'profile.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')


def extract_logs():
    import os
    from pathlib import Path
    from zipfile import ZipFile
    import shutil,json
    out=Path(os.environ['CASE3_WORK']);out.mkdir(parents=True,exist_ok=True)
    target=out/'logs.zip'
    with ZipFile(os.environ['CASE3_ARCHIVE']) as z:
        info=z.getinfo('db/logs.zip')
        if not target.exists() or target.stat().st_size!=info.file_size:
            print('Extracting nested logs archive',info.file_size,flush=True)
            with z.open(info) as src,target.open('wb') as dst:shutil.copyfileobj(src,dst,8*1024*1024)
    with ZipFile(target) as z:
        items=[{'name':i.filename,'size':i.file_size,'compressed':i.compress_size} for i in z.infolist() if not i.is_dir()]
        (out/'logs_manifest.json').write_text(json.dumps(items,ensure_ascii=False,indent=2),encoding='utf-8')
        print('Log files:',len(items),'uncompressed bytes:',sum(i['size'] for i in items),flush=True)
        print('First paths:',[(i['name'],i['size']) for i in items[:20]],flush=True)


def compute():
    import os
    from pathlib import Path
    from zipfile import ZipFile
    from collections import Counter
    import pandas as pd
    import numpy as np
    import json,hashlib,sys,sqlite3
    sys.stdout.reconfigure(encoding='utf-8')
    root=Path(os.environ['CASE3_WORK'])
    out=Path(os.environ['CASE3_OUT']);out.mkdir(parents=True,exist_ok=True)
    def save(df,name):df.to_csv(out/name,index=False,encoding='utf-8-sig')
    def anon(value):return hashlib.sha256(('case3|'+str(value)).encode()).hexdigest()[:12]
    def dt(series):return pd.to_datetime(series.replace('',None),format='mixed',utc=True,errors='coerce')
    users=pd.read_pickle(root/'users.pkl').set_index('id')
    orders=pd.read_pickle(root/'orders.pkl')
    subs=pd.read_pickle(root/'subscribe.pkl')
    transactions=pd.read_pickle(root/'transactions.pkl')
    devices=pd.read_pickle(root/'devices.pkl')
    users['registered']=dt(users.created_at);users['trial_marker']=dt(users.trial_used_at)
    orders['created']=dt(orders.created_at);orders['updated']=dt(orders.updated_at)
    orders['amount_num']=pd.to_numeric(orders.amount)
    paid_positive=orders[(orders.status=='paid')&(orders.amount_num>0)]
    transactions['completed_time']=dt(transactions.updated_at)
    completed_times=transactions[transactions.status=='completed'].groupby('order_id').completed_time.min()
    paid=paid_positive[paid_positive.id.isin(completed_times.index)].copy()
    paid['paid_time']=paid.id.map(completed_times)
    full=paid[paid.trial=='f'];trials=paid[paid.trial=='t']
    first_full=full.groupby('user_id').paid_time.min().rename('first_full')
    first_order_trial=trials.groupby('user_id').paid_time.min().rename('order_trial')
    users=users.join(first_full).join(first_order_trial)
    users['first_trial']=users.trial_marker.fillna(users.order_trial)
    earlier_order=users.order_trial.notna()&(users.order_trial<users.first_trial)
    users.loc[earlier_order,'first_trial']=users.loc[earlier_order,'order_trial']
    cutoff=pd.Timestamp('2026-09-29T00:00:00Z')
    buyers=users[users.first_full.notna()].copy()
    buyers['trial_before']=buyers.first_trial.notna()&(buyers.first_trial<=buyers.first_full)
    buyers['days_since_registration']=(buyers.first_full-buyers.registered).dt.total_seconds()/86400
    buyers['days_since_trial']=(buyers.first_full-buyers.first_trial).dt.total_seconds()/86400
    buyers['group']=np.select([~buyers.trial_before,buyers.days_since_trial.between(0,3)],['Без триала до покупки','В течение 3 суток от первого триала'],default='Позже 3 суток от первого триала')
    conversion=buyers.groupby('group').agg(Buyers=('group','size'),MedianDaysFromTrial=('days_since_trial','median')).reset_index()
    conversion.loc[conversion['group']=='Без триала до покупки','MedianDaysFromTrial']=None
    conversion['ShareOfBuyers']=conversion.Buyers/len(buyers)
    save(conversion,'01_путь_к_покупке.csv')
    trial_users=users[users.first_trial.notna()].copy()
    trial_users['cohort']=trial_users.first_trial.dt.strftime('%Y-%m')
    trial_users['eligible_30d']=(trial_users.first_trial<=cutoff-pd.Timedelta(days=30))&(trial_users.first_full.isna()|(trial_users.first_full>=trial_users.first_trial))
    trial_users['converted_30d']=trial_users.first_full.between(trial_users.first_trial,trial_users.first_trial+pd.Timedelta(days=30))
    cohort=trial_users[trial_users.eligible_30d].groupby('cohort').agg(Users=('eligible_30d','size'),Converted30d=('converted_30d','sum')).reset_index()
    cohort['Rate30d']=cohort.Converted30d/cohort.Users
    save(cohort,'02_когорты_триала.csv')
    save(orders.groupby(['trial','status']).size().rename('Orders').reset_index(),'03_статусы_заказов.csv')
    save(orders.groupby(['provider_id','trial','status']).size().rename('Orders').reset_index(),'04_заказы_по_провайдерам.csv')

    # Сопоставление заказа и транзакции, без копирования платёжных реквизитов.
    tx_completed=set(transactions.loc[transactions.status=='completed','order_id'])
    paid_ids=set(paid_positive.id)
    marker_only=int((users.trial_marker.notna()&users.order_trial.isna()).sum())
    order_only=int((users.trial_marker.isna()&users.order_trial.notna()).sum())
    summary={'users':len(users),'devices':len(devices),'orders':len(orders),'subscriptions':len(subs),'transactions':len(transactions),
        'cutoff_utc':str(cutoff),'users_trial_marker':int(users.trial_marker.notna().sum()),'trial_paid_orders':len(trials),
        'trial_users_combined':len(trial_users),'trial_users_marker_only':marker_only,'trial_users_order_only':order_only,
        'paid_positive_orders':len(paid_positive),'confirmed_paid_orders':len(paid),'full_paid_orders':len(full),'full_buyers':len(buyers),
        'full_buyers_missing_from_users':len(set(first_full.index)-set(users.index)),
        'negative_purchase_delays':int((buyers.days_since_registration<0).sum()),
        'buyer_groups':conversion.to_dict('records'),'registration_delay_quantiles':buyers.days_since_registration.quantile([.25,.5,.75,.9]).to_dict(),
        'trial_delay_quantiles':buyers.loc[buyers.trial_before,'days_since_trial'].quantile([.25,.5,.75,.9]).to_dict(),
        'eligible_trial_30d':int(trial_users.eligible_30d.sum()),
        'converted_trial_30d':int((trial_users.eligible_30d&trial_users.converted_30d).sum()),
        'paid_orders_without_completed_transaction':len(paid_ids-tx_completed),
        'completed_transaction_without_paid_order':len(tx_completed-paid_ids),
        'paid_orders_missing_subscription':len(paid_ids-set(subs.order_id)),
        'subscriptions_without_paid_order':len(set(subs.order_id)-paid_ids)}
    users.to_pickle(root/'user_analysis.pkl')
    buyers.to_pickle(root/'buyer_analysis.pkl')
    print('Purchase analysis:',json.dumps(summary,ensure_ascii=False),flush=True)

    # Формат UUID/16 hex — только кандидат на устойчивый ключ. Совпадение не доказывает общее физическое устройство.
    normalized_identifier=devices.device_identifier.str.strip('{}').str.lower()
    valid=normalized_identifier.str.fullmatch(r'(?:[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}|[a-f0-9]{16})')&~normalized_identifier.isin(['0000000000000000','00000000-0000-0000-0000-000000000000'])
    valid_devices=devices[valid].copy()
    valid_devices['device_key']=valid_devices.client_type+'|'+normalized_identifier[valid]
    device_keys=valid_devices.set_index('id').device_key
    summary['devices_with_usable_identifier']=len(valid_devices)
    summary['logical_device_keys']=valid_devices.device_key.nunique()
    trial_index=trial_users.first_trial
    parts=[];sessions_count=0;all_sessions_with_device=0;first_session_parts=[]
    relevant_users=set(trial_users.index)|set(buyers.index)
    with ZipFile(os.environ['CASE3_ARCHIVE']) as z:
        schema=z.read('db/db_structure/sessions.csv').decode('utf-8-sig').splitlines()[0].split(';')
        with z.open('db/sessions.csv') as f:
            for chunk in pd.read_csv(f,sep=';',names=schema,header=None,usecols=['user_id','device_id','created_at'],dtype=str,keep_default_na=False,chunksize=250000):
                sessions_count+=len(chunk)
                all_sessions_with_device+=int(chunk.device_id.isin(device_keys.index).sum())
                observed=chunk[chunk.user_id.isin(relevant_users)].copy()
                observed['session_time']=dt(observed.created_at)
                first_session_parts.append(observed.groupby('user_id').session_time.min())
                c=chunk[chunk.user_id.isin(trial_index.index)&chunk.device_id.isin(device_keys.index)].copy()
                c['session_time']=dt(c.created_at);c['trial_time']=c.user_id.map(trial_index)
                c['near_trial']=c.session_time.between(c.trial_time-pd.Timedelta(days=1),c.trial_time+pd.Timedelta(days=3))
                c['device_key']=c.device_id.map(device_keys)
                parts.append(c.groupby(['device_key','user_id']).agg(near_trial=('near_trial','max')).reset_index())
    first_sessions=pd.concat(first_session_parts).groupby(level=0).min()
    users['first_session']=first_sessions
    users.to_pickle(root/'user_analysis.pkl')
    buyers['first_session']=first_sessions
    buyers['days_since_session']=(buyers.first_full-buyers.first_session).dt.total_seconds()/86400
    buyers.to_pickle(root/'buyer_analysis.pkl')
    session_valid=buyers.days_since_session.ge(0)
    summary['buyers_with_session_before_purchase']=int(session_valid.sum())
    summary['buyers_session_after_purchase']=int(buyers.days_since_session.lt(0).sum())
    summary['buyers_without_session']=int(buyers.first_session.isna().sum())
    summary['session_delay_quantiles']=buyers.loc[session_valid,'days_since_session'].quantile([.25,.5,.75,.9]).to_dict()
    session_medians=buyers[session_valid].groupby('group').days_since_session.median()
    session_counts=buyers[session_valid].groupby('group').size()
    conversion['BuyersWithValidSession']=conversion['group'].map(session_counts)
    conversion['MedianDaysFromFirstSession']=conversion['group'].map(session_medians)
    save(conversion,'01_путь_к_покупке.csv')
    summary['buyer_groups']=conversion.to_dict('records')
    links=pd.concat(parts,ignore_index=True).groupby(['device_key','user_id']).near_trial.max().reset_index()
    links=links.merge(trial_users[['first_trial','registered','first_full']],left_on='user_id',right_index=True,how='left')
    links['first_session']=links.user_id.map(first_sessions)
    links['new_account']=((links.first_trial-links.first_session).dt.total_seconds()/86400).between(0,1)
    links.to_pickle(root/'trial_device_links.pkl')
    near=links[links.near_trial].copy()
    rows=[]
    for key,g in near.groupby('device_key'):
        g=g.sort_values('first_trial');gaps=g.first_trial.diff().dt.total_seconds()/3600
        close=gaps.between(48,96)&g.new_account
        chain=bool((close&close.shift(1,fill_value=False)).any())
        rows.append({'DeviceAlias':anon(key),'TrialAccounts':len(g),'FirstSessionsWithin1Day':int(g.new_account.sum()),
            'Gaps48to96Hours':int(close.sum()),'ThreeAccountChain':chain,
            'FirstTrialUTC':str(g.first_trial.min()),'LastTrialUTC':str(g.first_trial.max()),
            'MinGapHours':float(gaps.min()) if len(g)>1 else None})
    device_stats=pd.DataFrame(rows)
    save(device_stats[device_stats.TrialAccounts>=2].sort_values(['ThreeAccountChain','TrialAccounts'],ascending=False),'05_повторные_триалы_по_устройствам.csv')
    summary.update({'sessions':sessions_count,'sessions_with_identifiable_device':all_sessions_with_device,
        'trial_users_linked_any_session':links.user_id.nunique(),'trial_users_linked_near_trial':near.user_id.nunique(),
        'trial_devices_near_trial':len(device_stats),'devices_at_least_2_trial_accounts':int((device_stats.TrialAccounts>=2).sum()),
        'devices_at_least_3_trial_accounts':int((device_stats.TrialAccounts>=3).sum()),
        'devices_three_account_chain':int(device_stats.ThreeAccountChain.sum()),
        'devices_sequential_48_96h':int((device_stats.Gaps48to96Hours>0).sum()),
        'max_trial_accounts_on_device':int(device_stats.TrialAccounts.max())})
    build_like=devices.device_identifier.str.fullmatch(r'[A-Za-z0-9]{3,5}\.\d{6}\.\d{3}(?:\.[A-Za-z0-9]+)*')
    summary['devices_blank_identifier']=int(devices.device_identifier.eq('').sum())
    summary['devices_build_like_identifier']=int(build_like.sum())
    top_build=devices[build_like].groupby('device_identifier').agg(DeviceRows=('id','size'),Users=('user_id','nunique'),Brands=('brand','nunique')).sort_values('Users',ascending=False).head(10).reset_index()
    save(top_build,'08_неуникальные_коды_устройств.csv')
    print('Device analysis:',json.dumps({k:v for k,v in summary.items() if 'device' in k or 'session' in k},ensure_ascii=False),flush=True)

    # Для рекламы берётся последний полный период: 1–28 сентября 2026, даты в исходной таблице.
    database=sqlite3.connect(root/'ad_daily.sqlite')
    database.execute('DROP TABLE IF EXISTS daily')
    database.execute('CREATE TABLE daily(user_id TEXT,day TEXT,n INTEGER,PRIMARY KEY(user_id,day)) WITHOUT ROWID')
    total=0;period_rows=0;min_date='9999';max_date=''
    with ZipFile(os.environ['CASE3_ARCHIVE']) as z:
        with z.open('db/adv_view_history.csv') as f:
            for chunk in pd.read_csv(f,sep=';',header=None,names=['id','user_id','created_at'],usecols=['user_id','created_at'],dtype=str,keep_default_na=False,chunksize=300000):
                total+=len(chunk);min_date=min(min_date,chunk.created_at.min());max_date=max(max_date,chunk.created_at.max())
                c=chunk[(chunk.created_at>='2026-09-01')&(chunk.created_at<'2026-09-29')].copy()
                period_rows+=len(c);c['day']=c.created_at.str[:10]
                groups=c.groupby(['user_id','day']).size()
                database.executemany('INSERT INTO daily VALUES (?,?,?) ON CONFLICT(user_id,day) DO UPDATE SET n=n+excluded.n',[(u,d,int(n)) for (u,d),n in groups.items()])
                database.commit()
    ads=pd.read_sql_query('SELECT * FROM daily',database);database.close()
    ads['has_paid_full_ever']=ads.user_id.isin(first_full.index)
    distribution=ads.groupby('n').agg(UserDays=('user_id','size')).reset_index().rename(columns={'n':'RecordedViewsPerUserDay'})
    save(distribution,'06_распределение_просмотров_рекламы.csv')
    daily=ads.groupby('day').agg(RecordedViews=('n','sum'),Users=('user_id','nunique')).reset_index()
    save(daily,'07_реклама_по_дням.csv')
    assert ads.n.sum()==period_rows
    summary.update({'advert_events_all':total,'advert_date_min':min_date,'advert_date_max':max_date,
        'advert_period_events':period_rows,'advert_period_users':ads.user_id.nunique(),'advert_period_user_days':len(ads),
        'advert_user_days_3plus':int((ads.n>=3).sum()),'advert_user_days_5plus':int((ads.n>=5).sum()),
        'advert_max_per_user_day':int(ads.n.max()),'advert_view_userday_quantiles':ads.n.quantile([.25,.5,.75,.9,.95,.99]).to_dict()})
    (root/'business_summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2,allow_nan=True),encoding='utf-8')
    print('Business calculations done',flush=True)


def scan_logs():
    import os
    """Читает клиентские .log из каждого пакета. VPN access/error не сканируются."""
    from pathlib import Path
    from zipfile import ZipFile,BadZipFile
    from collections import Counter,defaultdict
    import io,re,json,hashlib,sys
    import pandas as pd
    sys.stdout.reconfigure(encoding='utf-8')
    root=Path(os.environ['CASE3_WORK'])
    header=re.compile(r'^\[([^\]\r\n]{1,80})\][ \t]+\S+[ \t]+(\d{4}-\d\d-\d\dT[^ \t\r\n]+)[ \t]+\[([A-Z])\][ \t]+([^\r\n]*)',re.M)
    seen_files=set();seen_events=set();stats=Counter();messages=Counter();fields=Counter();versions=Counter();statuses=Counter();endpoints=Counter()
    events=[];network=[];members=[];failures=[];field_paths=set();network_users=defaultdict(set)
    with ZipFile(root/'logs.zip') as outer:
        packages=[x for x in outer.infolist() if x.filename.endswith('.zip')]
        for pi,item in enumerate(packages):
            uid=item.filename.split('/')[1]
            try:
                with ZipFile(io.BytesIO(outer.read(item))) as z:
                    for entry in z.infolist():
                        if entry.is_dir():continue
                        stats['inner_files']+=1;stats['inner_bytes']+=entry.file_size
                        if not entry.filename.lower().endswith('.log'):continue
                        stats['app_files']+=1;stats['app_bytes']+=entry.file_size
                        raw=z.read(entry);fingerprint=hashlib.sha256(raw).hexdigest()
                        if (uid,fingerprint) in seen_files:
                            stats['duplicate_app_files']+=1;continue
                        seen_files.add((uid,fingerprint))
                        text=raw.decode('utf-8',errors='replace')
                        matches=list(header.finditer(text))
                        vm=re.search(r'Running on ([^;]+); OS version ([^;]+); App version ([^\r\n]+)',text)
                        platform,version=(vm.group(1),vm.group(3)) if vm else ('unknown','unknown')
                        versions[(platform,version)]+=1
                        members.append({'package':item.filename,'user_id':uid,'file':entry.filename,'bytes':len(raw),'events':len(matches),'platform':platform,'version':version})
                        for j,m in enumerate(matches):
                            category,timestamp,level,message=m.groups()
                            lower=message.lower()
                            stats['parsed_events']+=1
                            interesting=level=='E' or category=='Dio App Request' or any(k in lower for k in ['app resumed','timelimitreached','trafficlimit','traffic_limit','traffic limit','realtime disconnect received','onadfailed','ad failed','connection was refused'])
                            if not interesting:continue
                            body=text[m.end():matches[j+1].start() if j+1<len(matches) else len(text)]
                            key=hashlib.md5((uid+'|'+m.group(0)+'|'+body).encode()).digest()
                            if key in seen_events:stats['duplicate_events']+=1;continue
                            seen_events.add(key);stats['unique_events']+=1
                            if level=='E':
                                clean=re.sub(r'https?://\S+','[URL]',message)
                                clean=re.sub(r'\b\d+(?:\.\d+)*\b','N',clean)
                                messages[(category,clean[:180])]+=1
                            if category=='Dio App Request' and message in ('Network response','Network Exception'):
                                status=re.search(r'^Status code:\s*([^\r\n]+)',body,re.M)
                                path=re.search(r'^Path:\s*([^\r\n]+)',body,re.M)
                                err=re.search(r'^ErrorType:\s*([^\r\n]+)',body,re.M)
                                status=status.group(1).strip() if status else ''
                                path=path.group(1).strip().split('?')[0] if path else ''
                                path=re.sub(r'/\d+(?=/|$)','/{id}',path)
                                status_key='exception' if message=='Network Exception' else 'response'
                                statuses[(status_key,status)]+=1
                                endpoints[(status_key,path)]+=1
                                network_users[(status_key,status)].add(uid)
                                if status_key=='exception' or (status.isdigit() and int(status)>=400):
                                    network.append({'user_id':uid,'timestamp':timestamp,'kind':status_key,'path':path,'status':status,'error_type':err.group(1) if err else '', 'version':version,'platform':platform})
                                if path not in field_paths and status_key=='response':
                                    field_paths.add(path)
                                    for fld in re.findall(r'(?<![A-Za-z0-9_])["\']?([A-Za-z_][A-Za-z0-9_]{0,80})["\']?\s*:',body):
                                        if any(word in fld.lower() for word in ['traffic','bytes','limit']):fields[fld]+=1
                            labels=[]
                            if 'app resumed' in lower:labels.append('resume_error' if level=='E' else 'resume')
                            if 'timelimitreached' in lower:labels.append('time_limit')
                            if 'trafficlimit' in lower or 'traffic_limit' in lower or 'traffic limit' in lower:labels.append('traffic_limit')
                            if 'realtime disconnect received' in lower:labels.append('realtime_disconnect')
                            if 'onadfailed' in lower or 'ad failed' in lower or ('ad' in category.lower() and level=='E'):labels.append('advert_error')
                            if 'connection was refused' in lower:labels.append('refused')
                            if labels:
                                # Только техническая первая строка, без содержимого HTTP и профилей.
                                clean=re.sub(r'\b[a-f0-9]{8}-[a-f0-9-]{27,}\b','[ID]',message,flags=re.I)
                                events.append({'user_id':uid,'timestamp':timestamp,'category':category,'level':level,'labels':'|'.join(labels),'message':clean[:350],'version':version,'platform':platform})
            except (BadZipFile,RuntimeError,UnicodeError) as e:
                failures.append({'package':item.filename,'error':str(e)[:200]})
            if (pi+1)%25==0:print('Scanned',pi+1,'/',len(packages),'unique selected app events',stats['unique_events'],flush=True)
    pd.DataFrame(events).to_pickle(root/'log_events.pkl')
    pd.DataFrame(network).to_pickle(root/'network_events.pkl')
    pd.DataFrame(members).to_pickle(root/'log_members.pkl')
    result={'stats':dict(stats),'packages':len(packages),'users':len({x.filename.split('/')[1] for x in packages}),
        'errors':[{'category':k[0],'message':k[1],'count':n} for k,n in messages.most_common(40)],
        'fields':fields.most_common(40),'versions':[{'platform':k[0],'version':k[1],'files':n} for k,n in versions.most_common(25)],
        'statuses':[{'kind':k[0],'status':k[1],'count':n,'users':len(network_users[k])} for k,n in statuses.most_common()],
        'endpoints':[{'kind':k[0],'path':k[1],'count':n} for k,n in endpoints.most_common(30)],'failures':failures}
    (root/'log_scan.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(result,ensure_ascii=False),flush=True)


def summarize_logs():
    import os
    from pathlib import Path
    import json, hashlib, re
    import pandas as pd

    root=Path(os.environ['CASE3_WORK'])
    out=Path(os.environ['CASE3_OUT'])
    scan=json.loads((root/'log_scan.json').read_text(encoding='utf-8'))
    events=pd.read_pickle(root/'log_events.pkl')
    network=pd.read_pickle(root/'network_events.pkl')
    members=pd.read_pickle(root/'log_members.pkl')
    users=pd.read_pickle(root/'users.pkl')
    def save(df,name):df.to_csv(out/name,index=False,encoding='utf-8-sig')
    labels=[]
    for label in ['resume','resume_error','time_limit','realtime_disconnect']:
        frame=events[events.labels.str.split('|').map(lambda x:label in x)]
        labels.append({'Pattern':label,'Events':len(frame),'Users':frame.user_id.nunique()})
    save(pd.DataFrame(labels),'09_события_журналов.csv')
    save(pd.DataFrame(scan['statuses']),'10_ответы_и_ошибки_сети.csv')
    save(network.groupby(['path','status','error_type']).agg(Events=('user_id','size'),Users=('user_id','nunique')).reset_index(),'11_ошибки_по_методам.csv')
    resume_errors=events[events.labels.eq('resume_error')].copy()
    time_limit=events[events.labels.str.contains('time_limit',regex=False)]
    # Пример из одной учётной записи и одного периода; первая строка ошибки сама указывает на возобновление приложения.
    examples=[]
    for platform,g in resume_errors.groupby('platform'):
        if platform=='unknown':continue
        row=g.sort_values('timestamp').iloc[len(g)//2]
        nearby=events[(events.user_id==row.user_id)&(events.timestamp>=row.timestamp[:19])&(events.timestamp<=row.timestamp[:19]+'999')]
        examples.append({'UserAlias':hashlib.sha256(('case3|'+row.user_id).encode()).hexdigest()[:12],
                         'TimestampAsLogged':row.timestamp,'Platform':platform,'Version':row.version,
                         'Message':row.message})
    save(pd.DataFrame(examples),'12_примеры_ошибок_при_возврате.csv')
    traffic_values=events.message.str.extract(r'Traffic info changed: (\d+|null) bytes limit, (\d+) bytes used')
    traffic=events[traffic_values[1].notna()][['user_id','timestamp']].copy()
    traffic['LimitBytes']=pd.to_numeric(traffic_values.loc[traffic.index,0],errors='coerce')
    traffic['UsedBytes']=pd.to_numeric(traffic_values.loc[traffic.index,1])
    traffic['Day']=traffic.timestamp.str[:10]
    traffic_by_limit=traffic.groupby('LimitBytes',dropna=False).agg(Snapshots=('user_id','size'),Users=('user_id','nunique'),MedianUsedBytes=('UsedBytes','median'),MaxUsedBytes=('UsedBytes','max')).reset_index()
    save(traffic_by_limit,'13_показания_трафика_по_лимитам.csv')
    ad_failure=events[events.message.str.contains(r'Ad failed to load|ad failed to load|AdLoadFailedException',regex=True)]
    quota=events[events.message.str.contains('Realtime disconnect received',regex=False)&events.message.str.contains('trafficLimitReached',regex=False)]
    quota_unique=quota.drop_duplicates(['user_id','timestamp','message'])
    labels.extend([
        {'Pattern':'traffic_disconnect_message','Events':len(quota_unique),'Users':quota_unique.user_id.nunique()},
        {'Pattern':'ad_load_failure_message','Events':len(ad_failure),'Users':ad_failure.user_id.nunique()}])
    save(pd.DataFrame(labels),'09_события_журналов.csv')
    resume_events=events[events.labels.eq('resume')].copy()
    resume_events['dt']=pd.to_datetime(resume_events.timestamp,format='mixed')
    resume_errors['dt']=pd.to_datetime(resume_errors.timestamp,format='mixed')
    # Сопоставляем только события одного аккаунта, а пример затем проверяем в одном исходном файле.
    matched=pd.merge_asof(resume_errors.sort_values('dt'),resume_events[['user_id','dt','message']].sort_values('dt'),on='dt',by='user_id',direction='backward',tolerance=pd.Timedelta(seconds=10),suffixes=('','_resume'))
    matched=matched[matched.message_resume.notna()]
    sequence=matched[matched.platform=='Os.android'].sort_values('dt').iloc[len(matched[matched.platform=='Os.android'])//2]
    result_extra={'traffic_snapshots':len(traffic),'traffic_users':traffic.user_id.nunique(),'traffic_nonzero_snapshots':int((traffic.UsedBytes>0).sum()),'traffic_snapshot_date_min':traffic.timestamp.min(),'traffic_snapshot_date_max':traffic.timestamp.max(),
        'traffic_limit_default_snapshots':int(traffic.LimitBytes.eq(524288000).sum()),
        'traffic_nonzero_quantiles_bytes':traffic.loc[traffic.UsedBytes>0,'UsedBytes'].quantile([.25,.5,.75,.9]).to_dict(),
        'traffic_max_used_bytes':int(traffic.UsedBytes.max()),'traffic_disconnect_messages':len(quota_unique),'traffic_disconnect_users':quota_unique.user_id.nunique(),
        'ad_load_failure_messages':len(ad_failure),'ad_load_failure_users':ad_failure.user_id.nunique(),
        'resume_errors_after_resume_within10s':len(matched),'resume_errors_after_resume_users':matched.user_id.nunique()}
    (root/'sequence_internal.json').write_text(json.dumps(sequence.drop('dt').to_dict(),ensure_ascii=False),encoding='utf-8')
    save(ad_failure.groupby('platform').agg(Messages=('user_id','size'),Users=('user_id','nunique')).reset_index(),'14_ошибки_загрузки_рекламы.csv')
    result={'patterns':labels,'users_matched_database':int(members.user_id.isin(users.id).groupby(members.user_id).any().sum()),
            'log_files_after_dedup':len(members),'selected_event_min':events.timestamp.min(),'selected_event_max':events.timestamp.max(),
            'resume_error_messages':resume_errors.message.value_counts().head(5).to_dict(),
            'resume_error_platforms':resume_errors.groupby('platform').agg(Events=('user_id','size'),Users=('user_id','nunique')).reset_index().to_dict('records'),
            'time_limit_platforms':time_limit.groupby('platform').agg(Events=('user_id','size'),Users=('user_id','nunique')).reset_index().to_dict('records'),
            'examples':examples,**result_extra}
    (root/'log_summary.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(result,ensure_ascii=False,indent=2))


def check_examples():
    import os
    from pathlib import Path
    from zipfile import ZipFile
    import pandas as pd,json,io,re,hashlib
    root=Path(os.environ['CASE3_WORK'])
    out=Path(os.environ['CASE3_OUT'])
    target=json.loads((root/'sequence_internal.json').read_text(encoding='utf-8'))
    members=pd.read_pickle(root/'log_members.pkl')
    members=members[members.user_id.eq(target['user_id'])]
    header=re.compile(r'^\[([^\]\r\n]{1,80})\][ \t]+\S+[ \t]+(\d{4}-\d\d-\d\dT[^ \t\r\n]+)[ \t]+\[([A-Z])\][ \t]+([^\r\n]*)',re.M)
    found=False
    with ZipFile(root/'logs.zip') as outer:
        for pack,g in members.groupby('package'):
            with ZipFile(io.BytesIO(outer.read(pack))) as z:
                for name in g.file:
                    text=z.read(name).decode('utf-8',errors='replace')
                    if target['timestamp'] not in text:continue
                    matches=[m.groups() for m in header.finditer(text)]
                    idx=next((i for i,m in enumerate(matches) if m[1]==target['timestamp'] and 'app resumed' in m[3]),None)
                    if idx is None:continue
                    t=pd.Timestamp(target['timestamp'])
                    allowed={'ProfileRefreshManager','ProfilePollingService','Dio App Request','Dio Retry','LifecycleService'}
                    result=[]
                    for category,ts,level,message in matches[max(0,idx-60):idx+1]:
                        if category in allowed and pd.Timedelta(0)<=t-pd.Timestamp(ts)<=pd.Timedelta(seconds=10):
                            result.append({'TimeAsLogged':ts,'Category':category,'Level':level,'Message':message})
                    pd.DataFrame(result).to_csv(out/'15_пример_последовательности_ошибки.csv',index=False,encoding='utf-8-sig')
                    print('Same source file, platform',target['platform'],'version',target['version']);print(json.dumps(result,ensure_ascii=False,indent=2))
                    found=True;break
            if found:break
    assert found
    links=pd.read_pickle(root/'trial_device_links.pkl')
    links=links[links.near_trial].copy()
    links['DeviceAlias']=links.device_key.map(lambda s:hashlib.sha256(('case3|'+s).encode()).hexdigest()[:12])
    sample=links[links.DeviceAlias.eq('95584a67e9f4')].sort_values('first_trial')
    output=pd.DataFrame({'DeviceAlias':sample.DeviceAlias,'Account':['A','B','C'],'TrialStartUTC':sample.first_trial,
                         'FirstSessionUTC':sample.first_session,'GapHours':sample.first_trial.diff().dt.total_seconds()/3600})
    output.to_csv(out/'16_пример_повторных_триалов.csv',index=False,encoding='utf-8-sig')
    print(output.to_string(index=False))


def verify():
    from pathlib import Path
    import os,json
    import pandas as pd
    root=Path(os.environ['CASE3_WORK']);out=Path(os.environ['CASE3_OUT'])
    s=json.loads((root/'business_summary.json').read_text(encoding='utf-8'))
    l=json.loads((root/'log_summary.json').read_text(encoding='utf-8'))
    scan=json.loads((root/'log_scan.json').read_text(encoding='utf-8'))
    read=lambda n:pd.read_csv(out/n)
    buyers=read('01_путь_к_покупке.csv')
    assert buyers.Buyers.sum()==s['full_buyers']
    assert abs(buyers.ShareOfBuyers.sum()-1)<1e-10
    cohorts=read('02_когорты_триала.csv')
    assert cohorts.Users.sum()==s['eligible_trial_30d']
    assert cohorts.Converted30d.sum()==s['converted_trial_30d']
    assert (cohorts.Converted30d<=cohorts.Users).all()
    ads=read('06_распределение_просмотров_рекламы.csv')
    assert ads.UserDays.sum()==s['advert_period_user_days']
    assert (ads.RecordedViewsPerUserDay*ads.UserDays).sum()==s['advert_period_events']
    assert read('07_реклама_по_дням.csv').RecordedViews.sum()==s['advert_period_events']
    devices=read('05_повторные_триалы_по_устройствам.csv')
    assert devices.DeviceAlias.is_unique
    assert len(devices)==s['devices_at_least_2_trial_accounts']
    assert devices.ThreeAccountChain.sum()==s['devices_three_account_chain']
    assert not scan['failures']
    assert l['users_matched_database']==scan['users']
    assert l['log_files_after_dedup']+scan['stats']['duplicate_app_files']==scan['stats']['app_files']
    b=pd.read_pickle(root/'buyer_analysis.pkl')
    near=int(b.loc[b.trial_before,'days_since_trial'].between(3,3+10/1440).sum())
    rows=[{'Metric':k,'Value':v} for k,v in s.items() if isinstance(v,(int,float,str))]
    rows += [{'Metric':'logs_'+k,'Value':v} for k,v in l.items() if isinstance(v,(int,float,str))]
    rows += [{'Metric':'logs_'+k,'Value':v} for k,v in scan['stats'].items()]
    rows += [{'Metric':'log_packages','Value':scan['packages']},{'Metric':'log_users','Value':scan['users']},{'Metric':'purchase_72h_to_72h10m','Value':near}]
    pd.DataFrame(rows).to_csv(out/'17_итоги_проверки.csv',index=False,encoding='utf-8-sig')
    print('Проверки пройдены: покупатели, когорты, реклама, устройства, полнота разбора архивов.')


def export_public_tables(cache, details, destination):
    """Пять небольших таблиц, соответствующих пяти гипотезам отчёта."""
    import json
    import pandas as pd
    s=json.loads((cache/'business_summary.json').read_text(encoding='utf-8'))
    logs=json.loads((cache/'log_summary.json').read_text(encoding='utf-8'))
    scan=json.loads((cache/'log_scan.json').read_text(encoding='utf-8'))
    destination.mkdir(parents=True,exist_ok=True)
    def metrics(name,rows):
        pd.DataFrame(rows,columns=['Показатель','Значение','Пояснение']).to_csv(destination/name,index=False,encoding='utf-8-sig')
    metrics('1_Повторные_триалы.csv',[
        ['Аккаунты с признаком триала',s['trial_users_combined'],'Минимум отметки trial_used_at и подтверждённой оплаты trial=t'],
        ['Аккаунты, сопоставленные с устройствами около триала',s['trial_users_linked_near_trial'],'Сессия в окне от -1 до +3 суток; доступны подходящие ключи устройства'],
        ['Проверенные ключи устройства',s['trial_devices_near_trial'],'client_type и идентификатор UUID или 16 hex; совпадение не доказывает общее физическое устройство'],
        ['Ключи с двумя и более триал-аккаунтами',s['devices_at_least_2_trial_accounts'],'Кандидаты для дополнительной проверки'],
        ['Ключи с тремя и более триал-аккаунтами',s['devices_at_least_3_trial_accounts'],'Кандидаты для дополнительной проверки'],
        ['Цепочки из трёх аккаунтов',s['devices_three_account_chain'],'Два соседних интервала 48-96 часов; первые сессии следующих аккаунтов за 0-24 часа до триала'],
        ['Максимум триал-аккаунтов на один ключ',s['max_trial_accounts_on_device'],'В пределах выбранной части данных']])
    purchases=pd.read_csv(details/'01_путь_к_покупке.csv').rename(columns={
        'group':'Путь к покупке','Buyers':'Аккаунты','MedianDaysFromTrial':'Медиана суток от триала',
        'ShareOfBuyers':'Доля покупателей','BuyersWithValidSession':'Аккаунты с корректным сроком от сессии',
        'MedianDaysFromFirstSession':'Медиана суток от первой сессии'})
    purchases.to_csv(destination/'2_Покупки.csv',index=False,encoding='utf-8-sig')
    buyers=pd.read_pickle(cache/'buyer_analysis.pkl')
    after_trial=buyers.loc[buyers.trial_before,'days_since_trial']
    metrics('3_Переход_с_триала.csv',[
        ['Покупатели после триала',len(after_trial),'Подтверждённая обычная покупка не раньше первого признака триала'],
        ['Медиана суток от триала до покупки',after_trial.median(),'Только покупатели после триала'],
        ['Покупка между 72 часами и 72 часами 10 минутами',int(after_trial.between(3,3+10/1440).sum()),'Только покупатели после триала; не доказательство ручного решения купить'],
        ['Триалы с полными 30 днями наблюдения',s['eligible_trial_30d'],'На 29.09.2026 00:00 UTC; покупки до триала исключены'],
        ['Из них купили за 30 дней',s['converted_trial_30d'],'Первая подтверждённая покупка обычного тарифа'],
        ['Доля купивших за 30 дней',s['converted_trial_30d']/s['eligible_trial_30d'],'Доля от 0 до 1']])
    metrics('4_Реклама_и_трафик.csv',[
        ['Начало периода рекламы','2026-09-01','Даты как в исходной таблице'],
        ['Конец периода рекламы','2026-09-28','Включительно'],
        ['Записи о просмотрах рекламы',s['advert_period_events'],'Не обязательно успешная выдача бонуса'],
        ['Аккаунты с просмотром',s['advert_period_users'],'Уникальные аккаунты за период'],
        ['Дни с просмотрами по аккаунтам',s['advert_period_user_days'],'Одна единица: аккаунт и день, когда был хотя бы один просмотр'],
        ['Медиана просмотров за такой день',s['advert_view_userday_quantiles']['0.5'],'Дни без просмотров не входят'],
        ['Дни с тремя и более просмотрами',s['advert_user_days_3plus'],'Количество сочетаний аккаунт-день'],
        ['Доля дней с тремя и более просмотрами',s['advert_user_days_3plus']/s['advert_period_user_days'],'Доля от 0 до 1'],
        ['Дни с пятью и более просмотрами',s['advert_user_days_5plus'],'Количество сочетаний аккаунт-день'],
        ['Доля дней с пятью и более просмотрами',s['advert_user_days_5plus']/s['advert_period_user_days'],'Доля от 0 до 1'],
        ['Снимки счётчика трафика',logs['traffic_snapshots'],'Накопленный расход; повторные снимки не складываются'],
        ['Аккаунты со снимками счётчика',logs['traffic_users'],'Выборка инцидентов не представляет весь сервис'],
        ['Снимки с ненулевым расходом',logs['traffic_nonzero_snapshots'],'Количество сообщений со счётчиком'],
        ['Снимки с лимитом 524288000 байт',logs['traffic_limit_default_snapshots'],'500 МиБ'],
        ['Первый снимок',logs['traffic_snapshot_date_min'],'Время клиента'],
        ['Последний снимок',logs['traffic_snapshot_date_max'],'Время клиента']])
    patterns={r['Pattern']:r for r in logs['patterns']}
    pd.DataFrame([
        ['Архивы в выборке',scan['packages'],scan['users'],'В первой числовой колонке архивы, а не сообщения'],
        ['Ошибка при возврате в приложение',patterns['resume_error']['Events'],patterns['resume_error']['Users'],'Сообщения после удаления копий и одинаковых событий'],
        ['Ошибка в течение 10 секунд после сообщения о возврате',logs['resume_errors_after_resume_within10s'],logs['resume_errors_after_resume_users'],'Временная связь, не доказательство причины'],
        ['Неудачная загрузка рекламы',logs['ad_load_failure_messages'],logs['ad_load_failure_users'],'Один сбой может дать несколько сообщений'],
        ['Отключение по лимиту трафика',logs['traffic_disconnect_messages'],logs['traffic_disconnect_users'],'Причина trafficLimitReached; возможны сообщения из разных компонентов']
    ],columns=['Наблюдение','Сообщений или архивов','Аккаунтов','Пояснение']).to_csv(destination/'5_Ошибки.csv',index=False,encoding='utf-8-sig')


def main():
    base=Path(__file__).resolve().parent
    parser=argparse.ArgumentParser()
    parser.add_argument('archive',type=Path,help='Путь к исходному db.zip')
    parser.add_argument('--work',type=Path,default=base/'_cache')
    parser.add_argument('--out',type=Path,default=base/'_расчёт')
    parser.add_argument('--reuse-logs',action='store_true',help='Повторно использовать готовый разбор журналов того же архива')
    args=parser.parse_args()
    source=args.archive.resolve();cache=args.work.resolve();destination=args.out.resolve()
    if not source.is_file():parser.error('Не найден db.zip')
    details=destination/'подробности'
    cache.mkdir(parents=True,exist_ok=True);details.mkdir(parents=True,exist_ok=True)
    os.environ.update(CASE3_ARCHIVE=str(source),CASE3_WORK=str(cache),CASE3_OUT=str(details))
    stages=[profile,extract_logs,compute]
    if not args.reuse_logs:stages.append(scan_logs)
    stages.extend([summarize_logs,check_examples,verify])
    for stage in stages:
        print('Запуск:',stage.__name__,flush=True)
        stage();gc.collect()
    export_public_tables(cache,details,destination)
    print('Готово:',destination)

if __name__=='__main__':main()
