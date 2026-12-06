#!/usr/bin/env python
"""zlibbook.py — Z-Library 书单队列管理器

用法:
  python zlibbook.py add --search "Marlo in Spades"          # 搜标题，自动取最匹配的一本加入清单
  python zlibbook.py add --search "Marlo in Spades" --pick 2  # 显示候选后取第 2 个
  python zlibbook.py add --id 5234170:345920 --title "Marlo in Spades"
  python zlibbook.py add --booklist https://zlib.bz/booklist/2648287/3cd486/marlo.html
  python zlibbook.py list                                    # 看清单
  python zlibbook.py remove <id:hash>                        # 从清单移除（不想下了）
  python zlibbook.py done <id:hash> --path "E:\\x.pdf"       # 手动标记已下载
  python zlibbook.py run [--max 10] [--order size|added]     # 按额度下载，自动打勾、记账、清清单
  python zlibbook.py status                                  # 额度 + 队列概况
  python zlibbook.py csv                                     # 重新导出 清单.csv / 下载记录.csv
"""
import argparse
import csv
import datetime as dt
import difflib
import hashlib
import itertools
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import urllib.parse

ZLIB = None  # 由 zlib_exe() 惰性解析


def find_zlib():
    """按 环境变量 → PATH → winget 包目录 的顺序找 zlib 可执行文件。"""
    env = os.environ.get('ZLIB_EXE')
    if env and os.path.exists(env):
        return env
    from shutil import which
    for name in ('zlib', 'zlib.exe'):
        p = which(name)
        if p:
            return p
    local = os.environ.get('LOCALAPPDATA') or os.path.join(os.path.expanduser('~'), 'AppData', 'Local')
    base = os.path.join(local, 'Microsoft', 'WinGet', 'Packages')
    if os.path.isdir(base):
        cands = []
        for d in os.listdir(base):
            if d.lower().startswith('heartleo.zlib'):
                p = os.path.join(base, d, 'zlib.exe')
                if os.path.exists(p):
                    cands.append(p)
        if cands:
            cands.sort(key=os.path.getmtime, reverse=True)   # 多版本取最新的
            return cands[0]
    raise SystemExit('找不到 zlib.exe：先 winget install --id heartleo.zlib，'
                     '或用环境变量 ZLIB_EXE 指定完整路径。')


def zlib_exe():
    global ZLIB
    if not ZLIB:
        ZLIB = find_zlib()
    return ZLIB
ROOT = os.environ.get('ZLIB_HOME') or os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data')
DATA = os.path.join(ROOT, 'wishlist.json')
HIST = os.path.join(ROOT, 'history.jsonl')
CFG = os.path.join(ROOT, 'config.json')
CATS = os.path.join(ROOT, 'categories.json')
LIB = os.path.join(ROOT, 'library.json')
DEFAULT_DOWNLOAD_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'Z-Library 下载')
DEFAULT_CFG = {
    'download_dir': DEFAULT_DOWNLOAD_DIR,
    'library_dirs': [],          # 空 = [下载目录, 下载目录的上级]
    'domain': 'https://zlib.bz',
    'workers': 3,                # 同时下载数
    'organize': True,            # 新下载按分类落到子文件夹
    'skip_existing': True,       # 书库/本地已有的不再下载
    'validate_pdf': True,
}

DEFAULT_CATS = {
    'groups': [
        {'name': '领域', 'color': '#B4552D', 'cats': [
            '纸牌', '手法技巧', '近景', '心灵/读心', '硬币/纸币',
            '舞台/幻术', '理论/历史', '杂志期刊', '中文书', '其他',
        ]},
        {'name': '人物', 'color': '#2F6B5E', 'cats': [
            'Ed Marlo', 'Dai Vernon', 'Jon Racherbaumer', 'Lewis Ganson',
            'Bruce Cervon', 'Simon Aronson', 'Juan Tamariz', 'Arturo Ascanio',
            'Michael Close', 'Tommy Wonder', 'Slydini', 'Karl Fulves',
        ]},
    ],
    'rules': {
        '领域/纸牌': ['card', 'cards', 'deck', 'poker', 'shuffle', 'riffle', 'ace', 'spread',
                     'fan', 'packet', 'cut', 'bridge', 'monte', 'poker deal'],
        '领域/手法技巧': ['move', 'moves', 'sleight', 'sleights', 'control', 'palming', 'palm',
                      'double lift', 'pass', 'false count', 'change', 'switch', 'force'],
        '领域/近景': ['close-up', 'close up', 'closeup', 'table', 'impromptu', 'walk-around',
                    'parlour', 'parlor', 'stand-up', 'strolling'],
        '领域/心灵/读心': ['mentalism', 'mentalist', 'mental', 'mind', 'psychic', 'telepathy',
                       'cold reading', 'thought', 'prediction', 'hypnos', 'billet', 'billets',
                       'q&a', 'spirit'],
        '领域/硬币/纸币': ['coin', 'coins', 'bill', 'bills', 'currency', 'banknote', 'money',
                       'half dollar', 'dollar'],
        '领域/舞台/幻术': ['stage', 'illusion', 'levitation', 'vanish', 'production', 'escapology',
                       'escape', 'box', 'cabinet', 'sawing'],
        '领域/理论/历史': ['history', 'theory', 'bibliography', 'biography', 'essays', 'philosophy',
                        'psychology', 'research', 'index', 'annotated'],
        '领域/杂志期刊': ['magazine', 'journal', 'vol.', 'volume', 'issue', 'ibidem', 'genii',
                       'linking ring', 'sphinx', 'precursor', 'apocalypse', 'hierophant',
                       'chronicle', 'conjurer', 'monthly'],
        '领域/其他': ['anthology', 'collection', 'compilation', 'encyclopedia', 'cyclopedia',
                   'miscellany', 'omnibus', 'reader'],
        '人物/Ed Marlo': ['marlo'],
        '人物/Dai Vernon': ['vernon'],
        '人物/Jon Racherbaumer': ['racherbaumer'],
        '人物/Lewis Ganson': ['ganson'],
        '人物/Bruce Cervon': ['cervon'],
        '人物/Simon Aronson': ['aronson'],
        '人物/Juan Tamariz': ['tamariz'],
        '人物/Arturo Ascanio': ['ascanio'],
        '人物/Michael Close': ['michael close'],
        '人物/Tommy Wonder': ['tommy wonder'],
        '人物/Slydini': ['slydini'],
        '人物/Karl Fulves': ['fulves'],
    },
}

FILE_EXTS = {'.pdf', '.epub', '.djvu', '.djv', '.mobi', '.azw3', '.azw', '.cbz', '.cbr', '.fb2', '.txt'}
SKIP_DIRS = {'data', 'ui', 'docs', '.git', 'node_modules', '$RECYCLE.BIN', 'System Volume Information'}
STATUS_ZH = {'pending': '待获取', 'done': '已有',
             'read': '已读', 'missing': '未找到'}

_SAVE_LOCK = threading.RLock()
STOP = threading.Event()        # UI 的「停止」开关，run_queue 的 worker 会检查


def today():
    return dt.datetime.now().strftime('%Y-%m-%d %H:%M')


def ensure_dirs():
    os.makedirs(ROOT, exist_ok=True)
    if not os.path.exists(CFG):
        json.dump(DEFAULT_CFG, open(CFG, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    if not os.path.exists(CATS):
        json.dump(DEFAULT_CATS, open(CATS, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    os.makedirs(cfg()['download_dir'], exist_ok=True)


_CFG_CACHE = {'mtime': None, 'data': None}


def cfg():
    try:
        m = os.stat(CFG).st_mtime_ns
    except OSError:
        m = None
    if _CFG_CACHE['data'] is not None and _CFG_CACHE['mtime'] == m:
        return dict(_CFG_CACHE['data'])
    try:
        raw = json.load(open(CFG, encoding='utf-8'))
    except Exception:
        raw = {}
    c = dict(DEFAULT_CFG)
    if isinstance(raw, dict):
        c.update({k: v for k, v in raw.items() if v is not None})
    _CFG_CACHE.update(mtime=m, data=c)
    return dict(c)


def cfg_set(**kw):
    c = cfg()
    c.update({k: v for k, v in kw.items() if v is not None})
    json.dump(c, open(CFG, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    _CFG_CACHE.update(mtime=None, data=None)
    return cfg()


def library_dirs(c=None):
    c = c or cfg()
    ds = [d for d in (c.get('library_dirs') or []) if d]
    if not ds:
        d = c.get('download_dir') or DEFAULT_DOWNLOAD_DIR
        ds = [d, os.path.dirname(os.path.abspath(d))]
    out, seen = [], set()
    for d in ds:
        p = os.path.abspath(d)
        if p not in seen and os.path.isdir(p):
            seen.add(p)
            out.append(p)
    return out


def load_cats():
    try:
        c = json.load(open(CATS, encoding='utf-8'))
        if isinstance(c, dict) and isinstance(c.get('groups'), list):
            c.setdefault('rules', {})
            return c
    except Exception:
        pass
    return json.loads(json.dumps(DEFAULT_CATS))


def load_lib():
    try:
        return json.load(open(LIB, encoding='utf-8'))
    except Exception:
        return {'updated': '', 'roots': [], 'files': []}


def _backfill_keys(db):
    """历史条目可能没有 id/hash/key（早期版本添加的），按标题给一个稳定 key。"""
    for it in db.get('items', []):
        if str(it.get('key') or '').strip():
            continue
        bid, h = split_id(it)
        if not bid:
            bid = 'local-' + hashlib.md5((norm(it.get('title', '')) or 'x').encode('utf-8')).hexdigest()[:8]
            it['id'] = bid
        it['key'] = f'{bid}:{h}'
    return db


def load():
    if not os.path.exists(DATA):
        return {'items': []}
    try:
        d = json.load(open(DATA, encoding='utf-8'))
        if isinstance(d, list):
            d = {'items': d}
        d.setdefault('items', [])
        return _backfill_keys(d)
    except Exception as e:
        raise SystemExit('wishlist.json 读取失败：%r' % e)


def _write(db):
    tmp = DATA + '.%d.tmp' % threading.get_ident()
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(db, f, ensure_ascii=False, indent=1)
    last = None
    for _ in range(40):
        try:
            os.replace(tmp, DATA)
            last = None
            break
        except PermissionError as e:
            last = e
            time.sleep(0.05)
    if last is not None:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise last
    try:
        export_csv(db)
    except OSError:
        pass


def save(db):
    with _SAVE_LOCK:
        _write(db)


def update_item(k, **fields):
    """按 key（id:hash 或 id）改一条并立刻落盘，给并发下载用。"""
    with _SAVE_LOCK:
        db = load()
        it = find(db, k)
        if not it:
            return None
        it.update(fields)
        _write(db)
        return it


def zcall(args, timeout=1800):
    r = subprocess.run([zlib_exe()] + args, capture_output=True, text=True,
                       encoding='utf-8', errors='replace', timeout=timeout)
    return r.returncode, (r.stdout or '').strip(), (r.stderr or '').strip()


def profile():
    rc, out, err = zcall(['profile', '--json'], timeout=120)
    try:
        return json.loads(out)
    except Exception:
        return {'daily_remaining': None, 'error': (err or out)[:200]}


def search(q, count=20, page=1):
    args = ['search', q, '--json', '--count', str(count)]
    if page and page > 1:
        args += ['--page', str(page)]
    rc, out, err = zcall(args, timeout=240)
    try:
        return json.loads(out).get('books', [])
    except Exception:
        print(f'  搜索失败: {(err or out)[:160]}', file=sys.stderr)
        return []


def norm(s):
    s = unicodedata.normalize('NFKD', s or '')
    s = ''.join(ch for ch in s if not unicodedata.combining(ch))
    s = re.sub(r'[^0-9a-zA-Z\u4e00-\u9fff]+', ' ', s.lower())
    return re.sub(r'\s+', ' ', s).strip()


# ---------------- 书名 + 作者 查重 ----------------
# 书名和作者是判断「同一本书」的关键信息：书名规范化后必须相等，
# 作者允许 Ed/Edward、Jon/John 这类缩写差异；只有一方缺作者时按书名算重复（保守）。

def norm_author(a):
    a = re.sub(r'\([^)]*\)|\[[^\]]*\]', ' ', a or '')
    a = re.sub(r'\bet\.?\s*al\.?', ' ', a, flags=re.I)
    return norm(a)


def _first_author(a):
    """多作者取第一作者：'Bruce Cervon, Keith Burns' → 'Bruce Cervon'。"""
    a = re.split(r';|、| and |&|,', a or '')[0]
    return norm_author(a)


def authors_match(a, b):
    ta, tb = _first_author(a).split(), _first_author(b).split()
    if not ta or not tb:
        return False
    if ta == tb:
        return True
    if ta[-1] != tb[-1]:
        return False
    fa, fb = ta[:-1], tb[:-1]
    if not fa or not fb:
        return True                     # 只写了姓
    na, nb = fa[0], fb[0]
    return na[0] == nb[0] or na.startswith(nb) or nb.startswith(na)


def same_book(title, author, other):
    t1, t2 = norm(title), norm(other.get('title'))
    if not t1 or t1 != t2:
        return False
    a1, a2 = norm_author(author), norm_author(other.get('author'))
    if not a1 or not a2:
        return True                     # 缺作者：按书名算重复
    return authors_match(author, other.get('author'))


def find_dup(db, title, author, exclude_key=None):
    for x in db.get('items') or []:
        if exclude_key and x.get('key') == exclude_key:
            continue
        if same_book(title, author, x):
            return x
    return None


# ---------------- 分类 ----------------

def tag_parts(tag):
    if '/' in (tag or ''):
        g, n = tag.split('/', 1)
        return g, n
    return '', tag or ''


def _kw_hit(kw, hay):
    kw = kw.lower().strip()
    if not kw:
        return False
    if re.search(r'[\u4e00-\u9fff]', kw):
        return kw in hay
    return re.search(r'(?<![a-z0-9])' + re.escape(kw) + r'(?![a-z0-9])', hay) is not None


def auto_cats(it, catdb=None, max_tags=8):
    """按标题/作者关键词自动打标签（保留已有）。"""
    cd = catdb or load_cats()
    hay = ((it.get('title') or '') + ' ' + (it.get('author') or '')).lower()
    out = list(it.get('cats') or [])
    for tag, kws in (cd.get('rules') or {}).items():
        if tag in out:
            continue
        if any(_kw_hit(k, hay) for k in kws):
            out.append(tag)
            if len(out) >= max_tags:
                break
    if re.search(r'[\u4e00-\u9fff]', it.get('title') or '') and '领域/中文书' not in out:
        out.append('领域/中文书')
    return out


def cat_summary(items, catdb=None):
    cd = catdb or load_cats()
    groups = []
    for g in cd.get('groups') or []:
        cats, total = [], 0
        for name in g.get('cats') or []:
            tag = '%s/%s' % (g['name'], name)
            n = sum(1 for it in items if tag in (it.get('cats') or []))
            cats.append({'tag': tag, 'name': name, 'count': n})
            total += n
        groups.append({'name': g.get('name'), 'color': g.get('color') or '#8a7f72',
                       'cats': cats, 'count': total})
    uncat = sum(1 for it in items if not (it.get('cats') or []))
    return {'groups': groups, 'uncat': uncat}


def assign_cats(db, keys, cats, mode='add'):
    """mode: add / remove / set。返回受影响的条数。"""
    keys = list(keys or [])
    cats = [c for c in (cats or []) if c]
    n = 0
    for it in db.get('items') or []:
        if keys and it.get('key') not in keys and it.get('id') not in keys:
            continue
        cur = list(it.get('cats') or [])
        if mode == 'set':
            new = cats
        elif mode == 'remove':
            new = [x for x in cur if x not in cats]
        else:
            new = cur + [x for x in cats if x not in cur]
        if new != cur:
            it['cats'] = new
            n += 1
    return n


# ---------------- 本地书库（去重） ----------------

def file_norm(fn):
    s = os.path.splitext(fn)[0]
    s = re.sub(r'[\(\[]\s*(z-?lib(?:rary)?|libgen|1lib|annas?[ _-]?archive)[^\)\]]*[\)\]]',
               ' ', s, flags=re.I)
    s = re.sub(r'[\(\[]\s*(?:retail|scan|ocr|true ?pdf|epub|pdf|v\d+|\d{1,4})\s*[\)\]]\s*$',
               ' ', s, flags=re.I)
    s = re.sub(r'[-_.]+', ' ', s)
    return norm(s)


def scan_library(dirs=None, progress=None):
    """扫本地目录，建 library.json。"""
    c = cfg()
    dirs = [os.path.abspath(d) for d in (dirs or library_dirs(c))]
    files, seen = [], set()
    for root in dirs:
        if not os.path.isdir(root):
            continue
        for dp, dns, fns in os.walk(root):
            dns[:] = [d for d in dns if d not in SKIP_DIRS and not d.startswith('.')]
            for fn in fns:
                ext = os.path.splitext(fn)[1].lower()
                if ext not in FILE_EXTS:
                    continue
                full = os.path.join(dp, fn)
                key = os.path.normcase(os.path.abspath(full))
                if key in seen:
                    continue
                try:
                    st = os.stat(full)
                except OSError:
                    continue
                seen.add(key)
                files.append({
                    'path': full,
                    'name': fn,
                    'norm': file_norm(fn),
                    'size': st.st_size,
                    'mtime': dt.datetime.fromtimestamp(st.st_mtime).strftime('%Y-%m-%d'),
                })
                if progress and len(files) % 200 == 0:
                    progress(len(files))
    lib = {'updated': today(), 'roots': dirs, 'files': files}
    with _SAVE_LOCK:
        json.dump(lib, open(LIB, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    return lib


def match_library(db=None, lib=None):
    """把本地书库文件匹配到清单条目：只认规范化标题完全一致；命中即归入「已有」。"""
    db = db or load()
    lib = lib or load_lib()
    exact = {}
    for f in lib.get('files') or []:
        n = f.get('norm') or ''
        if n and n not in exact:
            exact[n] = f
    matched = 0
    for it in db.get('items') or []:
        it.pop('maybe', None)                      # 旧版本留下的疑似标记，直接清掉
        local = it.get('path') or ''
        prev_kind = it.get('have_kind') or ''
        if it.get('status') == 'done' and local and os.path.exists(local):
            it['have'] = True
            it['have_path'] = local
            it['have_kind'] = 'downloaded'
            matched += 1
            continue
        f = exact.get(norm(it.get('title'))) if it.get('title') else None
        it['have'] = bool(f)
        it['have_path'] = f['path'] if f else ''
        it['have_size'] = f['size'] if f else 0
        it['have_kind'] = 'library' if f else ''
        if f:
            matched += 1
            if it.get('status') in ('pending', 'failed', 'missing'):
                it['status'] = 'done'              # 书库里已经有这本
        elif prev_kind == 'library' and it.get('status') == 'done' and not local:
            it['status'] = 'pending'               # 之前因书库命中而标已有，文件不在了
    with _SAVE_LOCK:
        _write(db)
    return matched


def library_summary(lib=None):
    lib = lib or load_lib()
    files = lib.get('files') or []
    return {'count': len(files), 'updated': lib.get('updated') or '',
            'roots': lib.get('roots') or [],
            'size': sum(f.get('size') or 0 for f in files)}


# ---------------- 链接 ----------------

def domain():
    return (cfg().get('domain') or 'https://zlib.bz').rstrip('/')


def book_url(it):
    if it.get('url'):
        return it['url']
    bid, h = split_id(it)
    if bid.isdigit() and h:
        return '%s/book/%s/%s/' % (domain(), bid, h)
    return search_url(it)


def search_url(it):
    q = (it.get('title') or '').strip()
    return '%s/s/%s' % (domain(), urllib.parse.quote(q)) if q else domain()


def download_url(it):
    if it.get('dl'):
        return it['dl']
    bid, h = split_id(it)
    if bid.isdigit() and h:
        return '%s/eapi/book/%s/%s/file' % (domain(), bid, h)
    return ''


def resolve_link(it, db=None):
    """缺 url/下载链时搜一次，补进清单。返回更新后的条目。"""
    if not it.get('hash'):
        resolve_hash(it)
    if not it.get('url') or not it.get('dl'):
        for b in search(it.get('title') or '', 20):
            b2, h2 = split_id(b)
            if b2 == str(it.get('id')) and h2:
                it['hash'] = h2
                it['key'] = '%s:%s' % (b2, h2)
                it['url'] = b.get('url') or it.get('url') or ''
                it['dl'] = b.get('download_url') or it.get('dl') or ''
                break
    if db is not None:
        with _SAVE_LOCK:
            _write(db)
    return it


def export_links_csv(db=None):
    db = db or load()
    p = os.path.join(ROOT, '下载链接.csv')
    with open(p, 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f)
        w.writerow(['标题', '作者', '状态', '大小', '分类', '书籍页', '直接下载'])
        for it in db.get('items') or []:
            w.writerow([it.get('title', ''), it.get('author', ''),
                        STATUS_ZH.get(it.get('status'), it.get('status', '')),
                        it.get('size', ''), '、'.join(it.get('cats') or []),
                        book_url(it), download_url(it)])
    return p


def split_id(it):
    bid = str(it.get('id', ''))
    h = str(it.get('hash', '') or '')
    if ':' in bid:
        bid, h2 = bid.split(':', 1)
        h = h or h2.strip()
    return bid.strip(), h.strip()


def key(it):
    bid, h = split_id(it)
    return f'{bid}:{h}'


def find(db, k):
    for it in db['items']:
        if it['key'] == k or it['id'] == k:
            return it
    return None


def _authors_text(it):
    au = it.get('authors') or it.get('author') or ''
    if isinstance(au, str):
        return au
    return ', '.join(str(x) for x in au if x)


def add_item(db, it, note=''):
    k = key(it)
    title = it.get('name') or it.get('title') or ''
    author = _authors_text(it)
    if find(db, k):
        print(f"  已在清单: {title[:60]}")
        return False
    dup = find_dup(db, title, author)
    if dup:
        tag = '已读' if dup.get('status') == 'read' else dup.get('status') or ''
        print(f"  同书已在清单（书名+作者）: {dup.get('title', '')[:56]}  "
              f"{dup.get('author', '')}  [{tag}]")
        if dup.get('status') == 'pending' and not dup.get('key'):
            dup['key'] = k
        return False
    row = {
        'key': k, 'id': it['id'], 'hash': it['hash'],
        'title': title, 'author': author,
        'year': it.get('year', ''), 'size': it.get('size', ''),
        'pages': it.get('pages', ''), 'status': 'pending',
        'added': today(), 'downloaded': '', 'path': '', 'note': note,
        'url': it.get('url') or '', 'dl': it.get('download_url') or '',
        'ext': it.get('extension') or '', 'lang': it.get('language') or '',
    }
    row['cats'] = auto_cats(row)
    db['items'].append(row)
    hit = have_hit(row)
    if hit:
        print(f"  + {title[:60]}  [{it.get('size', '?')}]  书库已有：{os.path.basename(hit)}")
    else:
        print(f"  + {title[:64]}  [{it.get('size', '?')}]")
    return True


def have_hit(it):
    """单条快速查本地书库（不强依赖 match_library 全量扫描）。"""
    lib = load_lib()
    t = norm(it.get('title'))
    if not t:
        return ''
    for f in lib.get('files') or []:
        if f.get('norm') == t:
            return f.get('path') or ''
    return ''


def grade(query, book):
    return difflib.SequenceMatcher(None, norm(query), norm(book['name'])).ratio()


# ---------------- 已读 ----------------

def read_parse(text, require_author=True):
    """解析书本清单：每行「书名 | 作者 | 年份(可选) | 备注(可选)」，也认 CSV / 制表符。"""
    rows, errs = [], []
    for n, raw in enumerate((text or '').splitlines(), 1):
        line = raw.strip().lstrip('\ufeff')
        if not line or line.startswith('#'):
            continue
        if '\t' in line:
            parts = line.split('\t')
        elif '|' in line:
            parts = line.split('|')
        else:
            try:
                parts = next(csv.reader([line]))
            except Exception:
                parts = [line]
        parts = [p.strip() for p in parts]
        if len(parts) >= 2 and parts[0].lower() in ('title', '书名', '题名') \
                and parts[1].lower() in ('author', '作者'):
            continue
        title = parts[0] if parts else ''
        author = parts[1] if len(parts) > 1 else ''
        year = parts[2] if len(parts) > 2 else ''
        note = parts[3] if len(parts) > 3 else ''
        if not title:
            errs.append(f'第 {n} 行：没有书名')
            continue
        if require_author and not author:
            errs.append(f'「{title[:40]}」缺作者，已跳过')
            continue
        rows.append({'title': title, 'author': author, 'year': year, 'note': note})
    return rows, errs


def read_add(db, rows, source='已读'):
    """登记已读。书名+作者已在清单里的：
    - 已是已读 → 跳过；
    - 还在待获取/未找到 → 转为已读（不再下载），顺手补上缺的作者；
    - 作者缺失 → 用导入的作者补齐。
    返回 (新增, 从清单转为已读, 跳过)。
    """
    added, updated, skipped = [], [], []
    keys = {x.get('key') for x in db['items']}
    for r in rows:
        dup = find_dup(db, r['title'], r['author'])
        if dup:
            if dup.get('status') == 'read':
                skipped.append({'title': r['title'], 'author': r['author'], 'reason': '已读'})
                continue
            changed = False
            if not (dup.get('author') or '').strip() and r['author']:
                dup['author'] = r['author']
                changed = True
            if dup.get('status') in ('pending', 'missing'):
                dup['status'] = 'read'
                dup['note'] = dup.get('note') or '已读'
                changed = True
            if changed:
                updated.append(dup)
            else:
                skipped.append({'title': r['title'], 'author': r['author'],
                                'reason': '已在清单'})
            continue
        h = hashlib.md5((norm(r['title']) + '|' + norm_author(r['author']))
                        .encode('utf-8')).hexdigest()[:10]
        k = 'read:' + h
        while k in keys:
            k += 'x'
        row = {
            'key': k, 'id': '', 'hash': '', 'title': r['title'], 'author': r['author'],
            'year': r.get('year') or '', 'size': '', 'pages': '', 'status': 'read',
            'added': today(), 'downloaded': '', 'path': '',
            'note': r.get('note') or source,
            'url': '', 'dl': '', 'ext': '', 'lang': '',
        }
        row['cats'] = auto_cats(row)
        db['items'].append(row)
        keys.add(k)
        added.append(row)
    return added, updated, skipped


def edit_item(k, title=None, author=None, year=None, note=None):
    """改条目的书名/作者/年份/备注（作者项可手动补齐）。"""
    db = load()
    it = find(db, k)
    if not it:
        return None
    if title is not None and str(title).strip():
        it['title'] = str(title).strip()
    if author is not None:
        it['author'] = str(author).strip()
    if year is not None:
        it['year'] = str(year).strip()
    if note is not None:
        it['note'] = str(note).strip()
    with _SAVE_LOCK:
        _write(db)
    return it


def mark_read(k):
    db = load()
    it = find(db, k)
    if not it:
        return None
    if it.get('status') == 'read':
        return it
    it['status'] = 'read'
    if not it.get('note'):
        it['note'] = '已读'
    with _SAVE_LOCK:
        _write(db)
    return it


def add_missing(db, title, author='', year='', note='未找到'):
    """登记「想要但没找到」的书：书名必填，作者可留空（之后可编辑补上）。"""
    title, author = (title or '').strip(), (author or '').strip()
    if not title:
        return None
    dup = find_dup(db, title, author)
    if dup:
        return None
    h = hashlib.md5((norm(title) + '|' + norm_author(author)).encode('utf-8')).hexdigest()[:10]
    k = 'miss:' + h
    keys = {x.get('key') for x in db['items']}
    while k in keys:
        k += 'x'
    row = {
        'key': k, 'id': '', 'hash': '', 'title': title, 'author': author,
        'year': year or '', 'size': '', 'pages': '', 'status': 'missing',
        'added': today(), 'downloaded': '', 'path': '', 'note': note,
        'url': '', 'dl': '', 'ext': '', 'lang': '',
    }
    row['cats'] = auto_cats(row)
    db['items'].append(row)
    return row


def mark_missing(k):
    db = load()
    it = find(db, k)
    if not it:
        return None
    it['status'] = 'missing'
    if not it.get('note'):
        it['note'] = '想要但没找到'
    with _SAVE_LOCK:
        _write(db)
    return it


def export_csv(db):
    ensure = os.path.join(ROOT, '清单.csv')
    dm = domain()
    cols = ['状态', '标题', '作者', '年份', '大小', '页数', 'id:hash', '添加时间', '下载时间',
            '文件路径', '备注', '分类', '书籍页', '书库已有']
    with open(ensure, 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f)
        w.writerow(cols)
        for it in db['items']:
            bid, h = split_id(it)
            url = it.get('url') or (('%s/book/%s/%s/' % (dm, bid, h)) if bid and h
                                    else ('%s/s/%s' % (dm, urllib.parse.quote(it.get('title') or ''))
                                          if it.get('title') else dm))
            w.writerow([STATUS_ZH.get(it.get('status'), it.get('status', '')),
                        it.get('title', ''), it.get('author', ''),
                        it.get('year', ''), it.get('size', ''), it.get('pages', ''),
                        it.get('key', ''), it.get('added', ''), it.get('downloaded', ''),
                        it.get('path', ''), it.get('note', ''),
                        '、'.join(it.get('cats') or []), url,
                        it.get('have_path') or ''])
    hcsv = os.path.join(ROOT, '下载记录.csv')
    rows = []
    if os.path.exists(HIST):
        for line in open(HIST, encoding='utf-8'):
            line = line.strip()
            if line:
                try:
                    rows.append(json.loads(line))
                except Exception:
                    pass
    with open(hcsv, 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f)
        w.writerow(['时间', '标题', 'id:hash', '大小', '文件'])
        for r in rows:
            w.writerow([r.get('time', ''), r.get('title', ''), r.get('key', ''),
                        r.get('size', ''), r.get('path', '')])


def log_hist(it, path):
    rec = {'time': today(), 'key': it.get('key') or '', 'title': it.get('title') or '',
           'size': it['size'], 'path': path}
    with open(HIST, 'a', encoding='utf-8') as f:
        f.write(json.dumps(rec, ensure_ascii=False) + '\n')


# ---------------- commands ----------------

def cmd_add(a):
    db = load()
    added = 0
    if a.booklist:
        items = import_booklist(a.booklist)
        for it in items:
            if add_item(db, it, note='booklist'):
                added += 1
    elif a.id:
        if ':' in a.id:
            bid, h = a.id.split(':', 1)
        else:
            bid, h = a.id, ''
        title = a.title or ''
        if not h and title:
            cands = [b for b in search(title, 20) if str(b.get('id', '')).split(':')[0] == bid]
            if cands:
                h = cands[0]['hash']
        if not h:
            print('  需要 hash：用 --search "标题" 让它自动解析，或写成 id:hash')
            return
        it = {'id': bid, 'hash': h, 'name': title or f'book {bid}', 'authors': [],
              'size': '', 'pages': '', 'year': ''}
        if title:
            for b in search(title, 10):
                if str(b.get('id', '')).split(':')[0] == bid:
                    it = b
                    break
        if add_item(db, it, note=a.note or ''):
            added += 1
    elif a.titles:
        n_ok = n_skip = 0
        for line in open(a.titles, encoding='utf-8'):
            q = line.strip()
            if not q or q.startswith('#'):
                continue
            cands = search(q, 20)
            if not cands:
                print(f'  ✗ 搜不到: {q[:60]}')
                n_skip += 1
                continue
            ranked = sorted(cands, key=lambda b: grade(q, b), reverse=True)
            best = ranked[0]
            score = grade(q, best)
            if score < 0.72:
                print(f'  ? 不确定: {q[:50]} → 最佳 {best["name"][:50]} ({score:.2f})，先用 --search 单独看候选')
                n_skip += 1
                continue
            if add_item(db, best, note=a.note or 'titles'):
                n_ok += 1
                added += 1
        print(f'  批量导入: 成功 {n_ok}，跳过 {n_skip}')
    elif a.url:
        slug = a.url.rstrip('/').split('/')[-1]
        slug = re.sub(r'\.html?$', '', slug)
        q = slug.replace('-', ' ').replace('_', ' ')
        print('  按 URL 反查: ' + q)
        cands = search(q, 20)
        if not cands:
            return
        ranked = sorted(cands, key=lambda b: grade(q, b), reverse=True)
        for i, b in enumerate(ranked[:6], 1):
            authors = ', '.join(b.get('authors') or [])[:26]
            print('   %d. [%.2f] %s | %s | %s' % (i, grade(q, b), b['name'][:64], authors, b.get('size', '?')))
        it = ranked[(a.pick_url or 1) - 1]
        if add_item(db, it, note='url'):
            added += 1
    else:
        q = a.search
        if not q:
            print('  用法: add --search "书名" | --id 123:abcdef | --booklist URL | --titles file.txt')
            return
        cands = search(q, 20)
        if not cands:
            return
        ranked = sorted(cands, key=lambda b: grade(q, b), reverse=True)
        if a.pick:
            print('  候选：')
            for i, b in enumerate(ranked[:12], 1):
                print(f"   {i}. [{grade(q, b):.2f}] {b['name'][:64]} | {', '.join(b.get('authors') or [])[:26]} | {b.get('size','?')}")
            it = ranked[a.pick - 1]
            print(f'  → 选第 {a.pick} 个')
            if add_item(db, it):
                added += 1
        else:
            best = ranked[0]
            if grade(q, best) >= 0.72:
                if add_item(db, best):
                    added += 1
            else:
                print('  没有足够接近的结果，候选：')
                for i, b in enumerate(ranked[:8], 1):
                    print(f"   {i}. {b['name'][:70]} | {', '.join(b.get('authors') or [])[:30]} | {b.get('size','?')} | {key(b)}")
                print('  用 --pick N 指定')
                return
    if added:
        save(db)
    print(f'  新增 {added} 本，清单共 {len(db["items"])} 条')


def import_booklist(url):
    """用浏览器打开 booklist，取回每本书的 id，再用搜索解析 id:hash。"""
    from playwright.sync_api import sync_playwright
    out = []
    with sync_playwright() as pw:
        b = pw.chromium.launch(headless=True,
                               executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe',
                               args=['--disable-blink-features=AutomationControlled', '--no-sandbox'])
        ctx = b.new_context(user_agent=('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                                        '(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'),
                            viewport={'width': 1400, 'height': 1000}, locale='en-US')
        page = ctx.new_page()
        page.goto(url, wait_until='domcontentloaded', timeout=90000)
        page.wait_for_timeout(8000)
        cards = page.evaluate("""() => Array.from(document.querySelectorAll('z-bookcard'))
            .map(c => ({id: c.getAttribute('id'), text: (c.innerText||'').trim()}))
            .filter(c => c.id && !c.id.startsWith('$'))""")
        b.close()
    print(f'  书单页解析到 {len(cards)} 本，逐本解析 hash …')
    for c in cards:
        title = re.sub(r'\s+', ' ', c['text']).strip()
        hit = None
        for b in search(title, 20):
            if str(b.get('id', '')).split(':')[0] == c['id']:
                hit = b
                break
        if hit:
            out.append(hit)
        else:
            print(f'    ✗ 未解析: {title[:60]}')
    return out


def cmd_list(a):
    db = load()
    items = db['items'] if a.all else [x for x in db['items']
                                       if x['status'] not in ('done', 'read', 'missing')]
    if not items:
        print('清单为空')
        return
    for i, it in enumerate(items, 1):
        print(f"{i:2d}. [{it['status']:7s}] {it['title'][:58]:58s} "
              f"{(it.get('author') or '')[:22]:22s} {it['size']:>9s}  {it['key']}")
    done = sum(1 for x in db['items'] if x['status'] == 'done')
    read = sum(1 for x in db['items'] if x['status'] == 'read')
    miss = sum(1 for x in db['items'] if x['status'] == 'missing')
    print(f"\n共 {len(db['items'])} 条：待获取 {len(db['items']) - done - read - miss}"
          f" / 已有 {done} / 已读 {read} / 未找到 {miss}")


def cmd_remove(a):
    db = load()
    it = find(db, a.key)
    if not it:
        print('清单里没有这条')
        return
    db['items'].remove(it)
    save(db)
    print(f"已移除: {it['title'][:60]}")


def cmd_done(a):
    db = load()
    it = find(db, a.key)
    if not it:
        print('清单里没有这条')
        return
    it.update(status='done', downloaded=today(), path=a.path or '', note=a.note or it['note'])
    log_hist(it, it['path'])
    save(db)
    print(f"已标记已有: {it['title'][:60]}")


def cmd_status(a):
    p = profile()
    db = load()
    pend = [x for x in db['items'] if x['status'] == 'pending']
    print(f"账号: {p.get('name','?')} <{p.get('email','?')}>  Premium: {p.get('premium')}")
    print(f"今日额度: 已用 {p.get('daily_amount', '?')}/{p.get('daily_allowed', '?')}，剩余 {p.get('daily_remaining', '?')}")
    print(f"清单: 待获取 {len(pend)}，已有 {sum(1 for x in db['items'] if x['status']=='done')}")
    if pend:
        total = 0
        for x in pend:
            m = re.match(r'([\d.]+)\s*(KB|MB|GB)', x.get('size') or '')
            if m:
                v = float(m.group(1)) * {'KB': 1/1024, 'MB': 1, 'GB': 1024}[m.group(2)]
                total += v
        print(f"待下体积约 {total:.0f} MB")


def _safe_name(s):
    s = re.sub(r'[\\/:*?"<>|]+', '-', (s or '').strip())
    return s.strip(' .') or '未分类'


def target_dir(it, c=None):
    """按第一条分类决定落地子目录：<下载目录>/<组>/<类>/。"""
    c = c or cfg()
    base = c.get('download_dir') or DEFAULT_DOWNLOAD_DIR
    if not c.get('organize', True):
        return base
    tags = [t for t in (it.get('cats') or []) if '/' in t]
    if not tags:
        d = os.path.join(base, '未分类')
        os.makedirs(d, exist_ok=True)
        return d
    group, name = tag_parts(tags[0])
    d = os.path.join(base, _safe_name(group), _safe_name(name))
    os.makedirs(d, exist_ok=True)
    return d


def _validate(path):
    if not cfg().get('validate_pdf', True):
        return ''
    if not path or not os.path.exists(path) or not path.lower().endswith('.pdf'):
        return ''
    try:
        import fitz
    except ImportError:
        return ''
    try:
        d = fitz.open(path)
        n = d.page_count
        d.close()
        return '' if n > 0 else 'bad-pdf(0页)'
    except Exception as e:
        return 'bad-pdf(%s)' % e.__class__.__name__


def _zdownload(k, dest, on_pct=None):
    """跑 zlib download，边读 stderr 边报百分比（兼容 \\r 刷新的进度条）。"""
    os.makedirs(dest, exist_ok=True)
    with tempfile.TemporaryFile() as fo:
        proc = subprocess.Popen([zlib_exe(), 'download', k, '-d', dest, '--json'],
                                stdout=fo, stderr=subprocess.PIPE)
        last, tail = -1, b''
        while True:
            chunk = proc.stderr.read(4096)
            if not chunk:
                break
            tail = (tail + chunk)[-4000:]
            for m in re.finditer(rb'(\d{1,3})\s*%', chunk):
                p = int(m.group(1))
                if 0 <= p <= 100 and p != last:
                    last = p
                    if on_pct:
                        on_pct(p)
        rc = proc.wait()
        fo.seek(0)
        out = fo.read().decode('utf-8', 'replace')
    return rc, out.strip(), tail.decode('utf-8', 'replace')


def _locate_file(dest, it, before):
    """CLI 返回的 path 可能是乱码或空，按目录里实际出现的文件兜底。"""
    try:
        names = os.listdir(dest)
    except OSError:
        return ''
    cands = []
    for fn in names:
        p = os.path.join(dest, fn)
        if p in (before or ()):
            continue
        if os.path.splitext(fn)[1].lower() not in FILE_EXTS:
            continue
        try:
            st = os.stat(p)
        except OSError:
            continue
        if st.st_size > 200:
            cands.append((st.st_mtime, p))
    if not cands:
        return ''
    tn = norm(it.get('title') or '')
    if tn:
        for _, p in sorted(cands, reverse=True):
            if tn[:12] in file_norm(os.path.basename(p)):
                return p
    return sorted(cands)[-1][1]


def download_one(uid, report=None, dest_override=None, force=False):
    """下一条。返回 ok / fail / skip / limit。report(uid, state, pct, msg)。"""
    db = load()
    it = find(db, uid)
    if not it and uid.endswith(':'):
        it = find(db, uid.rstrip(':'))
    if not it:
        return 'fail'
    uid = it.get('key') or uid

    def rep(state, pct=0, msg=''):
        if report:
            try:
                report(uid, state, pct, msg)
            except Exception:
                pass

    if it.get('have') and cfg().get('skip_existing', True) \
            and not dest_override and not force:
        rep('skip', 100, '书库已有：%s' % os.path.basename(it.get('have_path') or ''))
        return 'skip'
    if not it.get('hash'):
        rep('resolve', 0, '解析 hash…')
        if not resolve_hash(it):
            update_item(uid, status='pending', last_error='no-hash')
            rep('fail', 0, '搜不到对应版本（hash 未解析）')
            return 'fail'
        update_item(uid, id=it['id'], hash=it['hash'], key=it['key'],
                    url=it.get('url') or '', dl=it.get('dl') or '',
                    size=it.get('size') or '')
        it = find(load(), it['id']) or it
    dest = dest_override or target_dir(it)
    before = set()
    try:
        before = {os.path.join(dest, f) for f in os.listdir(dest)}
    except OSError:
        pass
    rep('downloading', 0, '开始下载')
    try:
        rc, out, err = _zdownload(it['key'], dest, lambda p: rep('downloading', p, ''))
    except Exception as e:
        update_item(uid, status='pending', last_error='err:%s' % e.__class__.__name__)
        rep('fail', 0, '下载异常：%r' % e)
        return 'fail'
    msg = err or out
    if rc == 0 and out.startswith('{'):
        try:
            j = json.loads(out)
            path = j.get('path') or j.get('file') or ''
        except Exception:
            path = ''
        if not path or not os.path.exists(path):
            path = _locate_file(dest, it, before)
        bad = _validate(path)
        if bad:
            update_item(uid, status='pending', path='', last_error='校验失败 ' + bad)
            rep('fail', 100, '校验失败 %s：%s' % (bad, os.path.basename(path)))
            return 'fail'
        fresh = update_item(uid, status='done', downloaded=today(), path=path,
                            have=bool(path), have_path=path or it.get('have_path') or '')
        log_hist(fresh or it, path)
        rep('done', 100, os.path.basename(path) if path else 'ok')
        return 'ok'
    low = msg.lower()
    if 'limit' in low or 'quota' in low:
        update_item(uid, note=((it.get('note') or '') + ' limit-hit').strip())
        rep('fail', 0, '额度用尽')
        return 'limit'
    update_item(uid, status='pending',
                last_error=msg[-300:].replace('\n', ' '))
    rep('fail', 0, msg.strip()[:300] or '下载失败')
    return 'fail'


def size_mb(it):
    m = re.match(r'([\d.]+)\s*(KB|MB|GB)', it.get('size') or '')
    if not m:
        return 1e9
    return float(m.group(1)) * {'KB': 1 / 1024, 'MB': 1, 'GB': 1024}[m.group(2)]


def run_queue(maxn=0, order='size', workers=None, only=None, report=None,
              skip_existing=None, force=False):
    """并发批量下载。only = 指定 key/id 列表。返回统计 dict。"""
    ensure_dirs()
    STOP.clear()
    db = load()
    pend = [x for x in db['items'] if x.get('status') == 'pending']
    if only:
        wanted = set(only)
        pend = [x for x in pend if x.get('key') in wanted or x.get('id') in wanted]
    skip = cfg().get('skip_existing', True) if skip_existing is None else bool(skip_existing)
    if force:
        skip = False
    have = [x for x in pend if x.get('have')]
    if skip:
        pend = [x for x in pend if not x.get('have')]
    if not pend:
        return {'ok': 0, 'fail': 0, 'skip': 0, 'cap': 0, 'remain': None,
                'error': '没有待获取的条目（可能都已在本地书库）', 'have': len(have)}
    if order == 'size':
        pend.sort(key=size_mb)
    p = profile()
    remain = p.get('daily_remaining')
    if remain is None:
        return {'ok': 0, 'fail': 0, 'skip': 0, 'cap': 0, 'remain': None,
                'error': '读取额度失败：%s' % (p.get('error') or '未知错误')}
    if remain <= 0:
        return {'ok': 0, 'fail': 0, 'skip': 0, 'cap': 0, 'remain': 0,
                'error': '今日额度已用完'}
    cap = int(min(remain, maxn) if maxn else remain)
    workers = int(workers or cfg().get('workers') or 3)
    workers = max(1, min(workers, 8))
    jobs = [{'key': x.get('key'), 'id': x.get('id')} for x in pend]
    result = {'ok': 0, 'fail': 0, 'skip': 0, 'limit': False}
    lock = threading.Lock()
    q = queue.Queue()
    for j in jobs:
        q.put(j)
    guard = {'reserved': 0, 'stop': False}

    def worker(_i):
        while True:
            with lock:
                if guard['stop'] or STOP.is_set() or guard['reserved'] >= cap:
                    return
                try:
                    job = q.get_nowait()
                except queue.Empty:
                    return
                guard['reserved'] += 1
            try:
                res = download_one(job['key'], report, force=force)
            except Exception as e:
                res = 'fail'
                if report:
                    report(job['key'], 'fail', 0, '下载线程异常：%r' % e)
            with lock:
                guard['reserved'] -= 1
                if res == 'ok':
                    result['ok'] += 1
                elif res == 'skip':
                    result['skip'] += 1
                elif res == 'limit':
                    result['limit'] = True
                    guard['stop'] = True
                else:
                    result['fail'] += 1

    threads = [threading.Thread(target=worker, args=(i,), daemon=True) for i in range(workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    result.update(cap=cap, remain=remain, error='')
    return result


def cmd_run(a):
    ensure_dirs()
    workers = a.workers or cfg().get('workers') or 3
    print(f'并发 {workers}，开始跑队列…')
    seen = set()

    def report(uid, state, pct, msg):
        if state in ('done', 'fail', 'skip'):
            print(f'  [{state}] {uid} {pct}% {msg}', flush=True)
        elif state == 'downloading' and pct and pct % 25 == 0 and (uid, pct) not in seen:
            seen.add((uid, pct))
            print(f'    {uid} {pct}%', flush=True)
    r = run_queue(maxn=a.max, order=a.order, workers=workers, report=report,
                  skip_existing=None if a.skip_existing else False, force=a.force)
    if r.get('error'):
        print('  ' + r['error'])
    print(f"\n本轮完成 {r['ok']} 本，失败 {r['fail']} 本"
          f"{'，已有跳过 %d' % r['skip'] if r.get('skip') else ''}；"
          f"清单剩 {sum(1 for x in load()['items'] if x.get('status') == 'pending')} 本待下")



def cmd_csv(a):
    save(load())
    print(f'已导出: {os.path.join(ROOT, "清单.csv")} / 下载记录.csv')


def cmd_cat(a):
    db = load()
    if a.auto:
        n = 0
        for it in db['items']:
            if a.uncat and (it.get('cats') or []):
                continue
            new = auto_cats(it)
            if new != (it.get('cats') or []):
                it['cats'] = new
                n += 1
        save(db)
        print(f'自动分类：更新 {n} 条')
        return
    s = cat_summary(db['items'])
    print(f"未分类 {s['uncat']} 条")
    for g in s['groups']:
        print(f"[{g['name']}] {g['count']}")
        for c in g['cats']:
            print(f"   {c['name']:<18} {c['count']}")
    print('用法: cat --auto [--uncat]')


def cmd_scan(a):
    print('扫描本地书库 …')
    lib = scan_library(progress=lambda n: print(f'  {n} 个文件…', flush=True))
    n = match_library(lib=lib)
    print(f"书库 {len(lib['files'])} 个文件，清单里已有 {n} 本")
    print(f"清单: {LIB}")


def cmd_links(a):
    db = load()
    p = export_links_csv(db)
    print(f'已导出全部链接: {p}')
    n = 0
    for it in db['items']:
        if it.get('status') != 'pending':
            continue
        print(f"  {it['title'][:56]:56s}  {book_url(it)}")
        n += 1
        if n >= 20:
            print('  …（只显示前 20 条，完整见 CSV）')
            break


def cmd_organize(a):
    db = load()
    plan = []
    for it in db['items']:
        if it.get('status') != 'done' or not it.get('path'):
            continue
        src = it['path']
        if not os.path.exists(src):
            continue
        dest = target_dir(it)
        if os.path.normcase(os.path.dirname(src)) == os.path.normcase(dest):
            continue
        plan.append((it, src, os.path.join(dest, os.path.basename(src))))
    for it, src, dst in plan[:15]:
        print(f"  {os.path.basename(src)[:60]}  →  {os.path.dirname(dst)}")
    print(f'共 {len(plan)} 个文件可整理')
    if not a.apply:
        print('加 --apply 才会真的移动')
        return
    moved = 0
    for it, src, dst in plan:
        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            base, ext = os.path.splitext(dst)
            i = 2
            while os.path.exists(dst):
                dst = '%s(%d)%s' % (base, i, ext)
                i += 1
            shutil.move(src, dst)
            it['path'] = dst
            moved += 1
        except Exception as e:
            print(f'  ✗ {os.path.basename(src)}: {e}')
    save(db)
    print(f'已移动 {moved} 个文件')


def resolve_hash(it):
    """清单里可能只有 id（来自书单页），下载前用搜索补出 hash / 链接。"""
    if it.get('hash') and it.get('url') and it.get('dl'):
        return True
    title = it.get('title') or ''
    if not title:
        return False
    bid = str(it.get('id') or '')

    def take(b):
        b2, h2 = split_id(b)
        it.update(id=b2, hash=h2, key='%s:%s' % (b2, h2),
                  url=b.get('url') or it.get('url') or '',
                  dl=b.get('download_url') or it.get('dl') or '')
        if not it.get('size') and b.get('size'):
            it['size'] = b['size']

    cands = search(title, 20)
    for b in cands:
        b2, h2 = split_id(b)
        if b2 == bid and h2:
            take(b)
            return True
    for b in cands:
        b2, h2 = split_id(b)
        if h2 and norm(b['name']) == norm(title):
            take(b)
            return True
    if it.get('hash'):
        return True
    return False


def cmd_read(a):
    db = load()
    text = ''
    if a.add:
        text += a.add + '\n'
    if a.file:
        with open(a.file, encoding='utf-8-sig') as f:
            text += f.read()
    if text.strip():
        rows, errs = read_parse(text)
        added, updated, skipped = read_add(db, rows)
        if added or updated:
            save(db)
            export_links_csv(db)
        msg = f'新登记已读 {len(added)} 本'
        if updated:
            msg += f'，其中 {len(updated)} 本从清单转为已读'
        msg += f'，跳过 {len(skipped)} 本'
        print(msg)
        for s in skipped[:10]:
            print(f"  跳过：{s['title'][:50]} / {s['author']}（{s['reason']}）")
        for e in errs[:10]:
            print('  ' + e)
    if a.list or not text.strip():
        rows = [x for x in db['items'] if x.get('status') == 'read']
        for i, it in enumerate(rows[:300], 1):
            print(f"{i:3d}. {it['title'][:58]:58s} {it['author'][:28]:28s} "
                  f"{it.get('year') or ''}")
        print(f'\n已读 {len(rows)} 本')


def cmd_edit(a):
    it = edit_item(a.key, a.title, a.author, a.year, a.note)
    if not it:
        print('清单里没有这条')
        return
    print(f"已更新：{it['title']}  {it['author']}  {it.get('year') or ''}")


def cmd_markread(a):
    it = mark_read(a.key)
    if not it:
        print('清单里没有这条')
        return
    print(f"已标为已读：{it['title']}  {it['author']}")


def cmd_missing(a):
    db = load()
    if a.add:
        rows, _ = read_parse(a.add, require_author=False)
        if not rows:
            print('格式：书名 | 作者（作者可省）')
            return
        n = 0
        for r in rows:
            if add_missing(db, r['title'], r['author'], r['year']):
                n += 1
        print(f'登记未找到 {n} 本')
    if a.file:
        with open(a.file, encoding='utf-8-sig') as f:
            rows, _ = read_parse(f.read(), require_author=False)
        n = 0
        for r in rows:
            if add_missing(db, r['title'], r['author'], r['year']):
                n += 1
        print(f'从文件登记未找到 {n} 本')
    save(db)
    rows = [x for x in db['items'] if x.get('status') == 'missing']
    if a.list or not (a.add or a.file):
        for i, it in enumerate(rows[:300], 1):
            print(f"{i:3d}. {it['title'][:58]:58s} {it['author'][:28]:28s} "
                  f"{it.get('year') or ''}")
        print(f'\n未找到 {len(rows)} 本')


def cmd_markmissing(a):
    it = mark_missing(a.key)
    if not it:
        print('清单里没有这条')
        return
    print(f"已标为未找到：{it['title']}  {it['author']}")


def _tee_stdout():
    """把 CLI 的 stdout 同时写进 data/logs/YYYY-MM-DD.log，方便事后查。"""
    import datetime
    try:
        d = os.path.join(ROOT, 'logs')
        os.makedirs(d, exist_ok=True)
        fh = open(os.path.join(d, datetime.date.today().isoformat() + '.log'), 'a',
                  encoding='utf-8', buffering=1)
    except Exception:
        return

    class _Tee:
        def __init__(self, *streams):
            self.streams = streams

        def write(self, data):
            for st in self.streams:
                try:
                    st.write(data)
                except Exception:
                    pass
            return len(data)

        def flush(self):
            for st in self.streams:
                try:
                    st.flush()
                except Exception:
                    pass

        def isatty(self):
            return False

    sys.stdout = _Tee(sys.__stdout__, fh)


def main():
    _tee_stdout()
    ap = argparse.ArgumentParser(description='Z-Library 书单队列管理器')
    sub = ap.add_subparsers(dest='cmd', required=True)

    p = sub.add_parser('add', help='加入清单')
    p.add_argument('--search', help='按标题/作者搜索，自动取最匹配的一本')
    p.add_argument('--pick', type=int, help='从搜索结果里取第 N 个')
    p.add_argument('--id', help='直接给 id:hash')
    p.add_argument('--title', help='配合 --id 用的标题')
    p.add_argument('--booklist', help='导入 Z-Library 公开书单 URL 的全部书')
    p.add_argument('--titles', help='批量导入：每行一个书名（或 URL），自动搜索取最匹配的一本')
    p.add_argument('--url', help='Z-Library 书籍页 URL，按 slug 反查')
    p.add_argument('--pick-url', type=int, default=0, help='配合 --url：候选里取第 N 个')
    p.add_argument('--note', default='')
    p.set_defaults(func=cmd_add)

    p = sub.add_parser('list', help='查看清单')
    p.add_argument('--all', action='store_true', help='含已完成的')
    p.set_defaults(func=cmd_list)

    p = sub.add_parser('remove', help='从清单移除')
    p.add_argument('key')
    p.set_defaults(func=cmd_remove)

    p = sub.add_parser('done', help='手动标记已下载')
    p.add_argument('key')
    p.add_argument('--path', default='')
    p.add_argument('--note', default='')
    p.set_defaults(func=cmd_done)

    p = sub.add_parser('run', help='按额度批量下载')
    p.add_argument('--max', type=int, default=0, help='本轮最多下几本（默认吃满额度）')
    p.add_argument('--order', choices=['size', 'added'], default='size', help='下载顺序')
    p.add_argument('--workers', type=int, default=0, help='并发数（默认读 config，3）')
    p.add_argument('--no-skip-existing', dest='skip_existing', action='store_false',
                   help='书库已有的也照下')
    p.add_argument('--force', action='store_true', help='忽略书库已有检查，强制下载')
    p.set_defaults(func=cmd_run, skip_existing=True)

    p = sub.add_parser('status', help='额度与队列概况')
    p.set_defaults(func=cmd_status)

    p = sub.add_parser('cat', help='分类：看统计 / 自动打标签')
    p.add_argument('--auto', action='store_true', help='按关键词自动分类')
    p.add_argument('--uncat', action='store_true', help='配合 --auto：只处理未分类的')
    p.set_defaults(func=cmd_cat)

    p = sub.add_parser('scan', help='扫描本地书库并标记已有')
    p.set_defaults(func=cmd_scan)

    p = sub.add_parser('links', help='导出/查看下载链接')
    p.add_argument('--csv', action='store_true', help='只导出 CSV（默认也打印前 20 条）')
    p.set_defaults(func=cmd_links)

    p = sub.add_parser('organize', help='把已下载文件按分类移进子文件夹')
    p.add_argument('--apply', action='store_true', help='真的移动（默认只预览）')
    p.set_defaults(func=cmd_organize)

    p = sub.add_parser('read', help='已读：登记 / 导入 / 查看')
    p.add_argument('--add', help='登记一本：书名 | 作者（年份可选）')
    p.add_argument('--file', help='批量导入文件，每行 书名 | 作者')
    p.add_argument('--list', action='store_true', help='列出已读的书')
    p.set_defaults(func=cmd_read)

    p = sub.add_parser('edit', help='改条目的书名/作者/年份/备注')
    p.add_argument('key')
    p.add_argument('--title', help='新书名')
    p.add_argument('--author', help='新作者')
    p.add_argument('--year', help='新年份')
    p.add_argument('--note', help='新备注')
    p.set_defaults(func=cmd_edit)

    p = sub.add_parser('mark-read', help='把某条标记为已读')
    p.add_argument('key')
    p.set_defaults(func=cmd_markread)

    p = sub.add_parser('missing', help='想要但没找到：登记 / 查看')
    p.add_argument('--add', help='登记一本：书名 | 作者（作者可省）')
    p.add_argument('--file', help='批量导入文件，每行 书名 | 作者')
    p.add_argument('--list', action='store_true', help='列出未找到的书')
    p.set_defaults(func=cmd_missing)

    p = sub.add_parser('mark-missing', help='把某条标记为未找到')
    p.add_argument('key')
    p.set_defaults(func=cmd_markmissing)

    p = sub.add_parser('csv', help='重新导出 CSV')
    p.set_defaults(func=cmd_csv)

    a = ap.parse_args()
    a.func(a)


if __name__ == '__main__':
    main()
