#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Z-Library 清单管家 · 本地界面（127.0.0.1:8765）

职责：把 zlibbook.py 的数据层包装成一个小型 JSON API + 静态页。
- 清单浏览 / 搜索加书 / 批量书单 / 分类 / 本地书库去重 / 直链导出
- 并发下载（每个任务独立进度），可随时停
"""
import json
import os
import re
import queue
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import zlibbook as core  # noqa: E402

PORT = int(os.environ.get('ZLIB_UI_PORT') or 8765)
UI_DIR = os.path.join(HERE, 'ui')

LOCK = threading.RLock()
RUN = {'running': False, 'kind': '', 'started': '', 'total': 0, 'done': 0,
       'ok': 0, 'fail': 0, 'skip': 0, 'cap': 0, 'workers': 0, 'log': []}
JOBS = {}          # key -> {state, pct, msg, ts, title}
WORKERS = {}       # 线程名 -> 是否在跑

_PROFILE = {'ts': 0.0, 'data': {}, 'busy': False}


# ---------------- 基础设施 ----------------

def log(msg):
    with LOCK:
        RUN['log'].append('[%s] %s' % (time.strftime('%H:%M:%S'), msg))
        if len(RUN['log']) > 600:
            del RUN['log'][:200]
        print(RUN['log'][-1], flush=True)


def _profile_fetch():
    try:
        data = core.profile()
    except Exception as e:
        data = {'daily_remaining': None, 'error': repr(e)[:200]}
    with LOCK:
        _PROFILE['data'] = data or {}
        _PROFILE['ts'] = time.time()
        _PROFILE['busy'] = False


def profile_cached(ttl=180):
    with LOCK:
        stale = time.time() - _PROFILE['ts'] > ttl
        if stale and not _PROFILE['busy']:
            _PROFILE['busy'] = True
            threading.Thread(target=_profile_fetch, daemon=True).start()
        return _PROFILE['data'] or {}


def counts(items):
    p = sum(1 for x in items if x.get('status') == 'pending')
    d = sum(1 for x in items if x.get('status') == 'done')
    r = sum(1 for x in items if x.get('status') == 'read')
    m = sum(1 for x in items if x.get('status') == 'missing')
    return {'pending': p, 'done': d, 'read': r, 'missing': m,
            'total': len(items)}


SLIM = ('key', 'id', 'title', 'author', 'year', 'size', 'pages', 'status', 'added',
        'downloaded', 'path', 'note', 'url', 'dl', 'ext', 'lang', 'cats', 'have',
        'have_path', 'have_kind')


def slim(items):
    out = []
    for x in items:
        d = {k: x.get(k, '') for k in SLIM}
        if not d.get('url'):
            d['url'] = core.book_url(x)      # 兜底成搜索页，任何条目都有可点的「书籍页」
        if not d.get('dl'):
            d['dl'] = core.download_url(x)
        out.append(d)
    return out


def state_payload():
    db = core.load()
    items = db.get('items') or []
    p = profile_cached()
    return {
        'items': slim(items),
        'counts': counts(items),
        'cats': core.load_cats(),
        'catstat': core.cat_summary(items),
        'config': core.cfg(),
        'library': core.library_summary(),
        'quota': {'used': p.get('daily_amount'), 'allowed': p.get('daily_allowed'),
                  'remaining': p.get('daily_remaining'), 'premium': bool(p.get('premium'))},
        'account': {'name': p.get('name') or '', 'error': p.get('error') or ''},
        'run': {k: v for k, v in RUN.items() if k != 'log'},
        'jobs': _jobs_snapshot(),
    }


def _jobs_snapshot(limit=200):
    with LOCK:
        rows = sorted(JOBS.values(), key=lambda j: j.get('ts') or 0, reverse=True)[:limit]
        return [dict(j) for j in rows]


def live_payload():
    db = core.load()
    items = db.get('items') or []
    p = profile_cached()
    with LOCK:
        run = dict(RUN)
    return {'run': run, 'jobs': _jobs_snapshot(), 'counts': counts(items),
            'quota': {'remaining': p.get('daily_remaining'),
                      'used': p.get('daily_amount'),
                      'allowed': p.get('daily_allowed')},
            'library': core.library_summary()}


def track(uid, state, pct, msg):
    with LOCK:
        it = JOBS.get(uid) or {}
        it.update(state=state, pct=int(pct or 0), msg=msg or it.get('msg', ''),
                  key=uid, ts=time.time())
        JOBS[uid] = it
        if len(JOBS) > 600:
            for k, _ in sorted(JOBS.items(), key=lambda kv: kv[1].get('ts') or 0)[:100]:
                JOBS.pop(k, None)


def _title_of(uid):
    db = core.load()
    it = core.find(db, uid)
    return (it or {}).get('title') or uid


def report(uid, state, pct, msg):
    if uid not in JOBS:
        track(uid, state, pct, msg)
        with LOCK:
            JOBS[uid]['title'] = _title_of(uid)
    else:
        track(uid, state, pct, msg)
        with LOCK:
            JOBS[uid].setdefault('title', _title_of(uid))
    if state in ('done', 'fail', 'skip', 'limit'):
        log({'done': '✓', 'skip': '·', 'limit': '!'}.get(state, '✗') + ' ' + (msg or ''))


# ---------------- 加书 ----------------

def _book_to_item(b):
    bid, h = core.split_id(b)
    ext = b.get('extension') or b.get('ext') or ''
    lang = b.get('language') or b.get('lang') or ''
    return {'id': bid, 'hash': h, 'name': b.get('name') or b.get('title') or '',
            'authors': b.get('authors') or [], 'year': b.get('year') or '',
            'size': b.get('size') or '', 'pages': b.get('pages') or '',
            'url': b.get('url') or '', 'download_url': b.get('download_url') or '',
            'extension': ext, 'ext': ext, 'language': lang, 'lang': lang}


def add_books(books, cats=None, note=''):
    if not books:
        return {'ok': False, 'msg': '没有要加的书', 'added': 0}
    db = core.load()
    added = exists = 0
    names = []
    for b in books:
        it = _book_to_item(b)
        if not it['name']:
            continue
        before = len(db['items'])
        ok = core.add_item(db, it, note)
        if ok:
            added += 1
            names.append(it['name'][:60])
        else:
            exists += 1
    if cats and added:
        for x in db['items'][-added:]:
            x['cats'] = list(dict.fromkeys((x.get('cats') or []) + list(cats)))
    core.save(db)
    if added:
        # 加完立刻做一次精确匹配，标出本地已有
        core.match_library(db)
    msg = '已加入 %d 本' % added if added else '清单里都有了'
    if exists:
        msg += '（%d 本已存在）' % exists
    return {'ok': True, 'msg': msg, 'added': added, 'exists': exists, 'names': names[:20]}


def booklist_worker(url, cats=None):
    try:
        log('解析书单：%s' % url)
        items = core.import_booklist(url)
        log('书单解析到 %d 本，开始入库…' % len(items))
        res = add_books(items, cats, note='booklist')
        log(res['msg'])
    except Exception as e:
        log('书单导入失败：%r' % e)
    finally:
        with LOCK:
            RUN['running'] = False
            RUN['kind'] = ''


def titles_worker(lines, cats=None):
    try:
        log('批量搜书名 %d 个…' % len(lines))
        hits = []
        missing = []
        for q in lines:
            cands = core.search(q, 20)
            if not cands:
                log('✗ 搜不到：%s' % q[:60])
                missing.append(q)
                continue
            ranked = sorted(cands, key=lambda b: core.grade(q, b), reverse=True)
            best, sc = ranked[0], core.grade(q, ranked[0])
            if sc < 0.72:
                log('? 不确定：%s → %s (%.2f)' % (q[:40], best.get('name', '')[:40], sc))
                continue
            hits.append(best)
        if missing:
            db = core.load()
            n = 0
            for q in missing:
                if core.add_missing(db, q, '', note='批量搜书未找到'):
                    n += 1
            if n:
                core.save(db)
            log('已把 %d 本搜不到的记为「未找到」' % n)
        if hits:
            res = add_books(hits, cats, note='titles')
            log(res['msg'])
    except Exception as e:
        log('批量加入失败：%r' % e)
    finally:
        with LOCK:
            RUN['running'] = False
            RUN['kind'] = ''


def run_worker(maxn=0, order='size', workers=3, force=False, only=None):
    try:
        with LOCK:
            RUN.update(running=True, started=time.strftime('%H:%M:%S'), ok=0, fail=0,
                       skip=0, total=0, done=0, cap=0, workers=workers, kind='bulk')
        res = core.run_queue(maxn=maxn, order=order, workers=workers, only=only,
                             report=report, force=force)
        if res.get('error'):
            log(res['error'])
        with LOCK:
            RUN.update(ok=res.get('ok') or 0, fail=res.get('fail') or 0,
                       skip=res.get('skip') or 0, cap=res.get('cap') or 0,
                       done=(res.get('ok') or 0) + (res.get('fail') or 0))
        log('本轮结束：成功 %s / 失败 %s / 跳过 %s' % (res.get('ok'), res.get('fail'), res.get('skip')))
    except Exception as e:
        log('下载线程异常：%r' % e)
    finally:
        with LOCK:
            RUN['running'] = False
            RUN['kind'] = ''


def single_worker(keys, force=False):
    """下载所选：多条时并发（每本一个线程），共用 STOP 与额度。"""
    keys = [k for k in keys if k]
    if not keys:
        return
    workers = min(8, max(1, len(keys)))

    def rep(uid, state, pct, msg):
        report(uid, state, pct, msg)
        if state in ('done', 'fail', 'skip'):
            with LOCK:
                RUN['done'] = RUN.get('done', 0) + 1
                if state == 'done':
                    RUN['ok'] = RUN.get('ok', 0) + 1
                elif state == 'skip':
                    RUN['skip'] = RUN.get('skip', 0) + 1
                else:
                    RUN['fail'] = RUN.get('fail', 0) + 1

    try:
        core.STOP.clear()
        with LOCK:
            RUN.update(running=True, started=time.strftime('%H:%M:%S'), ok=0, fail=0,
                       skip=0, total=len(keys), done=0, cap=len(keys),
                       workers=workers, kind='single')
        q = queue.Queue()
        for k in keys:
            q.put(k)

        def work():
            while not core.STOP.is_set():
                try:
                    uid = q.get_nowait()
                except queue.Empty:
                    return
                try:
                    core.download_one(uid, rep, force=force)
                except Exception as e:
                    log('下载异常：%r' % e)
                    rep(uid, 'fail', 0, '下载线程异常')

        ts = [threading.Thread(target=work, daemon=True) for _ in range(workers)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        if core.STOP.is_set():
            log('已停止')
    except Exception as e:
        log('下载线程异常：%r' % e)
    finally:
        with LOCK:
            RUN['running'] = False
            RUN['kind'] = ''


# ---------------- HTTP ----------------

class Handler(BaseHTTPRequestHandler):
    server_version = 'ZLIB-UI/2.0'
    protocol_version = 'HTTP/1.1'

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype='application/json; charset=utf-8', extra=None):
        data = body if isinstance(body, bytes) else body.encode('utf-8')
        gz = False
        if len(data) > 4096 and 'gzip' in (self.headers.get('Accept-Encoding') or ''):
            import gzip
            data = gzip.compress(data, 5)
            gz = True
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        if gz:
            self.send_header('Content-Encoding', 'gzip')
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False))

    def _body(self):
        n = int(self.headers.get('Content-Length') or 0)
        raw = self.rfile.read(n) if n else b'{}'
        try:
            return json.loads(raw.decode('utf-8') or '{}')
        except Exception:
            return {}

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        path, qs = u.path, urllib.parse.parse_qs(u.query)
        try:
            if path == '/api/state':
                return self._json(state_payload())
            if path == '/api/live':
                return self._json(live_payload())
            if path == '/api/cats':
                return self._json(core.load_cats())
            if path == '/api/library':
                lib = core.load_lib()
                s = core.library_summary(lib)
                s['sample'] = [f.get('path') for f in (lib.get('files') or [])[:8]]
                return self._json(s)
            if path == '/api/links.csv':
                p = core.export_links_csv()
                return self._file_download(p, '下载链接.csv')
            if path == '/api/export.csv':
                core.save(core.load())
                return self._file_download(os.path.join(core.ROOT, '清单.csv'), '清单.csv')
            if path in ('/', '/index.html'):
                return self._file('index.html')
            return self._file(path.lstrip('/'))
        except Exception as e:
            return self._json({'ok': False, 'msg': '服务端错误：%r' % e}, 500)

    def _file_download(self, path, name):
        if not os.path.exists(path):
            return self._json({'ok': False, 'msg': '文件还没生成'}, 404)
        data = open(path, 'rb').read()
        self._send(200, data, 'text/csv; charset=utf-8',
                   {'Content-Disposition': 'attachment; filename="%s"' %
                                           urllib.parse.quote(name)})

    def _file(self, name):
        full = os.path.normpath(os.path.join(UI_DIR, name))
        if not full.startswith(os.path.normpath(UI_DIR)) or not os.path.exists(full):
            return self._send(404, 'not found', 'text/plain; charset=utf-8')
        ext = os.path.splitext(full)[1].lower()
        ctype = {'.html': 'text/html; charset=utf-8',
                 '.js': 'application/javascript; charset=utf-8',
                 '.css': 'text/css; charset=utf-8',
                 '.svg': 'image/svg+xml', '.png': 'image/png',
                 '.ico': 'image/x-icon'}.get(ext, 'application/octet-stream')
        with open(full, 'rb') as f:
            self._send(200, f.read(), ctype)

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        d = self._body()
        try:
            return self._post(path, d)
        except Exception as e:
            return self._json({'ok': False, 'msg': '服务端错误：%r' % e}, 500)

    def _post(self, path, d):
        if path == '/api/search':
            q = (d.get('q') or '').strip()
            if not q:
                return self._json({'books': []})
            books = core.search(q, int(d.get('count') or 24))
            ranked = sorted(books, key=lambda b: core.grade(q, b), reverse=True)
            out = []
            for b in ranked[:20]:
                item = _book_to_item(b)
                out.append({**item, 'score': round(core.grade(q, b), 3),
                            'has': bool(core.have_hit({'title': item['name']}))})
            return self._json({'books': out})

        if path == '/api/add':
            books = d.get('books')
            if not books and d.get('book'):
                books = [d['book']]
            return self._json(add_books(books or [], d.get('cats') or [],
                                        d.get('note') or ''))

        if path == '/api/addurl':
            url = (d.get('url') or '').strip()
            if not url:
                return self._json({'ok': False, 'msg': '缺少链接'})
            m = re.search(r'/book/([^/]+)/([^/?#]+)', url)
            slug = url.rstrip('/').split('/')[-1]
            slug = re.sub(r'\.html?$', '', slug).replace('-', ' ').replace('_', ' ')
            q = slug or ' '.join(m.groups()) if m else slug
            cands = core.search(q, 20) if q else []
            ranked = sorted(cands, key=lambda b: core.grade(q, b), reverse=True)
            if m:
                for b in ranked:
                    if str(b.get('id')) == m.group(1):
                        return self._json({'ok': True, 'books': [{
                            **_book_to_item(b), 'score': 1.0, 'has': False}]})
            out = [{**_book_to_item(b), 'score': round(core.grade(q, b), 3),
                    'has': bool(core.have_hit({'title': b.get('name') or ''}))}
                   for b in ranked[:8]]
            return self._json({'ok': bool(out), 'books': out,
                               'msg': '' if out else '按书名反查不到'})

        if path == '/api/addbooklist':
            url = (d.get('url') or '').strip()
            if 'booklist' not in url and '/list/' not in url:
                return self._json({'ok': False, 'msg': '这不是书单链接'})
            with LOCK:
                if RUN['running']:
                    return self._json({'ok': False, 'msg': '已有任务在跑，稍等'})
                RUN.update(running=True, kind='booklist', started=time.strftime('%H:%M:%S'),
                           log=[], ok=0, fail=0, skip=0)
            threading.Thread(target=booklist_worker, args=(url, d.get('cats') or []),
                             daemon=True).start()
            return self._json({'ok': True, 'msg': '开始解析书单'})

        if path == '/api/addtitles':
            lines = [x.strip() for x in (d.get('lines') or '').split('\n') if x.strip()]
            if not lines:
                return self._json({'ok': False, 'msg': '没有书名'})
            with LOCK:
                if RUN['running']:
                    return self._json({'ok': False, 'msg': '已有任务在跑，稍等'})
                RUN.update(running=True, kind='titles', started=time.strftime('%H:%M:%S'),
                           log=[], ok=0, fail=0, skip=0, total=len(lines), done=0)
            threading.Thread(target=titles_worker, args=(lines, d.get('cats') or []),
                             daemon=True).start()
            return self._json({'ok': True, 'msg': '开始批量搜书'})

        if path == '/api/read/add':
            text = (d.get('text') or '').strip()
            if not text:
                return self._json({'ok': False, 'msg': '没有内容'})
            db = core.load()
            rows, errs = core.read_parse(text)
            if not rows:
                return self._json({'ok': False,
                                   'msg': '没有可登记的书：书名和作者都要填',
                                   'errors': errs[:20]})
            added, updated, skipped = core.read_add(db, rows)
            if added or updated:
                core.save(db)
                try:
                    core.export_links_csv(db)
                except OSError:
                    pass
            msg = '登记已读 %d 本' % len(added)
            if updated:
                msg += '，%d 本从清单转为已读' % len(updated)
            if skipped:
                msg += '，跳过 %d 本（书名+作者重复）' % len(skipped)
            if errs:
                msg += '，%d 行缺书名/作者' % len(errs)
            return self._json({'ok': True, 'msg': msg, 'added': len(added),
                               'updated': len(updated),
                               'skipped': skipped[:20], 'errors': errs[:20]})

        if path == '/api/item/update':
            it = core.edit_item(d.get('key') or '', d.get('title'), d.get('author'),
                                d.get('year'), d.get('note'))
            if not it:
                return self._json({'ok': False, 'msg': '清单里没有这条'})
            return self._json({'ok': True, 'msg': '已保存书名/作者'})

        if path == '/api/remove':
            keys = set(d.get('keys') or ([d['key']] if d.get('key') else []))
            if not keys:
                return self._json({'ok': False, 'msg': '没有选中'})
            db = core.load()
            before = len(db['items'])
            db['items'] = [x for x in db['items']
                           if x.get('key') not in keys and x.get('id') not in keys]
            core.save(db)
            return self._json({'ok': True, 'msg': '已移除 %d 本' % (before - len(db['items']))})

        if path == '/api/assign':
            keys = d.get('keys') or []
            cats = d.get('cats') or []
            mode = d.get('mode') or 'add'
            db = core.load()
            n = core.assign_cats(db, keys, cats, mode)
            core.save(db)
            return self._json({'ok': True, 'msg': '已更新 %d 本分类' % n})

        if path == '/api/autocat':
            keys = set(d.get('keys') or [])
            db = core.load()
            n = 0
            for it in db['items']:
                if not keys or it.get('key') in keys or it.get('id') in keys:
                    it['cats'] = core.auto_cats(it)
                    n += 1
            core.save(db)
            return self._json({'ok': True, 'msg': '已自动分类 %d 本' % n})

        if path == '/api/status':
            keys = set(d.get('keys') or [])
            status = d.get('status') or 'pending'
            db = core.load()
            n = 0
            for it in db['items']:
                if not keys or it.get('key') in keys or it.get('id') in keys:
                    it['status'] = status
                    if status == 'pending':
                        it['downloaded'] = ''
                    n += 1
            core.save(db)
            return self._json({'ok': True, 'msg': '已更新 %d 本' % n})

        if path == '/api/download':
            keys = d.get('keys') or ([d['key']] if d.get('key') else [])
            if not keys:
                return self._json({'ok': False, 'msg': '没有选中'})
            force = bool(d.get('force'))
            threading.Thread(target=single_worker, args=(keys, force), daemon=True).start()
            return self._json({'ok': True, 'msg': '开始下载 %d 本' % len(keys)})

        if path == '/api/run':
            with LOCK:
                if RUN['running']:
                    return self._json({'ok': False, 'msg': '已有任务在跑'})
            workers = int(d.get('workers') or core.cfg().get('workers') or 3)
            threading.Thread(target=run_worker,
                             args=(int(d.get('max') or 0), d.get('order') or 'size',
                                   workers, bool(d.get('force')), d.get('only') or None),
                             daemon=True).start()
            return self._json({'ok': True, 'msg': '开始并发下载'})

        if path == '/api/run/stop':
            core.STOP.set()
            return self._json({'ok': True, 'msg': '已请求停止，正在收尾'})

        if path == '/api/library/scan':
            dirs = d.get('dirs') or None
            t0 = time.time()
            lib = core.scan_library(dirs)
            n = core.match_library(lib=lib)
            return self._json({'ok': True, 'msg': '扫描 %d 个文件，匹配 %d 本（%.1fs）'
                               % (len(lib.get('files') or []), n, time.time() - t0),
                               'library': core.library_summary(lib)})

        if path == '/api/cats':
            db = d.get('db')
            if not isinstance(db, dict) or 'groups' not in db:
                return self._json({'ok': False, 'msg': '分类结构不对'})
            json.dump(db, open(core.CATS, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
            return self._json({'ok': True, 'msg': '分类已保存'})

        if path == '/api/config':
            c = core.cfg()
            for k in ('download_dir', 'domain'):
                if d.get(k):
                    c[k] = str(d[k]).strip()
            for k in ('workers',):
                if d.get(k):
                    c[k] = max(1, min(8, int(d[k])))
            for k in ('skip_existing', 'validate_pdf', 'organize'):
                if k in d:
                    c[k] = bool(d[k])
            if 'library_dirs' in d and isinstance(d['library_dirs'], list):
                c['library_dirs'] = [str(x).strip() for x in d['library_dirs'] if str(x).strip()]
            if c.get('download_dir'):
                os.makedirs(c['download_dir'], exist_ok=True)
            core.cfg_set(**c)
            return self._json({'ok': True, 'msg': '设置已保存', 'config': c})

        if path == '/api/open':
            p = d.get('path') or ''
            if not p and d.get('key'):
                it = core.find(core.load(), d['key'])
                p = (it or {}).get('path') or ''
            if p and os.path.exists(p):
                subprocess.Popen(['explorer', '/select,', os.path.normpath(p)])
                return self._json({'ok': True, 'msg': '已在资源管理器选中'})
            folder = core.cfg().get('download_dir') or ''
            if not os.path.isdir(folder):
                os.makedirs(folder, exist_ok=True)
            subprocess.Popen(['explorer', os.path.normpath(folder)])
            return self._json({'ok': True, 'msg': '已打开下载目录'})

        if path == '/api/resolve':
            db = core.load()
            keys = set(d.get('keys') or [])
            n = 0
            for it in db['items']:
                if keys and it.get('key') not in keys and it.get('id') not in keys:
                    continue
                if it.get('url') and it.get('dl'):
                    continue
                before = (it.get('url'), it.get('dl'))
                core.resolve_link(it, db)
                if (it.get('url'), it.get('dl')) != before:
                    n += 1
            core.save(db)
            return self._json({'ok': True, 'msg': '补齐了 %d 条链接' % n})

        return self._json({'ok': False, 'msg': 'unknown api'}, 404)


def main():
    os.makedirs(UI_DIR, exist_ok=True)
    srv = ThreadingHTTPServer(('127.0.0.1', PORT), Handler)
    srv.daemon_threads = True
    url = 'http://127.0.0.1:%d/' % PORT
    print('UI:', url, flush=True)
    profile_cached(0)
    if '--no-browser' not in sys.argv:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    srv.serve_forever()


if __name__ == '__main__':
    main()
