from flask import Flask, request, jsonify
import os, hmac, hashlib, requests, re

app = Flask(__name__)
PAGE_ID = '291919391185010'
PAGE_TOKEN = os.environ.get('PAGE_TOKEN', '')
VERIFY_TOKEN = os.environ.get('VERIFY_TOKEN', '')
APP_SECRET = os.environ.get('META_APP_SECRET', '')
ADMIN_KEY = os.environ.get('INBOX_ADMIN_KEY', '')
GRAPH = 'https://graph.facebook.com/' + os.environ.get('META_GRAPH_VERSION', 'v27.0')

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
    params={'fields':'id,message,created_time,from,attachments','limit':50}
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
    # History is read directly from Meta. Webhooks never trigger automated sends.
    return jsonify(status='received',autoReply='paused')

@app.get('/')
def home(): return jsonify(service='OBRA Inbox API',status='ok')

if __name__=='__main__': app.run(host='0.0.0.0',port=int(os.environ.get('PORT','3000')))
