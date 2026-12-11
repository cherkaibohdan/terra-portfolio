"""Local, disposable sales preview. Never opens a deployed database or sends mail."""
import argparse
import json
import os
from pathlib import Path
import secrets
import time

import uvicorn
from api import create_app
from store import password_hash

PURPOSE='terra-sales-local-exercise'

def prepare(directory,port=8814):
    directory=Path(directory).resolve()
    marker=directory/'sales-exercise.json'
    if directory.exists() and any(directory.iterdir()):
        try:valid=json.loads(marker.read_text(encoding='utf-8')).get('purpose')==PURPOSE
        except (OSError,ValueError):valid=False
        if not valid:raise ValueError('Choose an empty exercise data folder. Existing Terra data is never used by this launcher.')
    else:
        directory.mkdir(parents=True,exist_ok=True)
        marker.write_text(json.dumps({'purpose':PURPOSE,'created':time.time()},indent=2),encoding='utf-8')
    # Only this child process is affected. Inherited deployment/mail settings
    # must not let a classroom exercise touch other stores or send messages.
    for name in list(os.environ):
        if name.startswith('TERRA_'):os.environ.pop(name,None)
    app=create_app(directory,f'http://127.0.0.1:{port}',sales_demo=True)
    with app.state.store.connect() as db:
        for ident,name,role in [('demo-operator','Exercise operator','admin'),('demo-customer','Exercise customer','user'),('demo-other','Second customer','user')]:
            db.execute('INSERT OR IGNORE INTO users(id,email,name,password,role,created) VALUES(?,?,?,?,?,?)',
                       (ident,ident+'@example.test',name,password_hash(secrets.token_urlsafe(24)),role,time.time()))
            row=db.execute('SELECT email,role FROM users WHERE id=?',(ident,)).fetchone()
            if row['email']!=ident+'@example.test' or row['role']!=role:raise ValueError('Exercise account mismatch. Choose a new empty exercise folder.')
    return app

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port',type=int,default=8814)
    parser.add_argument('--data-dir',type=Path,default=Path(__file__).resolve().parents[2]/'data/private/sales-nov3-demo')
    args=parser.parse_args()
    app=prepare(args.data_dir,args.port)
    print(f'Terra sales preview: http://127.0.0.1:{args.port}/sales.html',flush=True)
    print('Local exercise data only. No real charges or email.',flush=True)
    uvicorn.run(app,host='127.0.0.1',port=args.port,access_log=False)
