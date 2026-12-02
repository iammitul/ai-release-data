"""One-off: fetch candidate feeds and measure freshness, volume and AI share."""
import sys, json, time, calendar, re, concurrent.futures as cf
import feedparser, html, urllib.request, types
bf = types.SimpleNamespace()
_ns = {}
sys.argv[1:] = ['x', 'y', 'z']
exec(open('tools/build_feeds.py').read().split('def log(')[0], _ns)
bf.UA, bf.AI_RE, bf.html = _ns['UA'], _ns['AI_RE'], html
def _get(url, headers=None):
    h = {"User-Agent": bf.UA, "Accept": "*/*"}; h.update(headers or {})
    with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=30) as r: return r.read()
bf.get = _get
feeds = json.load(open('check/list.json'))
now = time.time()
BROWSER = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
def ts(e):
    for k in ('published_parsed', 'updated_parsed'):
        t = e.get(k)
        if t: return calendar.timegm(t)
    return None
def one(f):
    r = {**f}
    raw = None
    for ua in (bf.UA, BROWSER):
        try:
            raw = bf.get(f['url'], headers={"User-Agent": ua}); break
        except Exception as ex:
            r['error'] = str(ex)[:120]
    if raw is None: return r
    p = feedparser.parse(raw)
    es = p.entries
    r.pop('error', None)
    r['items'] = len(es)
    if not es:
        r['error'] = 'no entries (not a feed?)'; return r
    t = [x for x in (ts(e) for e in es) if x]
    r['newest_days'] = round((now - max(t)) / 86400, 1) if t else None
    r['last30'] = sum(1 for x in t if now - x < 30 * 86400)
    r['last7'] = sum(1 for x in t if now - x < 7 * 86400)
    span = (max(t) - min(t)) / 86400 if len(t) > 1 else None
    r['per_day'] = round(len(t) / span, 2) if span else None
    titles = [(e.get('title') or '').strip() for e in es]
    blob = [f"{e.get('title','')} {bf.html.unescape(re.sub('<[^>]+>',' ',e.get('summary','') or ''))[:400]}" for e in es]
    r['ai_share'] = round(sum(1 for b in blob if bf.AI_RE.search(b)) / len(es), 2)
    r['titles'] = titles[:12]
    return r
with cf.ThreadPoolExecutor(16) as ex:
    res = list(ex.map(one, feeds))
json.dump(res, open('check/result.json', 'w'), indent=1, ensure_ascii=False)
print(sum(1 for x in res if 'error' in x), 'errors of', len(res))
