#!/usr/bin/env python3
"""Инструменты тренажёра риэлтера. Данные лежат внутри index.html в пяти JSON-блоках.
  python3 trainer.py unpack index.html DIR          разложить блоки в DIR/*.json
  python3 trainer.py pack index.html DIR new.html   собрать страницу с блоками из DIR
  python3 trainer.py check index.html               проверить данные
  python3 trainer.py audio old.html new.html OUT.zip [--old-spoken FILE]
        архив для переозвучки: только то, что изменилось между двумя версиями
"""
import json, os, re, sys, zipfile
HERE = os.path.dirname(os.path.abspath(__file__))
BLOCKS = ['data', 'oraldata', 'shortdata', 'memodata', 'quizdata']

def read(p): return open(p, encoding='utf-8').read()
def find(h, i):
    m = re.search(r'(<script[^>]*id="%s"[^>]*>)(.*?)(</script>)' % i, h, re.S)
    if not m: raise SystemExit(f'Нет блока {i}')
    return m
def load(h): return {i: json.loads(find(h, i).group(2)) for i in BLOCKS}
def put(h, i, d):
    m = find(h, i)
    return h[:m.start(2)] + json.dumps(d, ensure_ascii=False).replace('</', '<\\/') + h[m.end(2):]

def check(D):
    err, warn = [], []
    cards = {q['n'] for q in D['data']}; oral = {o['id'] for o in D['oraldata']}; Z = D['quizdata']
    for name, key in (('data', 'n'), ('oraldata', 'id'), ('shortdata', 'id')):
        ids = [x[key] for x in D[name]]
        if len(ids) != len(set(ids)): err.append(f'{name}: повтор номеров')
    for o in D['oraldata']:
        for c in o['cards']:
            if c not in cards: err.append(f'устный {o["id"]}: нет карточки {c}')
    for s in D['shortdata']:
        if not s['b'].strip(): err.append(f'краткий {s["id"]}: пустой текст')
        if s['id'] not in oral: err.append(f'краткий {s["id"]}: нет устного вопроса')
    for k, x in enumerate(Z['items'], 1):
        w = f'тест {x["id"]}'
        if x['id'] != k: err.append(f'{w}: id должен быть {k} (порядковый номер)')
        if x['type'] == 'mc':
            if not x['c'] or any(not 0 <= c < len(x['o']) for c in x['c']): err.append(f'{w}: неверный ключ')
            if len(set(x['o'])) != len(x['o']): warn.append(f'{w}: одинаковые варианты')
        if x.get('nt'):
            if x['tp'] not in Z['ntopics']: err.append(f'{w}: темы «{x["tp"]}» нет в ntopics')
            for t in x.get('ts', []):
                if t not in Z['ntests']: err.append(f'{w}: теста «{t}» нет в ntests')
        for c in x.get('cd', []):
            if c not in cards: err.append(f'{w}: нет карточки {c}')
    for v, ids in Z['variants'].items():
        for i in ids:
            if not 1 <= i <= len(Z['items']): err.append(f'вариант {v}: нет вопроса {i}')
    sp = os.path.join(HERE, 'short_spoken.json')
    if os.path.exists(sp):
        a, b = {int(k) for k in json.load(open(sp, encoding='utf-8'))}, {s['id'] for s in D['shortdata']}
        if a != b: err.append(f'short_spoken.json и shortdata расходятся: {sorted(a ^ b)}')
    return err, warn

def texts(D, spoken):
    """Что читает Silero. Номер файла: карточка n, устный 300+id, краткий 500+id."""
    T = [{k: q[k] for k in ('n', 't', 's', 'k', 'f', 'u', 'nu', 'qa')} for q in D['data']]
    T += [{'n': 300 + o['id'], 't': o['t'], 's': o['s'], 'k': o['k'], 'f': o['f'], 'u': [], 'nu': o.get('x', []),
           'qa': o['qa'] + o.get('xqa', []), 'say_n': f'Устный вопрос номер {o["id"]}'} for o in D['oraldata']]
    T += [{'n': 500 + int(i), 't': x['t'], 's': '', 'k': x['k'], 'f': '', 'u': [], 'nu': [], 'qa': [], 'plain': 1,
           'say_n': f'Краткий ответ, вопрос номер {i}'} for i, x in spoken.items()]
    return T

def audio(old, new, out, old_spoken=None):
    sp = json.load(open(os.path.join(HERE, 'short_spoken.json'), encoding='utf-8'))
    so = json.load(open(old_spoken, encoding='utf-8')) if old_spoken else sp
    A, B = load(read(old)), load(read(new))
    TA, TB = {x['n']: x for x in texts(A, so)}, texts(B, sp)
    ch = {'ref': [], 'qa': []}
    for x in TB:
        p = TA.get(x['n'], {})
        if any(p.get(k) != x[k] for k in ('t', 's', 'k', 'f', 'u', 'nu')): ch['ref'].append(x['n'])
        if x['qa'] and (p.get('qa') != x['qa'] or p.get('t') != x['t']): ch['qa'].append(x['n'])
    bo = {s['id']: s for s in A['shortdata']}
    for s in B['shortdata']:
        if bo.get(s['id']) != s and 500 + s['id'] not in ch['ref']:
            print(f'ВНИМАНИЕ: краткий {s["id"]} изменён на экране, а в short_spoken.json текст прежний')
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('texts.json', json.dumps(TB, ensure_ascii=False)); z.writestr('changed.json', json.dumps(ch))
        z.write(os.path.join(HERE, 'make_audio.py'), 'make_audio.py')
    print('Переозвучить:', ch if ch['ref'] or ch['qa'] else 'нечего')

def main(a):
    if len(a) == 3 and a[0] == 'unpack':
        os.makedirs(a[2], exist_ok=True)
        for i, d in load(read(a[1])).items(): json.dump(d, open(os.path.join(a[2], i + '.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    elif len(a) == 4 and a[0] == 'pack':
        h = read(a[1])
        for i in BLOCKS: h = put(h, i, json.load(open(os.path.join(a[2], i + '.json'), encoding='utf-8')))
        open(a[3], 'w', encoding='utf-8', newline='\n').write(h)
    elif len(a) == 2 and a[0] == 'check':
        D = load(read(a[1])); e, w = check(D); Z = D['quizdata']['items']
        print(f'карточек {len(D["data"])}, устных {len(D["oraldata"])} (частых {sum(1 for o in D["oraldata"] if o.get("fr"))}), кратких {len(D["shortdata"])}, тестов {len(Z)} (во вкладке «Тесты» {sum(1 for x in Z if x.get("nt"))})')
        for x in w: print('замечание:', x)
        for x in e: print('ОШИБКА:', x)
        print('Ошибок:', len(e)); sys.exit(bool(e))
    elif a and a[0] == 'audio' and len(a) in (4, 6):
        audio(a[1], a[2], a[3], a[5] if len(a) == 6 and a[4] == '--old-spoken' else None)
    else: raise SystemExit(__doc__)
if __name__ == '__main__': main(sys.argv[1:])
