from flask import Flask, request, jsonify
import os, hmac, hashlib, requests, re, time, threading
from collections import OrderedDict

app = Flask(__name__)
PAGE_ID = '291919391185010'
PAGE_TOKEN = os.environ.get('PAGE_TOKEN', '')
VERIFY_TOKEN = os.environ.get('VERIFY_TOKEN', '')
APP_SECRET = os.environ.get('META_APP_SECRET', '')
ADMIN_KEY = os.environ.get('INBOX_ADMIN_KEY', '')
GRAPH = 'https://graph.facebook.com/' + os.environ.get('META_GRAPH_VERSION', 'v27.0')

# Bounded runtime cache: not historical attribution and not durable across deploys.
REFERRAL_CACHE = OrderedDict()
REFERRAL_LOCK = threading.Lock()
REFERRAL_TTL = 7 * 24 * 60 * 60

def clean_referral(value, timestamp):
    if not isinstance(value, dict): return None
    ad = value.get('ads_context_data') if isinstance(value.get('ads_context_data'), dict) else {}
    out = {k: str(value[k])[:200] for k in ('source','type','ad_id','ref') if isinstance(value.get(k),(str,int))}
    context = {k: str(ad[k])[:2048] for k in ('ad_title','photo_url','video_url','post_id','product_id') if isinstance(ad.get(k),(str,int))}
    if context: out['ads_context_data'] = context
    if not out: return None
    out['eventTimestamp'] = timestamp
    return out

def capture_context(body, now=None):
    now = time.time() if now is None else now
    for entry in body.get('entry', []):
        if not isinstance(entry,dict) or str(entry.get('id')) != PAGE_ID: continue
        for event in entry.get('messaging', []):
            if not isinstance(event,dict) or str((event.get('recipient') or {}).get('id')) != PAGE_ID: continue
            psid = str((event.get('sender') or {}).get('id',''))
            if not re.fullmatch(r'[0-9]{1,40}', psid): continue
            msg = event.get('message') if isinstance(event.get('message'),dict) else {}
            postback = event.get('postback') if isinstance(event.get('postback'),dict) else {}
            referral = clean_referral(event.get('referral') or msg.get('referral') or postback.get('referral'), event.get('timestamp'))
            pictures = []
            for item in msg.get('attachments', []):
                if isinstance(item,dict) and item.get('type')=='image' and isinstance(item.get('payload'),dict):
                    url=item['payload'].get('url')
                    if isinstance(url,str) and url.startswith('https://'): pictures.append({'messageId':str(msg.get('mid',''))[:160],'url':url[:4096]})
            if not referral and not pictures: continue
            with REFERRAL_LOCK:
                previous=REFERRAL_CACHE.pop(psid, {})
                REFERRAL_CACHE[psid]={'capturedAt':now,'referrals':(previous.get('referrals',[])+([referral] if referral else []))[-5:],'images':(previous.get('images',[])+pictures)[-20:]}
                for key in list(REFERRAL_CACHE):
                    if now-REFERRAL_CACHE[key]['capturedAt']>REFERRAL_TTL: REFERRAL_CACHE.pop(key,None)
                while len(REFERRAL_CACHE)>1000: REFERRAL_CACHE.popitem(last=False)

@app.get('/api/conversations/<cid>/context')
def conversation_context(cid):
    data=owned_conversation(cid)
    customers=[str(p['id']) for p in data.get('participants',{}).get('data',[]) if str(p.get('id'))!=PAGE_ID]
    entries=[]
    with REFERRAL_LOCK:
        for customer in customers:
            item=REFERRAL_CACHE.get(customer)
            if item and time.time()-item['capturedAt']<=REFERRAL_TTL: entries.append(item)
    referrals=[r for item in entries for r in item.get('referrals',[])]
    pictures=[r for item in entries for r in item.get('images',[])]
    return jsonify(referrals=referrals,images=pictures,source='verified-webhook-runtime-cache',historicalBackfill=False,nativeSavedRepliesSynced=False,note='Only verified webhook events received by this process are available. Cache expires after 7 days and clears on restart/deploy. Missing referral does not mean organic traffic. Native Page saved replies are not synced.')

def graph(path, params=None, payload=None):
    if not PAGE_TOKEN:
        raise ValueError('Page token is not configured')
    params = dict(params or {})
    if APP_SECRET:
        params['appsecret_proof'] = hmac.new(APP_SECRET.encode(), PAGE_TOKEN.encode(), hashlib.sha256).hexdigest()
    response = requests.request('POST' if payload is not None else 'GET', GRAPH + '/' + path,
        params=params, json=payload, headers={'Authorization':'Bearer '+PAGE_TOKEN}, timeout=20)
    result = response.json()
    if not response.ok or 'error' in result:
        error = result.get('error', {})
        raise ValueError('Meta request failed (code %s): %s' % (error.get('code',response.status_code), error.get('message','Request rejected')))
    return result

@app.before_request
def authorize():
    if request.path.startswith('/api/'):
        supplied = request.headers.get('Authorization','')
        if not ADMIN_KEY or not hmac.compare_digest(supplied, 'Bearer '+ADMIN_KEY):
            return jsonify(error='Unauthorized'), 401

@app.errorhandler(ValueError)
def bad_meta(error):
    return jsonify(error=str(error)), 502

@app.errorhandler(requests.RequestException)
def network_error(error):
    return jsonify(error='Meta connection unavailable; retry later'), 502

@app.get('/health')
def health():
    return jsonify(status='ok', pageTokenConfigured=bool(PAGE_TOKEN), signatureVerificationConfigured=bool(APP_SECRET), inboxApiReady=bool(PAGE_TOKEN and ADMIN_KEY), autoRepliesEnabled=False)

@app.get('/api/connection')
def connection():
    page = graph(PAGE_ID, {'fields':'id,name'})
    if page.get('id') != PAGE_ID:
        raise ValueError('Page identity mismatch')
    graph(PAGE_ID+'/conversations', {'platform':'messenger','limit':1,'fields':'id'})
    return jsonify(connected=True, page=page, autoRepliesEnabled=False)

@app.get('/api/conversations')
def conversations():
    params={'platform':'messenger','limit':25,'fields':'id,updated_time,participants,messages.limit(1){id,message,created_time,from}'}
    if request.args.get('after'): params['after']=request.args['after']
    data=graph(PAGE_ID+'/conversations',params)
    return jsonify(conversations=data.get('data',[]),after=data.get('paging',{}).get('cursors',{}).get('after') if data.get('paging',{}).get('next') else None)

def owned_conversation(cid):
    if not re.fullmatch(r'[A-Za-z0-9_:-]{1,160}',cid): raise ValueError('Invalid conversation')
    data=graph(cid,{'fields':'id,participants'})
    if not any(str(p.get('id'))==PAGE_ID for p in data.get('participants',{}).get('data',[])):
        raise ValueError('Conversation does not belong to OBRA')
    return data

@app.get('/api/conversations/<cid>/messages')
def messages(cid):
    owned_conversation(cid)
    params={'fields':'id,message,created_time,from,attachments{id,name,image_data,generic_template}','limit':50}
    if request.args.get('after'): params['after']=request.args['after']
    data=graph(cid+'/messages',params)
    return jsonify(messages=data.get('data',[]),after=data.get('paging',{}).get('cursors',{}).get('after') if data.get('paging',{}).get('next') else None)

@app.post('/api/conversations/<cid>/send')
def send(cid):
    data=owned_conversation(cid)
    recipients=[p['id'] for p in data.get('participants',{}).get('data',[]) if str(p.get('id'))!=PAGE_ID]
    if len(recipients)!=1: raise ValueError('A single customer conversation is required')
    body=request.get_json(silent=True) or {}
    text=body.get('text','')
    if not isinstance(text,str) or not text.strip() or len(text)>2000:
        return jsonify(error='Message must contain 1–2000 characters'),400
    result=graph(PAGE_ID+'/messages',payload={'recipient':{'id':recipients[0]},'messaging_type':'RESPONSE','message':{'text':text.strip()}})
    return jsonify(sent=True,message_id=result.get('message_id'))

@app.get('/webhook')
def verify():
    token=request.args.get('hub.verify_token','')
    challenge=request.args.get('hub.challenge','')
    if VERIFY_TOKEN and request.args.get('hub.mode')=='subscribe' and challenge and hmac.compare_digest(token,VERIFY_TOKEN):
        return challenge,200,{'Content-Type':'text/plain'}
    return 'Invalid verify token',403

@app.post('/webhook')
def webhook():
    if not APP_SECRET: return jsonify(error='Signing secret missing'),503
    expected='sha256='+hmac.new(APP_SECRET.encode(),request.get_data(),hashlib.sha256).hexdigest()
    if not hmac.compare_digest(request.headers.get('X-Hub-Signature-256',''),expected):
        return jsonify(error='Invalid signature'),401
    body=request.get_json(silent=True)
    if not isinstance(body,dict) or body.get('object')!='page': return jsonify(error='Invalid event'),400
    # Capture only this Page's verified events. Never send automatically.
    capture_context(body)
    return jsonify(status='received',autoReply='paused')

@app.get('/')
def home(): return jsonify(service='OBRA Inbox API',status='ok')

if __name__=='__main__': app.run(host='0.0.0.0',port=int(os.environ.get('PORT','3000')))

