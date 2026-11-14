import json, os, sys, time
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from tetravite_api.main import create_app

ROOT=Path(__file__).resolve().parents[2]
HELLO=ROOT/'tetravite-runtime'/'examples'/'hello-tetravite'
AUTH={'Authorization':'Bearer '+ 'x'*32}

@pytest.fixture
def client(tmp_path):
    app=create_app(str(tmp_path/'api.db'),{'hello':str(HELLO)},'x'*32)
    with TestClient(app) as c:
        yield c
    app.state.executor.shutdown(wait=True)

def register(c):
    return c.post('/v1/tetravites',headers=AUTH,json={'alias':'hello','approved_id':'hello'})

def wait(c,run_id):
    for _ in range(150):
        r=c.get('/v1/runs/'+run_id,headers=AUTH)
        if r.json()['status'] in ('succeeded','failed'):return r.json()
        time.sleep(.03)
    raise AssertionError('run did not complete')

def test_health(client): assert client.get('/health').json()['status']=='ok'
def test_auth(client):
    assert client.get('/v1/tetravites').status_code==401
    assert client.get('/v1/tetravites',headers={'Authorization':'Bearer invalid'}).status_code==401

def test_allowlist(client):
    assert client.post('/v1/tetravites',headers=AUTH,json={'alias':'bad','approved_id':'unapproved'}).status_code==403

def test_register(client):
    assert register(client).status_code==201
    assert register(client).status_code==409
    assert client.get('/v1/tetravites/hello',headers=AUTH).json()['manifest']['metadata']['name']=='hello-tetravite'

def test_direct_execution(client):
    register(client)
    r=client.post('/v1/runs',headers=AUTH,json={'tetravite':'hello','input':{'name':'Ada'}})
    assert r.status_code==202
    assert wait(client,r.json()['run_id'])['status']=='succeeded'
    output=client.get('/v1/runs/'+r.json()['run_id']+'/result',headers=AUTH).json()
    assert output['result']['result']['greeting']=='Hello, Ada'

def test_invalid_input(client):
    register(client)
    r=client.post('/v1/runs',headers=AUTH,json={'tetravite':'hello','input':{}})
    assert wait(client,r.json()['run_id'])['status']=='failed'

def test_workflow(client):
    register(client)
    doc=json.loads((Path(__file__).resolve().parents[1]/'examples'/'workflow.json').read_text())
    r=client.post('/v1/workflows',headers=AUTH,json={'name':'hello-chain','definition':doc})
    assert r.status_code==201, r.text
    q=client.post('/v1/workflows/hello-chain/runs',headers=AUTH,json={'input':{'name':'Ada'}})
    assert q.status_code==202,q.text
    assert wait(client,q.json()['run_id'])['status']=='succeeded'
    out=client.get('/v1/runs/'+q.json()['run_id']+'/result',headers=AUTH).json()
    assert out['result']['result']['message']=='Hello, Hello, Ada'

def test_missing(client):
    assert client.get('/v1/runs/run_missing',headers=AUTH).status_code==404
    assert client.post('/v1/runs',headers=AUTH,json={'tetravite':'missing','input':{}}).status_code==404
