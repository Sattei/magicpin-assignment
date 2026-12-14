import copy
import json
from pathlib import Path
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from app.config import settings
from app.main import app
from app.database import get_conversation, get_context, save_conversations
from app.services.message_composer import prepare_fallback
from app.services.validator import validate_message
from app.services.decision_engine import has_consent

ROOT = Path(__file__).resolve().parents[1]
NOW = "2026-04-26T10:30:00Z"
DT = datetime.fromisoformat(NOW.replace('Z','+00:00'))

def load(name, key):
    return json.loads((ROOT / 'dataset' / name).read_text())[key]

CATS = {d['slug']:d for d in [json.loads(p.read_text()) for p in (ROOT/'dataset/categories').glob('*.json')]}
MERCHANTS = {d['merchant_id']:d for d in load('merchants_seed.json','merchants')}
CUSTOMERS = {d['customer_id']:d for d in load('customers_seed.json','customers')}
TRIGGERS = load('triggers_seed.json','triggers')

def candidate(t):
    m = MERCHANTS[t['merchant_id']]
    return copy.deepcopy(dict(category=CATS[m['category_slug']], merchant=m, trigger=t, customer=CUSTOMERS.get(t.get('customer_id'))))

def push(client, scope, payload, version=1):
    key = {'category':'slug','merchant':'merchant_id','customer':'customer_id','trigger':'id'}[scope]
    return client.post('/v1/context',json={'scope':scope,'context_id':payload[key],'version':version,'payload':payload})

@pytest.fixture
def client(tmp_path,monkeypatch):
    monkeypatch.setattr(settings,'database_path',str(tmp_path/'vera.db'))
    monkeypatch.setattr(settings,'composer_mode','offline')
    monkeypatch.setattr(settings,'enforce_trigger_expiry',True)
    with TestClient(app) as c:
        for scope,rows in [('category',CATS.values()),('merchant',MERCHANTS.values()),('customer',CUSTOMERS.values()),('trigger',TRIGGERS)]:
            for row in rows: assert push(c,scope,row).status_code==200
        yield c

def tick(client,t,now=NOW):
    return client.post('/v1/tick',json={'now':now,'available_triggers':[t['id']]}).json()['actions']

def reply(client,a,text,turn=1,**extra):
    req=dict(conversation_id=a['conversation_id'],merchant_id=a['merchant_id'],customer_id=a['customer_id'],from_role='customer' if a['customer_id'] else 'merchant',message=text,received_at=NOW,turn_number=turn)
    req.update(extra)
    r=client.post('/v1/reply',json=req)
    assert r.status_code==200, r.text
    return r.json()

@pytest.mark.parametrize('trigger', TRIGGERS, ids=[t['id'] for t in TRIGGERS])
def test_seed_composition(trigger):
    c=candidate(trigger); a=prepare_fallback(c,DT); b=prepare_fallback(c,DT)
    assert a and b and a.action==b.action
    assert a.action.body and len(a.action.body.split()) < 146
    assert 'http://' not in a.action.body and 'https://' not in a.action.body
    assert a.action.send_as==('merchant_on_behalf' if c['customer'] else 'vera')
    assert a.action.suppression_key==trigger['suppression_key']
    if a.assistance: assert a.action.cta=='binary_yes_no'

@pytest.mark.parametrize('trigger',TRIGGERS,ids=[t['id'] for t in TRIGGERS])
def test_seed_api_and_dedup(client,trigger):
    a,=tick(client,trigger)
    assert tick(client,trigger)==[]
    conv=get_conversation(a['conversation_id'])
    assert len(conv['context_hash'])==64 and len(conv['prompt_version'])==12
    if conv['assistance']:
        result=reply(client,a,'Yes, please')
        assert result['action']=='send', result
        assert result['body']==conv['assistance']['body']
        assert reply(client,a,'Yes, please')==result
        assert reply(client,a,'Yes',2)['action']=='end'

def test_health_metadata(client):
    assert client.get('/v1/healthz').json()['contexts_loaded']=={'category':5,'merchant':10,'customer':15,'trigger':25}
    assert client.get('/v1/metadata').status_code==200

def test_update_and_stale(client):
    t=copy.deepcopy(TRIGGERS[3]); t['payload']['delta_pct']=-.23
    assert push(client,'trigger',t,2).status_code==200
    assert push(client,'trigger',TRIGGERS[3],1).status_code==409
    assert '23%' in tick(client,t)[0]['body']

def test_new_digest(client):
    t=copy.deepcopy(TRIGGERS[0]); cat=copy.deepcopy(CATS['dentists']); item={'id':'new-study','kind':'research','title':'New aligner survey','source':'Synthetic research bulletin','summary':'Survey reports 27% preference for evening consultations.'}
    cat['digest'].append(item); t['payload']={'top_item_id':item['id']}; t['id']='new-trigger'; t['suppression_key']='new-research'
    assert push(client,'category',cat,2).status_code==200
    assert push(client,'trigger',t).status_code==200
    body=tick(client,t)[0]['body']; assert '27%' in body and 'Synthetic research bulletin' in body

def test_missing_context(client):
    t=copy.deepcopy(TRIGGERS[0]);t['merchant_id']='not-loaded';t['id']='missing'
    assert push(client,'trigger',t).status_code==200 and tick(client,t)==[]

def test_expired(client):
    assert tick(client,TRIGGERS[0],'2027-01-01T00:00:00Z')==[]

def test_placeholder(client):
    t=copy.deepcopy(TRIGGERS[0]);t['payload']={'placeholder':True};t['id']='placeholder'
    assert push(client,'trigger',t).status_code==200 and tick(client,t)==[]

def test_no_consent(client):
    t=TRIGGERS[2]; u=copy.deepcopy(CUSTOMERS[t['customer_id']]);u['consent']['scope']=[]
    assert push(client,'customer',u,2).status_code==200 and tick(client,t)==[]

def test_revoked_consent_after_send(client):
    t=TRIGGERS[2];a,=tick(client,t);u=copy.deepcopy(CUSTOMERS[t['customer_id']]);u['consent']['revoked_at']=NOW
    assert push(client,'customer',u,2).status_code==200
    assert reply(client,a,'Yes')['action']=='end'

def test_wrong_owner(client):
    t=TRIGGERS[2]; u=copy.deepcopy(CUSTOMERS[t['customer_id']]);u['merchant_id']='different'
    assert push(client,'customer',u,2).status_code==200 and tick(client,t)==[]

def test_auto_reply_replay(client):
    a,=tick(client,TRIGGERS[21]);message='Thank you for contacting our clinic. Our team will respond shortly.'
    assert reply(client,a,message,1)['action']=='send'
    assert reply(client,a,message,2)['wait_seconds']==86400
    assert reply(client,a,message,3)['action']=='end'
    assert reply(client,a,message,4)['action']=='end'

def test_optout_suppresses_new_trigger(client):
    a,=tick(client,TRIGGERS[0]);assert reply(client,a,'STOP')['action']=='end'
    assert tick(client,TRIGGERS[1])==[]

def test_reject_and_offtopic(client):
    a,=tick(client,TRIGGERS[0]); r=reply(client,a,'Can you help me with GST filing?'); assert r['action']=='send' and 'outside' in r['body']
    assert reply(client,a,'No thanks',2)['action']=='end'

def test_wait(client):
    a,=tick(client,TRIGGERS[0]);assert reply(client,a,'Message me later')['action']=='wait'
    assert tick(client,TRIGGERS[1])==[]

def test_teardown(client):
    p=prepare_fallback(candidate(TRIGGERS[0]),DT)
    assert client.post('/v1/teardown').status_code==200
    assert save_conversations([p],DT)==[]
    assert sum(client.get('/v1/healthz').json()['contexts_loaded'].values())==0

def test_stale_prepared_message(client):
    t=TRIGGERS[3]; p=prepare_fallback(candidate(t),DT);t2=copy.deepcopy(t);t2['payload']['delta_pct']=-.37
    assert push(client,'trigger',t2,2).status_code==200
    assert save_conversations([p],DT)==[]
    assert '37%' in tick(client,t2)[0]['body']

def test_delegated_privacy(client):
    for t in (TRIGGERS[16],TRIGGERS[18]):
        a,=tick(client,t); name=CUSTOMERS[t['customer_id']]['identity']['name']
        assert name not in a['body']
        assert all(m not in a['body'].lower() for m in ('metformin','atorvastatin','telmisartan'))
        assert reply(client,a,'Yes')['action']=='send'

def test_llm_error_fallback(client,monkeypatch):
    from app.services.llm import LLMError
    import app.services.message_composer as mc
    async def failure(*args,**kwargs): raise LLMError('simulated failure')
    monkeypatch.setattr(settings,'composer_mode','legacy');monkeypatch.setattr(mc,'generate_json',failure)
    assert tick(client,TRIGGERS[0])

def test_llm_invalid_claim_fallback(client,monkeypatch):
    import app.services.message_composer as mc
    async def failure(*args,**kwargs): return {'body':'Your calls dropped 99% and we have a ₹98765 offer.','cta':'none','rationale':'invalid'}
    monkeypatch.setattr(settings,'composer_mode','legacy');monkeypatch.setattr(mc,'generate_json',failure)
    a,=tick(client,TRIGGERS[3]);assert '99%' not in a['body'] and '50%' in a['body']

def test_llm_success(client,monkeypatch):
    import app.services.message_composer as mc
    async def success(*args,**kwargs): return {'body':'Your calls fell 50% over 7 days. Your listing remains unverified. Reviewing listing details is a useful starting point.','cta':'none','rationale':'Specific drop and verification status'}
    monkeypatch.setattr(settings,'composer_mode','legacy');monkeypatch.setattr(mc,'generate_json',success)
    a,=tick(client,TRIGGERS[3]);assert 'useful starting point' in a['body'] and a['cta']=='binary_yes_no'

def test_blocked_does_not_consume_candidate_slot(client):
    a,=tick(client,TRIGGERS[0]); reply(client,a,'STOP')
    r=client.post('/v1/tick',json={'now':NOW,'available_triggers':[TRIGGERS[1]['id'],TRIGGERS[3]['id']]})
    assert [a['trigger_id'] for a in r.json()['actions']]==[TRIGGERS[3]['id']]

def test_invalid_context(client):
    assert client.post('/v1/context',json={'scope':'bad','context_id':'x','version':1,'payload':{}}).status_code==400
    assert client.post('/v1/context',json={'scope':'merchant','context_id':'wrong','version':1,'payload':next(iter(MERCHANTS.values()))}).status_code==400

def test_research_personalization():
    a=prepare_fallback(candidate(TRIGGERS[0]),DT).action.body;assert '124' in a and '2100' in a and '38%' in a and 'JIDA' in a

def test_seasonal_personalization():
    a=prepare_fallback(candidate(TRIGGERS[13]),DT).action.body;assert '245' in a and '30%' in a and 'retention' in a

def test_no_invented_promo_terms():
    a=prepare_fallback(candidate(TRIGGERS[9]),DT).action.body;assert 'Tue-Thu' in a and 'usual days' in a and '12%' not in a

def test_supply_alert_personalization():
    a=prepare_fallback(candidate(TRIGGERS[17]),DT).action.body;assert '240' in a and 'affected count is not yet known' in a and 'AT2024-1102' in a

def test_curiosity_reply(client):
    a,=tick(client,TRIGGERS[7]);r=reply(client,a,'Hair spa is most popular this week');assert r['action']=='send' and 'hair spa' in r['body'].lower()

def test_seed_offer_grounding():
    body=prepare_fallback(candidate(TRIGGERS[2]),DT).action.body
    assert '₹299' in body and '₹499' not in body

def test_context_snapshot_and_source(client):
    a,=tick(client,TRIGGERS[0]); row=get_conversation(a['conversation_id']);assert row['composition_source']=='fallback' and json.loads(row['context_snapshot'])==candidate(TRIGGERS[0])

def test_expanded_warmup(client,tmp_path):
    import subprocess,sys
    root=tmp_path/'expanded'
    subprocess.run([sys.executable,str(ROOT/'dataset/generate_dataset.py'),'--seed-dir',str(ROOT/'dataset'),'--out',str(root)],check=True,capture_output=True)
    client.post('/v1/teardown')
    for scope,folder in [('category','categories'),('merchant','merchants'),('customer','customers')]:
        for p in (root/folder).glob('*.json'):
            assert push(client,scope,json.loads(p.read_text())).status_code==200
    assert client.get('/v1/healthz').json()['contexts_loaded']=={'category':5,'merchant':50,'customer':200,'trigger':0}

def test_twenty_action_cap(client):
    # Synthetic variation of known valid context, using new recipient IDs.
    t=TRIGGERS[3]; ids=[]
    for i in range(25):
        m=copy.deepcopy(MERCHANTS[t['merchant_id']]);m['merchant_id']=f'cap-m-{i}'
        v=copy.deepcopy(t);v['id']=f'cap-t-{i}';v['merchant_id']=m['merchant_id']
        assert push(client,'merchant',m).status_code==200 and push(client,'trigger',v).status_code==200
        ids.append(v['id'])
    r=client.post('/v1/tick',json={'now':NOW,'available_triggers':ids})
    assert r.status_code==200 and len(r.json()['actions'])==20

def test_static_adapter():
    from bot import compose
    c=candidate(TRIGGERS[0]);assert compose(**c,now=DT)['body']
    c['trigger']['payload']={'placeholder':True};assert compose(**c,now=DT) is None


def test_customer_messages_use_context_and_preserve_sender():
    expected = {2: ('next recall', '₹299'), 6: ('skin-prep', 'saturday'), 14: ('57 days', '3 free trial classes'), 16: ("kids' yoga trial", '3 may'), 18: ('रिफिल', '28 apr')}
    for i, phrases in expected.items():
        action = prepare_fallback(candidate(TRIGGERS[i]), DT).action
        assert action.send_as == 'merchant_on_behalf' and action.customer_id == TRIGGERS[i]['customer_id']
        assert all(phrase.lower() in action.body.lower() for phrase in phrases), action.body

def test_match_day_deliverable():
    draft = prepare_fallback(candidate(TRIGGERS[9]), DT)
    assert 'delivery post' in draft.action.body and 'Tue-Thu' in draft.action.body
    assert '12%' not in draft.action.body and 'Watching DC vs MI' in draft.assistance['body']


def test_dormancy_uses_current_context():
    draft = prepare_fallback(candidate(TRIGGERS[24]), DT)
    assert '8 customer calls' in draft.action.body
    assert '180 customers' in draft.action.body
    assert '90+ days' in draft.action.body
    assert 'winback message' in draft.action.body
    assert 'opted-in' in draft.assistance['body']


def test_validator_rejects_internal_taxonomy(client, monkeypatch):
    import app.services.message_composer as mc
    async def bad(*args, **kwargs):
        return {'body': '4 reviews mention delivery_late and pizza_quality.', 'cta': 'none', 'rationale': 'Review theme'}
    monkeypatch.setattr(settings, 'composer_mode', 'legacy')
    monkeypatch.setattr(mc, 'generate_json', bad)
    a, = tick(client, TRIGGERS[10])
    assert 'late delivery' in a['body']
    assert 'delivery_late' not in a['body'] and 'pizza_quality' not in a['body']
    assert '50 mins' in a['body']


@pytest.mark.parametrize('status', [503, 429, 502, 504])
def test_diagnostic_retries_transient_errors(monkeypatch, status):
    import run_diagnostic_judge as d
    from unittest.mock import Mock
    from urllib.error import HTTPError
    p = Mock()
    p.complete.side_effect = [HTTPError('https://example.invalid', status, 'temporary', {}, None), 'ok']
    sleep = Mock()
    monkeypatch.setattr(d.time, 'sleep', sleep)
    safe = d.SafeJudgeProvider(p)
    assert safe.complete('test') == 'ok'
    assert p.complete.call_count == 2 and safe.retry_count == 1 and safe.recovered_count == 1
    assert safe.last_issue is None and sleep.call_count == 1


@pytest.mark.parametrize('status,expected', [(401,1),(403,1),(400,1),(503,5)])
def test_diagnostic_retry_bound_and_permanent_errors(monkeypatch, status, expected):
    import run_diagnostic_judge as d
    from unittest.mock import Mock
    from urllib.error import HTTPError
    p = Mock()
    p.complete.side_effect = HTTPError('https://example.invalid', status, 'error', {}, None)
    monkeypatch.setattr(d.time, 'sleep', Mock())
    safe = d.SafeJudgeProvider(p)
    with pytest.raises(RuntimeError, match=f'HTTP {status}'):
        safe.complete('test')
    assert p.complete.call_count == expected


def test_customer_slot_labels_do_not_conflict_with_timestamp():
    recall = prepare_fallback(candidate(TRIGGERS[2]), DT)
    assert '5 Nov, 6:00 PM' in recall.action.body and '6 Nov, 5:00 PM' in recall.action.body
    assert 'Wed 5 Nov' not in recall.action.body and 'Thu 5 Nov' not in recall.action.body
    assert 'No slot has been reserved' in recall.assistance['body']
    trial = prepare_fallback(candidate(TRIGGERS[16]), DT)
    assert '3 May, 8:00 AM' in trial.action.body and 'Sun 3 May' not in trial.action.body and 'Sat 3 May' not in trial.action.body
    assert 'nandri' in trial.action.body and 'YES' in trial.action.body

def test_customer_personalization_and_privacy():
    wedding = prepare_fallback(candidate(TRIGGERS[6]), DT)
    assert '30-day skin-prep' in wedding.action.body and '8 Nov 2026' in wedding.action.body
    winback = prepare_fallback(candidate(TRIGGERS[14]), DT)
    assert '22 visits' in winback.action.body and 'eligibility' in winback.action.body
    assert 'weight loss' not in winback.action.body.lower()
    refill = prepare_fallback(candidate(TRIGGERS[18]), DT)
    assert 'रिफिल' in refill.action.body and 'YES' in refill.action.body
    assert all(x not in refill.action.body.lower() for x in ('sharma','metformin','atorvastatin','telmisartan'))

def test_repeated_name_with_honorific_removed():
    from app.services.message_composer import strip_opening
    assert strip_opening('Hi Suresh, Suresh bhai, match day.', 'Suresh') == 'match day.'


def test_match_wrong_weekday_benchmark_rejected():
    from app.services.context_filter import filter_context
    facts = filter_context(candidate(TRIGGERS[9]))
    wrong = {'body': 'Saturday covers fall 12% so push delivery today.', 'cta': 'none', 'rationale': 'Match strategy'}
    assert validate_message(wrong, CATS['restaurants'], facts) is None
