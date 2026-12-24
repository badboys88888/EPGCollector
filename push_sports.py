import base64, json, os, urllib.request, urllib.error
TOKEN = open(os.path.expanduser('~/fofa-collect/github_token.txt')).read().strip()
ROOT = '/tmp/push-sports'
files = []
for dp, dn, fn in os.walk(ROOT):
    for f in fn:
        files.append(os.path.relpath(os.path.join(dp, f), ROOT))
for rel in sorted(files):
    data = open(os.path.join(ROOT, rel), 'rb').read()
    url = f'https://api.github.com/repos/badboys88888/EPGCollector/contents/{rel}'
    sha = None
    req = urllib.request.Request(url, headers={'Authorization': f'Bearer {TOKEN}',
                                                'Accept': 'application/vnd.github+json'})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            sha = json.loads(r.read()).get('sha')
    except urllib.error.HTTPError as e:
        if e.code != 404:
            print(rel, 'GET', e.code); continue
    body = {'message': f'sports epg: {rel}', 'content': base64.b64encode(data).decode()}
    if sha:
        body['sha'] = sha
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method='PUT',
                                 headers={'Authorization': f'Bearer {TOKEN}',
                                          'Accept': 'application/vnd.github+json',
                                          'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            print(rel, r.status)
    except urllib.error.HTTPError as e:
        print(rel, 'PUT FAIL', e.code, e.read()[:200])
