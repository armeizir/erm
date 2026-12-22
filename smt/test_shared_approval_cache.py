"""Four independent Python workers using only a disposable SQLite cache DB."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from django.test import SimpleTestCase

WORKER = r'''
import json, sys
from types import SimpleNamespace
from django.conf import settings
payload=json.load(sys.stdin)
settings.configure(SECRET_KEY='test-only', SETTINGS_MODULE='riskproject.settings.test',
    INSTALLED_APPS=[], USE_TZ=True,
    DATABASES={'default':{'ENGINE':'django.db.backends.sqlite3','NAME':payload['db'],'OPTIONS':{'timeout':20}}},
    CACHES={'default':{'BACKEND':'django.core.cache.backends.db.DatabaseCache','LOCATION':'test_shared_cache'}},
    AUTHENTICATION_BACKENDS=['risk.backends.PLNLDAPBackend'])
import django
django.setup()
from smt.electronic_auth import begin_login, confirmed_intent, PROOF, LDAP_BACKEND
from django.contrib.auth import BACKEND_SESSION_KEY
from django.core.exceptions import ValidationError
request=SimpleNamespace(user=SimpleNamespace(pk=1,is_active=True,is_staff=True),
    session={BACKEND_SESSION_KEY:LDAP_BACKEND})
if payload['mode']=='create':
    from django.core.management import call_command
    from urllib.parse import urlsplit,parse_qs
    call_command('createcachetable',verbosity=0)
    target=begin_login(request,'/approval/','/admin/login/',dict(stamp='s',round_uid=None,
        decision='sign',note='',effective_date=None))
    print(parse_qs(urlsplit(parse_qs(urlsplit(target).query)['next'][0]).query)['reauth'][0])
else:
    request.session[PROOF]=payload['token']
    try:
        confirmed_intent(request,'/approval/',payload['token'],consume=payload['mode']=='consume')
        print('ok')
    except ValidationError:
        print('rejected')
'''


class SharedApprovalCacheTests(SimpleTestCase):
    def test_four_workers_share_intent_and_only_one_consumes(self):
        with tempfile.TemporaryDirectory() as directory:
            payload={'db':str(Path(directory)/'cache.sqlite3'),'mode':'create'}
            result=subprocess.run([sys.executable,'-c',WORKER],input=json.dumps(payload),
                                  text=True,capture_output=True,check=True)
            payload.update(token=result.stdout.strip(),mode='read')
            for _ in range(4):
                result=subprocess.run([sys.executable,'-c',WORKER],input=json.dumps(payload),
                                      text=True,capture_output=True,check=True)
                self.assertEqual(result.stdout.strip(),'ok')
            payload['mode']='consume'
            workers=[subprocess.Popen([sys.executable,'-c',WORKER],stdin=subprocess.PIPE,
                       stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True) for _ in range(4)]
            for worker in workers:
                worker.stdin.write(json.dumps(payload)); worker.stdin.close(); worker.stdin=None
            outputs=[]
            for worker in workers:
                out,err=worker.communicate(timeout=30)
                self.assertEqual(worker.returncode,0,err)
                outputs.append(out.strip())
            self.assertEqual(outputs.count('ok'),1)
            self.assertEqual(outputs.count('rejected'),3)
