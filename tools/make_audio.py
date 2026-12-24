# -*- coding: utf-8 -*-
"""
Озвучка тренажёра риэлтера моделью Silero (на процессоре).

Примеры запуска:
  python make_audio.py --sample              # образцы вопроса 58 всеми голосами -> samples\
  python make_audio.py --what ref            # эталоны (режимы «Экзаменатор» и «Слушать эталон»)
  python make_audio.py --what qa             # вопросы экзаменатора из «Что не забыть»
  python make_audio.py --what all            # всё сразу
  python make_audio.py --what all --q 1-10   # только вопросы 1-10 (для проверки)

Голоса: --exam-voice (название вопроса и вопросы экзаменатора), --answer-voice (эталон и ответы).
Готовое складывается в out\audio вместе с manifest.json. Повторный запуск продолжает с места остановки.
"""
import argparse, json, os, re, subprocess, sys, time, wave, shutil
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
SR = 24000  # частота Silero (8000, 24000 или 48000)

# ---------------------------------------------------------------- нормализация текста
from num2words import num2words

MONTHS = ['января','февраля','марта','апреля','мая','июня','июля','августа','сентября','октября','ноября','декабря']

def w(n):
    return num2words(int(n), lang='ru')

def ord_gen(n):
    """Порядковое числительное в родительном падеже: 25 -> двадцать пятого."""
    words = num2words(int(n), lang='ru', to='ordinal').split()
    last = words[-1]
    if last == 'третий':
        last = 'третьего'
    elif last.endswith(('ый', 'ой')):
        last = last[:-2] + 'ого'
    elif last.endswith('ий'):
        last = last[:-2] + 'его'
    words[-1] = last
    return ' '.join(words)

def fem(s):
    s = re.sub(r'один$', 'одна', s)
    return re.sub(r'два$', 'две', s)

def frac(m):
    a, b = m.group(1), m.group(2)
    whole = fem(w(a)) + (' целая' if fem(w(a)).endswith('одна') else ' целых')
    part = fem(w(b))
    tail = {1: ('десятая', 'десятых'), 2: ('сотая', 'сотых'), 3: ('тысячная', 'тысячных')}.get(len(b), ('', ''))
    return f"{whole} {part} {tail[0] if part.endswith('одна') else tail[1]}".strip()

ABBR = [
    (r'\bт\.\s?е\.', 'то есть'), (r'\bт\.\s?д\.', 'так далее'), (r'\bт\.\s?п\.', 'тому подобное'),
    (r'\bи\s?др\.', 'и другие'),
    (r'\bстст\.\s*', 'статьи '), (r'\b[Сс]т\.\s*', 'статья '), (r'\bпп\.\s*(?=\d)', 'подпункт '),
    (r'\bп\.\s*(?=\d)', 'пункт '), (r'\bч\.\s*(?=\d)', 'часть '), (r'\bгл\.\s*(?=\d)', 'глава '),
    (r'№\s*', 'номер '),
    (r'\bБВ\b', 'базовых величин'), (r'\bРБ\b', 'Республики Беларусь'),
    (r'\bГК\b', 'Гражданского кодекса'), (r'\bЖК\b', 'Жилищного кодекса'), (r'\bНК\b', 'Налогового кодекса'),
    (r'\bУК\b', 'Уголовного кодекса'), (r'\bКоАП\b', 'Кодекса об административных правонарушениях'),
    (r'\bИП\b', 'индивидуальный предприниматель'), (r'\bНПА\b', 'нормативные правовые акты'),
    (r'\bАТЕ\b', 'административно-территориальные единицы'), (r'\bЕГРН\b', 'единый государственный регистр'),
    (r'\bЕРИП\b', 'ер+ип'), (r'\bООО\b', 'о о о'), (r'\bОАО\b', 'о а о'), (r'\bЗАО\b', 'з а о'),
    (r'\bБРСМ\b', 'бэ эр эс эм'),
    (r'(\d+)\s*-\s*З\b', r'\1 З'),
    (r'\bI\s+и\s+II\s+(?=групп)', 'первой и второй '), (r'\bII\s+и\s+III\s+(?=групп)', 'второй и третьей '),
    (r'\bIII\s+(?=групп)', 'третьей '), (r'\bII\s+(?=групп)', 'второй '),
    (r'\bI\s+(?=групп)', 'первой '),
]

def load_stress():
    path = os.path.join(HERE, 'stress.txt')
    out = []
    if os.path.exists(path):
        for line in open(path, encoding='utf-8'):
            line = line.split('#')[0].strip()
            if '=' in line:
                a, b = [x.strip() for x in line.split('=', 1)]
                if a and b:
                    out.append((re.compile(r'(?<![а-яё+])' + a, re.I), b))
    return out

STRESS = []

def normalize(t):
    for a, b in ABBR:
        t = re.sub(a, b, t)
    # даты 08.05.2025
    t = re.sub(r'\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b',
               lambda m: f'{ord_gen(m.group(1))} {MONTHS[int(m.group(2)) - 1]} {ord_gen(m.group(3))} года'
               if 1 <= int(m.group(2)) <= 12 else m.group(0), t)
    # «8 мая 2025 г.» / «2025 года»
    t = re.sub(r'\b(\d{1,2})\s+(' + '|'.join(MONTHS) + r')\b', lambda m: f'{ord_gen(m.group(1))} {m.group(2)}', t)
    t = re.sub(r'\b(\d{4})\s*(?:г\.|года\b|г\b)', lambda m: ord_gen(m.group(1)) + ' года', t)
    # 16 500 -> 16500
    t = re.sub(r'(?<=\d)[ \u00a0](?=\d{3}\b)', '', t)
    t = re.sub(r'\b(\d+(?:,\d{1,3})?)\s*%', lambda m: (frac(re.match(r'(\d+),(\d+)', m.group(1))) + ' процента') if ',' in m.group(1) else (w(m.group(1)) + ' процентов'), t)
    # 1,5 -> одна целая пять десятых (упрощённо)
    t = re.sub(r'\b(\d+),(\d{1,3})\b', frac, t)
    # диапазоны 20-100 -> двадцать до ста
    t = re.sub(r'\b(\d+)\s*[-–]\s*(\d+)\b', lambda m: f'{w(m.group(1))} до {w(m.group(2))}', t)
    t = re.sub(r'(\d+)\s*%', lambda m: f'{w(m.group(1))} процентов', t)
    t = re.sub(r'\d+', lambda m: w(m.group(0)), t)
    t = re.sub(r'\s\+\s', ', плюс ', t)
    t = re.sub(r'[«»"“”„]', '', t)
    t = t.replace('—', ', ').replace('–', ', ')
    t = re.sub(r'\s*;\s*', '. ', t)
    t = re.sub(r'\(([^)]*)\)', r', \1,', t)
    for rx, rep in STRESS:
        t = rx.sub(lambda m: rep if m.group(0)[0].islower() else rep[0].upper() + rep[1:], t)
    # всё, что не кириллица и не знак препинания, убираем
    t = re.sub(r'[^а-яёА-ЯЁ0-9 .,!?:\-+]', ' ', t)
    t = re.sub(r'\s+([.,!?:])', r'\1', t)
    t = re.sub(r'([.,!?:]){2,}', r'\1', t)
    t = re.sub(r'\s+', ' ', t).strip()
    return t

def chunks(t, limit=700):
    """Режем на куски до limit символов по границам предложений."""
    sents = re.findall(r'[^.!?]+[.!?]*', t)
    out, cur = [], ''
    for s in sents:
        s = s.strip()
        if not s:
            continue
        while len(s) > limit:
            cut = s.rfind(', ', 0, limit)
            if cut < 100:
                cut = s.rfind(' ', 0, limit)
            out.append(s[:cut + 1].strip()); s = s[cut + 1:].strip()
        if len(cur) + len(s) + 1 > limit and cur:
            out.append(cur); cur = s
        else:
            cur = (cur + ' ' + s).strip()
    if cur:
        out.append(cur)
    return out

# ---------------------------------------------------------------- звук
def tone(freq, dur=0.3, vol=0.35):
    x = np.arange(int(SR * dur)) / SR
    env = np.minimum(1, np.minimum(x / 0.02, (dur - x) / 0.1))
    return (np.sin(2 * np.pi * freq * x) * vol * env).astype(np.float32)

def silence(sec):
    return np.zeros(int(SR * sec), dtype=np.float32)

BEEP1 = BEEP2 = None

def make_beeps():
    global BEEP1, BEEP2
    BEEP1, BEEP2 = tone(660), np.concatenate([tone(880), silence(0.4)])

class TTS:
    def __init__(self, model_id, threads, model_file=''):
        import torch
        torch.set_num_threads(threads)
        self.torch = torch
        if not model_file:
            for cand in ('v5_ru.pt', 'v4_ru.pt'):
                if os.path.exists(os.path.join(HERE, cand)):
                    model_file = os.path.join(HERE, cand)
                    break
        if model_file:
            print(f'Загружаю модель из файла {model_file}...', flush=True)
            self.model = torch.package.PackageImporter(model_file).load_pickle('tts_models', 'model')
            self.model.to(torch.device('cpu'))
            self.id = os.path.splitext(os.path.basename(model_file))[0]
            sp = getattr(self.model, 'speakers', None)
            self.speakers = [s for s in (sp or ['aidar', 'baya', 'kseniya', 'xenia', 'eugene']) if s != 'random']
            print(f'Модель {self.id}, голоса: {", ".join(self.speakers)}', flush=True)
            return
        tried = [model_id] if model_id != 'auto' else ['v5_ru', 'v4_ru']
        last = None
        for mid in tried:
            try:
                print(f'Загружаю модель Silero {mid}...', flush=True)
                self.model, _ = torch.hub.load(repo_or_dir='snakers4/silero-models', model='silero_tts',
                                               language='ru', speaker=mid, trust_repo=True)
                self.model.to(torch.device('cpu'))
                self.id = mid
                break
            except Exception as e:
                last = e
                print(f'  не получилось: {e}', flush=True)
        else:
            raise SystemExit(f'Не удалось загрузить модель Silero: {last}')
        sp = getattr(self.model, 'speakers', None)
        self.speakers = [s for s in (sp or ['aidar', 'baya', 'kseniya', 'xenia', 'eugene']) if s != 'random']
        print(f'Модель {self.id}, голоса: {", ".join(self.speakers)}', flush=True)

    def say(self, text, speaker):
        parts = []
        for c in chunks(normalize(text)):
            try:
                a = self.model.apply_tts(text=c, speaker=speaker, sample_rate=SR, put_accent=True, put_yo=True)
            except TypeError:
                a = self.model.apply_tts(text=c, speaker=speaker, sample_rate=SR)
            except Exception as e:
                print(f'\n  ! пропущен фрагмент ({e}): {c[:80]}...', flush=True)
                continue
            a = a.numpy() if hasattr(a, 'numpy') else np.asarray(a)
            parts += [a.astype(np.float32), silence(0.25)]
        return np.concatenate(parts) if parts else silence(0.3)

KBPS = 64

def save_mp3(audio, path, kbps=None):
    kbps = kbps or KBPS
    tmp = path + '.wav'
    pcm = (np.clip(audio, -1, 1) * 32767).astype(np.int16)
    with wave.open(tmp, 'wb') as f:
        f.setnchannels(1); f.setsampwidth(2); f.setframerate(SR); f.writeframes(pcm.tobytes())
    subprocess.run(['ffmpeg', '-loglevel', 'error', '-y', '-i', tmp, '-ac', '1', '-b:a', f'{kbps}k', path], check=True)
    os.remove(tmp)

# ---------------------------------------------------------------- сборка
def ref_text(q):
    if q.get('plain'):
        return q['k']
    t = 'Источник. ' + q['s'] + ' ' + q['k'] + ' Финал. ' + q['f']
    if q.get('u'):
        t += ' Дополнение из устной части. ' + ' '.join(q['u'])
    if q.get('nu'):
        t += ' Дополнения из материалов курса. ' + ' '.join(q['nu'])
    return t

def parse_range(s, total):
    if not s:
        return list(range(1, total + 1))
    out = []
    for part in s.split(','):
        if '-' in part:
            a, b = part.split('-'); out += range(int(a), int(b) + 1)
        else:
            out.append(int(part))
    return [n for n in out if 1 <= n <= total]

def index_qa(out):
    """Находит паузы в уже готовых файлах NNN-qa.mp3 и записывает их в manifest.json."""
    man_path = os.path.join(out, 'manifest.json')
    man = json.load(open(man_path, encoding='utf-8'))
    done = 0
    for n, e in sorted(man.items(), key=lambda x: int(x[0])):
        f = os.path.join(out, f'{int(n):03d}-qa.mp3')
        if 'qa' not in e or not os.path.exists(f):
            continue
        r = subprocess.run(['ffmpeg', '-hide_banner', '-i', f, '-af', 'silencedetect=noise=-45dB:d=5', '-f', 'null', '-'],
                           capture_output=True, text=True, encoding='utf-8', errors='ignore')
        st = [float(x) for x in re.findall(r'silence_start: ([\d.]+)', r.stderr)]
        en = [float(x) for x in re.findall(r'silence_end: ([\d.]+)', r.stderr)]
        # пауза окружена сигналами: 0,3 с до неё и 0,3 с после
        e['qp'] = [[round(s - 0.3, 2), round(t + 0.3, 2)] for s, t in zip(st, en)]
        done += 1
    json.dump(man, open(man_path, 'w', encoding='utf-8'))
    print(f'Паузы размечены в {done} файлах. manifest.json обновлён.')

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--sample', action='store_true', help='образцы вопроса 58 всеми голосами')
    ap.add_argument('--index-qa', action='store_true', help='разметить паузы в готовых файлах вопросов экзаменатора')
    ap.add_argument('--only-voice', action='store_true', help='в режиме --sample только голос --answer-voice')
    ap.add_argument('--what', choices=['ref', 'qa', 'all'], default='ref')
    ap.add_argument('--q', default='', help='номера вопросов, например 1-10,58')
    ap.add_argument('--exam-voice', default='aidar')
    ap.add_argument('--answer-voice', default='xenia')
    ap.add_argument('--model', default='auto', help='auto, v5_ru, v4_ru')
    ap.add_argument('--pause', type=int, default=60, help='пауза на ответ в эталонах, секунд')
    ap.add_argument('--qa-pause', type=int, default=8, help='пауза на ответ в вопросах экзаменатора, секунд')
    ap.add_argument('--threads', type=int, default=8)
    ap.add_argument('--sr', type=int, default=48000, choices=[8000, 24000, 48000], help='частота синтеза')
    ap.add_argument('--kbps', type=int, default=64, help='битрейт MP3 для эталонов')
    ap.add_argument('--qa-kbps', type=int, default=48, help='битрейт MP3 для вопросов экзаменатора')
    ap.add_argument('--changed', action='store_true', help='перезаписать только вопросы из changed.json (после обновления материала)')
    ap.add_argument('--model-file', default='', help='путь к скачанному файлу модели, например v4_ru.pt')
    ap.add_argument('--out', default=os.path.join(HERE, 'out', 'audio'))
    a = ap.parse_args()

    if not shutil.which('ffmpeg'):
        raise SystemExit('Не найден ffmpeg. Установите: winget install Gyan.FFmpeg  и откройте новое окно PowerShell.')
    if a.index_qa:
        if not shutil.which('ffmpeg'):
            raise SystemExit('Не найден ffmpeg.')
        index_qa(a.out); return
    global STRESS, SR, KBPS
    SR, KBPS = a.sr, a.kbps
    make_beeps()
    STRESS = load_stress()
    Q = json.load(open(os.path.join(HERE, 'texts.json'), encoding='utf-8'))
    QD = {q['n']: q for q in Q}
    tts = TTS(a.model, a.threads, a.model_file)

    if a.sample:
        os.makedirs(os.path.join(HERE, 'samples'), exist_ok=True)
        q = Q[57]
        body = ''
        for s in re.findall(r'[^.!?]+[.!?]*', q['s'] + ' ' + q['k']):
            if len(body) + len(s) > 600:
                break
            body += s
        text = f'Вопрос номер {q["n"]}. {q["t"]}. Источник. ' + body.strip()
        print('\nТекст образца после подготовки:\n' + normalize(text) + '\n', flush=True)
        for sp in ([a.answer_voice] if a.only_voice else tts.speakers):
            p = os.path.join(HERE, 'samples', f'058-{tts.id}-{sp}-{SR // 1000}k.mp3')
            save_mp3(tts.say(text, sp), p)
            print('  готово:', p, flush=True)
        print('\nПослушайте образцы в папке samples и выберите голоса.')
        return

    for v in (a.exam_voice, a.answer_voice):
        if v not in tts.speakers:
            raise SystemExit(f'Голос {v} не найден. Есть: {", ".join(tts.speakers)}')
    os.makedirs(a.out, exist_ok=True)
    man_path = os.path.join(a.out, 'manifest.json')
    man = json.load(open(man_path, encoding='utf-8')) if os.path.exists(man_path) else {}
    state_path = os.path.join(a.out, '_voices.json')
    voices = {'model': tts.id, 'exam': a.exam_voice, 'answer': a.answer_voice, 'sr': SR}
    if os.path.exists(state_path) and json.load(open(state_path, encoding='utf-8')) != voices:
        if a.changed:
            raise SystemExit(f'В папке файлы озвучены другими настройками: {json.load(open(state_path, encoding="utf-8"))}. Запустите --changed с теми же голосами и моделью.')
        print('Внимание: в папке уже есть файлы другими голосами. Они будут перезаписаны.', flush=True)
        man = {}
    json.dump(voices, open(state_path, 'w', encoding='utf-8'))

    ids = [n for n in parse_range(a.q, max(QD)) if n in QD]
    force_ref, force_qa = set(), set()
    if a.changed:
        ch = json.load(open(os.path.join(HERE, 'changed.json'), encoding='utf-8'))
        force_ref, force_qa = set(ch.get('ref', [])), set(ch.get('qa', []))
        ids = sorted(force_ref | force_qa)
        a.what = 'all'
        print(f'Перезапись: эталонов {len(force_ref)}, вопросов экзаменатора {len(force_qa)}.', flush=True)
    t0 = time.time()
    for i, n in enumerate(ids, 1):
        q = QD[n]; e = man.get(str(n), {})
        if a.changed:
            if n not in force_ref: e = dict(e, d=e.get('d', 0) or 1)  # эталон не трогаем
            else: e.pop('d', None)
            if n not in force_qa: e = dict(e, qa=e.get('qa', 0) or 1) if e.get('qa') else e
            else: e.pop('qa', None); e.pop('qp', None)
        if a.what in ('ref', 'all') and 'd' not in e:
            title = tts.say(f'{q.get("say_n") or "Вопрос номер " + str(n)}. {q["t"]}.', a.exam_voice)
            ref = tts.say(ref_text(q), a.answer_voice)
            td = len(title) / SR
            audio = np.concatenate([title, BEEP1, silence(a.pause), BEEP2, ref])
            save_mp3(audio, os.path.join(a.out, f'{n:03d}.mp3'))
            e.update(t=round(td, 2), r=round(td + 0.3 + a.pause + 0.7, 2), d=round(len(audio) / SR, 2))
        if a.what in ('qa', 'all') and 'qa' not in e and q['qa']:
            parts = [tts.say(f'{q.get("say_n") or "Вопрос номер " + str(n)}. {q["t"]}. Вопросы экзаменатора.', a.exam_voice), silence(0.5)]
            qp, pos = [], len(parts[0]) + len(parts[1])
            for p in q['qa']:
                qs = tts.say(p['q'], a.exam_voice)
                pos += len(qs)
                qp.append([round(pos / SR, 2), round((pos + len(BEEP1) + SR * a.qa_pause + len(BEEP2)) / SR, 2)])
                ans = tts.say(p['a'], a.answer_voice)
                parts += [qs, BEEP1, silence(a.qa_pause), BEEP2, ans, silence(1.0)]
                pos += len(BEEP1) + SR * a.qa_pause + len(BEEP2) + len(ans) + SR
            audio = np.concatenate(parts)
            save_mp3(audio, os.path.join(a.out, f'{n:03d}-qa.mp3'), a.qa_kbps)
            e['qa'] = round(len(audio) / SR, 2)
            e['qp'] = qp
        man[str(n)] = e
        json.dump(man, open(man_path, 'w', encoding='utf-8'))
        el = time.time() - t0
        print(f'[{i}/{len(ids)}] вопрос {n} готов, прошло {el / 60:.1f} мин, осталось примерно {el / i * (len(ids) - i) / 60:.0f} мин', flush=True)
    print('\nГотово. Папка с файлами:', a.out)

if __name__ == '__main__':
    main()
