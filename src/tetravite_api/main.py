"""TETRAVITE API reference implementation. Trusted, allowlisted local packages only."""
from __future__ import annotations
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib, hmac, json, os, re, sqlite3, threading, uuid
from pathlib import Path
from typing import Any
from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field
from tetravite_runtime.core import execute, load_package, RuntimeFailure
from tetravite_orchestrator.core import run as run_workflow, validate_workflow, OrchestrationError
import yaml

NAME = re.compile(r'^[a-z][a-z0-9_-]{0,63}$')
security = HTTPBearer(auto_error=False)

class PackageRegistration(BaseModel):
    alias: str = Field(pattern=r'^[a-z][a-z0-9_-]{0,63}$')
    # Name of a server-side allowlisted package; never a client-supplied filesystem path.
    approved_id: str

class WorkflowRegistration(BaseModel):
    name: str = Field(pattern=r'^[a-z][a-z0-9_-]{0,63}$')
    definition: dict[str, Any]

class RunRequest(BaseModel):
    tetravite: str = Field(pattern=r'^[a-z][a-z0-9_-]{0,63}$')
    input: dict[str, Any] = Field(default_factory=dict)

class WorkflowRunRequest(BaseModel):
    input: dict[str, Any] = Field(default_factory=dict)

def utcnow(): return datetime.now(timezone.utc).isoformat()

def create_app(db_path: str | None = None, approved: dict[str, str] | None = None, api_key: str | None = None) -> FastAPI:
    db_path = db_path or os.getenv('TETRAVITE_DB', './tetravite.db')
    api_key = api_key if api_key is not None else os.getenv('TETRAVITE_API_KEY', '')
    if not api_key or len(api_key) < 20:
        raise RuntimeError('Set TETRAVITE_API_KEY to a strong secret (20+ characters)')
    if approved is None:
        approved = json.loads(os.getenv('TETRAVITE_APPROVED_PACKAGES', '{}'))
    # Pin approved package paths at startup; no ZIP uploads or arbitrary paths.
    allowlist = {name: str(Path(path).resolve()) for name,path in approved.items()}
    if any(not NAME.fullmatch(name) or not Path(path).exists() for name,path in allowlist.items()):
        raise RuntimeError('Invalid approved package mapping')
    lock = threading.Lock()
    executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix='tetravite-api')
    app = FastAPI(title='TETRAVITE API', version='0.1.0', description='Local trusted-package proof of concept')

    @contextmanager
    def db():
        con = sqlite3.connect(db_path, timeout=15)
        con.row_factory = sqlite3.Row
        try:
            yield con
            con.commit()
        finally:
            con.close()

    with db() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS packages(alias TEXT PRIMARY KEY, approved_id TEXT NOT NULL, path TEXT NOT NULL, manifest TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS workflows(name TEXT PRIMARY KEY, definition TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, kind TEXT NOT NULL, target TEXT NOT NULL, status TEXT NOT NULL, input TEXT NOT NULL, result TEXT, error TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
        """)

    def auth(creds: HTTPAuthorizationCredentials | None = Depends(security)):
        if not creds or not hmac.compare_digest(creds.credentials, api_key):
            raise HTTPException(status_code=401, detail='Invalid API key', headers={'WWW-Authenticate':'Bearer'})

    def record(run_id, **fields):
        with lock, db() as con:
            cols = ', '.join(f'{k}=?' for k in fields)
            con.execute(f'UPDATE runs SET {cols}, updated_at=? WHERE id=?', (*fields.values(),utcnow(),run_id))

    def start_run(kind, target, payload, task):
        run_id='run_'+uuid.uuid4().hex
        now=utcnow()
        with lock, db() as con:
            con.execute('INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?)', (run_id,kind,target,'queued',json.dumps(payload),None,None,now,now))
        def job():
            record(run_id,status='running')
            try:
                outcome=task()
                record(run_id,status='succeeded',result=json.dumps(outcome,ensure_ascii=False))
            except (RuntimeFailure, OrchestrationError) as exc:
                record(run_id,status='failed',error=f'{getattr(exc,"code","error")}: {exc}')
            except Exception:
                # Do not expose internal traces to API consumers.
                record(run_id,status='failed',error='internal_execution_error')
        executor.submit(job)
        return {'run_id':run_id,'status':'queued'}

    @app.get('/health')
    def health(): return {'status':'ok','service':'tetravite-api'}

    @app.post('/v1/tetravites', status_code=201, dependencies=[Depends(auth)])
    def register_package(item: PackageRegistration):
        path=allowlist.get(item.approved_id)
        if path is None: raise HTTPException(403,'Package is not on the server allowlist')
        if Path(path).is_file() and Path(path).suffix == '.zip':
            raise HTTPException(422,'ZIP execution is disabled in this API PoC; approve a directory')
        try: _,manifest=load_package(Path(path))
        except RuntimeFailure as exc: raise HTTPException(422,str(exc)) from exc
        with lock,db() as con:
            if con.execute('SELECT 1 FROM packages WHERE alias=?',(item.alias,)).fetchone():
                raise HTTPException(409,'Alias already registered')
            con.execute('INSERT INTO packages VALUES (?,?,?,?)',(item.alias,item.approved_id,path,json.dumps(manifest)))
        return {'alias':item.alias,'approved_id':item.approved_id,'manifest':manifest}

    @app.get('/v1/tetravites', dependencies=[Depends(auth)])
    def packages():
        with db() as con:
            return [{'alias':r['alias'],'approved_id':r['approved_id']} for r in con.execute('SELECT alias,approved_id FROM packages ORDER BY alias')]

    @app.get('/v1/tetravites/{alias}', dependencies=[Depends(auth)])
    def package(alias: str):
        with db() as con: r=con.execute('SELECT alias,approved_id,manifest FROM packages WHERE alias=?',(alias,)).fetchone()
        if not r: raise HTTPException(404,'Unknown Tetravite')
        return {'alias':r['alias'],'approved_id':r['approved_id'],'manifest':json.loads(r['manifest'])}

    @app.post('/v1/runs',status_code=202,dependencies=[Depends(auth)])
    def submit(item: RunRequest):
        with db() as con: r=con.execute('SELECT path FROM packages WHERE alias=?',(item.tetravite,)).fetchone()
        if not r: raise HTTPException(404,'Unknown Tetravite')
        path=r['path']
        return start_run('tetravite',item.tetravite,item.input,lambda:execute(Path(path),item.input,allow_execution=True))

    @app.post('/v1/workflows',status_code=201,dependencies=[Depends(auth)])
    def register_workflow(item: WorkflowRegistration):
        doc=item.definition
        if doc.get('apiVersion')!='tetravite.dev/workflow/v1alpha1' or doc.get('kind')!='Workflow':
            raise HTTPException(422,'Invalid workflow apiVersion/kind')
        try: validate_workflow(doc)
        except OrchestrationError as exc: raise HTTPException(422,str(exc)) from exc
        if 'inputSchema' in doc:
            raise HTTPException(422,'External inputSchema paths are not supported by this API PoC')
        with lock,db() as con:
            if con.execute('SELECT 1 FROM workflows WHERE name=?',(item.name,)).fetchone():
                raise HTTPException(409,'Workflow exists')
            con.execute('INSERT INTO workflows VALUES (?,?)',(item.name,json.dumps(doc)))
        return {'name':item.name,'status':'registered'}

    @app.get('/v1/workflows',dependencies=[Depends(auth)])
    def workflows():
        with db() as con: return [r['name'] for r in con.execute('SELECT name FROM workflows ORDER BY name')]

    @app.post('/v1/workflows/{name}/runs',status_code=202,dependencies=[Depends(auth)])
    def submit_workflow(name: str,item: WorkflowRunRequest):
        with db() as con:
            r=con.execute('SELECT definition FROM workflows WHERE name=?',(name,)).fetchone()
            registry={row['alias']:row['path'] for row in con.execute('SELECT alias,path FROM packages')}
        if not r: raise HTTPException(404,'Unknown workflow')
        doc=json.loads(r['definition'])
        try: ordered=validate_workflow(doc)
        except OrchestrationError as exc: raise HTTPException(422,str(exc)) from exc
        if any(step['uses'] not in registry for step in ordered):
            raise HTTPException(422,'Workflow references an unregistered package')
        def task():
            # Existing orchestrator API accepts local YAML + JSON registry paths.
            import tempfile
            with tempfile.TemporaryDirectory(prefix='tetravite-api-workflow-') as tmp:
                wf=Path(tmp)/'workflow.yaml'; rg=Path(tmp)/'registry.json'
                wf.write_text(yaml.safe_dump(doc),encoding='utf-8')
                rg.write_text(json.dumps(registry),encoding='utf-8')
                return run_workflow(wf,rg,item.input,allow_execution=True)
        return start_run('workflow',name,item.input,task)

    @app.get('/v1/runs/{run_id}',dependencies=[Depends(auth)])
    def get_run(run_id: str):
        with db() as con: r=con.execute('SELECT * FROM runs WHERE id=?',(run_id,)).fetchone()
        if not r: raise HTTPException(404,'Unknown run')
        return {'run_id':r['id'],'kind':r['kind'],'target':r['target'],'status':r['status'],
                'created_at':r['created_at'],'updated_at':r['updated_at'],'error':r['error']}

    @app.get('/v1/runs/{run_id}/result',dependencies=[Depends(auth)])
    def get_result(run_id: str):
        with db() as con: r=con.execute('SELECT status,result,error FROM runs WHERE id=?',(run_id,)).fetchone()
        if not r: raise HTTPException(404,'Unknown run')
        if r['status'] in ('queued','running'): raise HTTPException(409,'Run has not finished')
        if r['status']=='failed': return {'run_id':run_id,'status':'failed','error':r['error']}
        return {'run_id':run_id,'status':'succeeded','result':json.loads(r['result'])}

    app.state.executor=executor
    return app

# ASGI deployment entrypoint; requires an environment API key.
# Use `uvicorn tetravite_api.main:app` after configuring the environment.
if os.getenv('TETRAVITE_API_KEY'):
    app=create_app()
