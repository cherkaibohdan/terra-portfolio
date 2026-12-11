"""Run the public Terra app separately from the private mapping server."""
import argparse
import os
from pathlib import Path
import uvicorn
from api import create_app
from store import Store

if __name__ == '__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--host',default='127.0.0.1')
    parser.add_argument('--port',type=int,default=8781)
    parser.add_argument('--make-admin',metavar='EMAIL')
    parser.add_argument('--backup',metavar='PATH')
    parser.add_argument('--owner-invite',metavar='EMAIL')
    args=parser.parse_args()
    if args.make_admin or args.backup or args.owner_invite:
        store=Store(os.environ.get('TERRA_DATA',str(Path(__file__).resolve().parents[2]/'data/private/public-explore')))
        if args.owner_invite:
            from bootstrap import create_owner_invite
            token=create_owner_invite(store,args.owner_invite)
            origin=os.environ.get('TERRA_ORIGIN',f'http://127.0.0.1:{args.port}').rstrip('/')
            print(f'{origin}/owner.html#token={token}')
        with store.connect() as db:
            if args.make_admin:
                cursor=db.execute("UPDATE users SET role='admin' WHERE email=?",(args.make_admin.lower(),))
                if cursor.rowcount!=1: raise SystemExit('Register this account first')
                print('Reviewer enabled')
            if args.backup:
                import sqlite3
                with sqlite3.connect(args.backup) as destination: db.backup(destination)
                print('Database backed up. Also back up the files directory.')
    else:
        origin=os.environ.get('TERRA_ORIGIN',f'http://127.0.0.1:{args.port}')
        if args.host not in {'127.0.0.1','localhost','::1'} and not origin.startswith('https://'):
            raise SystemExit('Set TERRA_ORIGIN to the HTTPS public origin before binding externally')
        uvicorn.run(create_app(origin=origin, raw_evidence_enabled=os.environ.get('TERRA_RAW_EVIDENCE') == '1',
                               observations_enabled=os.environ.get('TERRA_OBSERVATIONS') == '1'),
                    host=args.host,port=args.port,proxy_headers=bool(os.environ.get('TERRA_PROXY_IPS')),
                    forwarded_allow_ips=os.environ.get('TERRA_PROXY_IPS',''),access_log=False)
