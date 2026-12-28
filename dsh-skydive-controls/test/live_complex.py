"""Long and awkward tasks on real windows with a simulated model (free).

    python live_complex.py [--only 表单,订单] [--out file.json]

The simulated model sees only what a screenshot shows (visible controls and text). It remembers earlier screens only
while their pictures or its notes are still in the messages it is given, and it misses, hurries and guesses on purpose.
A task counts only when the page itself recorded the right result; the reviewer answers from that record too.
"""
import argparse
import json
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

import live_lab as lab
from live_lab import CALC, SCREEN, Notepad, Page, Session, Settings, bg, display, guard, model_point, os, place, user32, voice, window

lab_page = lab.HERE / 'live_complex.html'
NOTES = hasattr(voice.VoiceSession, 'note')  # versions that can keep notes and wait for a text
FINISH = 'done "完成"\n'


class Eyes:
    """What a person would read on the page right now."""

    def __init__(self, page): self.page = page

    def controls(self):
        return {c.name: c for c in reversed(SCREEN.controls(self.page.hwnd)) if c.name}

    def text(self):
        return ' '.join(c.name for c in SCREEN.pieces(self.page.hwnd))

    def at(self, name, dx=0, dy=0):
        c = self.controls()[name]
        x, y = model_point(c.x, c.y)
        return f'{x + dx} {y + dy}'

    def click(self, name, dx=0, dy=0): return f'click {self.at(name, dx, dy)} "{name}"\n'


class Model:
    """Calls `policy(self)` for each turn; `told` is the newest request, `history` everything it was sent."""
    last_usage, last_ttft_ms = {}, None

    def __init__(self): self.policy, self.finished, self.turns, self.reviews, self.answers, self.faults = None, lambda: True, 0, 0, [], {}
    async def detect_max_model_len(self): return None

    def read(self, messages):
        def flat(m):
            c = m.get('content')
            return c if isinstance(c, str) else ' '.join(p.get('text', '') for p in c)
        self.told, self.history = flat(messages[-1]), [flat(m) for m in messages]
        if (found := re.search(r'Previous action: (.*)', self.told)): self.answers.append(found[1][:400])
        self.pictures = {hash(p['image_url']['url']) for m in messages if isinstance(m.get('content'), list)
                         for p in m['content'] if p.get('type') == 'image_url'}
        self.newest = [hash(p['image_url']['url'])
                       for p in (messages[-1]['content'] if isinstance(messages[-1]['content'], list) else [])
                       if p.get('type') == 'image_url']

    async def stream_fast_action(self, messages):
        self.turns += 1
        self.read(messages)
        fault = self.faults.pop(self.turns, None)
        if fault == 'broken':  # one whole line, then half of another one
            self.faults[self.turns + 1] = 'busy'
            first, _, rest = self.policy(self).partition('\n')
            yield first + '\n' + (rest or 'click 5 5')[:9]
            raise RuntimeError('Fast action LLM stream error')
        if fault == 'busy':
            raise RuntimeError('Fast action LLM HTTP 429: {"error":{"code":"RATE_LIMITED"}}')
        if fault == 'slow':
            raise httpx.ReadTimeout('')
        yield self.policy(self)

    async def reflect_low_thinking(self, messages):
        from skydive_agent.llm.client import LLMCallResult
        self.reviews += 1
        self.read(messages)
        ok = self.finished()
        return LLMCallResult(json.dumps({'task_completed': ok, 'should_continue': not ok,
                                         'next_action_plan': '' if ok else '继续还没做完的部分'}, ensure_ascii=False))


FIELDS = dict(phone=('电话', '13800001111'), mail=('邮箱', 'a@example.com'), org=('公司', '测试公司'), city=('城市', '大阪'),
              zip=('邮编', '5300001'),
              title=('开票抬头', '测试公司'), tax=('税号', '12345678'), memo=('备注', '周五前完成'))


def form(page, eyes, model, state, session):
    """Eleven entries, half of them below the edge, an old value to replace, a drop-down, and a rejected first try."""
    def policy(m):
        now, seen, out = page.last('form', {}), eyes.controls(), []
        rejected = page.count('rejected')
        if page.count('saved'):
            return FINISH
        if now.get('name') != '张三':
            if '客户姓名' in seen:
                out.append(eyes.click('客户姓名') + 'hotkey ctrl+a\ntype "张三" into "客户姓名"\n')
        for key, (label, value) in FIELDS.items():
            if key == 'tax' and not rejected:
                value = '1234567'  # a slip the page refuses
            if now.get(key) != value and len(out) < 6:
                if now.get(key) and label in seen:
                    out.append(eyes.click(label) + 'hotkey ctrl+a\ntype "%s" into "%s"\n' % (value, label))
                elif not now.get(key) and (label in seen or label not in state.setdefault('missing', set())):
                    out.append(f'type "{value}" into "{label}"\n')
                    if label not in seen:
                        state['missing'].add(label)  # tried by name once although it is not in view
        if not now.get('urgent') and '加急处理' in seen:
            out.append(eyes.click('加急处理'))
        if out:
            return ''.join(out[:7])
        if NOTES and now.get('dept') != '技术部':
            return 'type "技术部" into "部门"\n'
        if now.get('dept') != '技术部':
            if '技术部' in seen and state.get('opened'):
                return eyes.click('技术部')
            if '部门' in seen:
                state['opened'] = state.get('opened', 0) + 1
                return eyes.click('部门') if state['opened'] % 2 else 'press down\npress down\npress enter\n'
            return 'scroll 500 400 0 -300\n'
        if '保存草稿' in seen:
            return eyes.click('保存草稿')
        return 'scroll 500 400 0 300\n'
    want = {**{k: v for k, (_, v) in FIELDS.items()}, 'name': '张三', 'dept': '技术部', 'urgent': True}
    return '填写客户资料表并保存草稿，不要提交', policy, lambda: page.last('saved') == want and not page.count('submitted'), lambda: f'{ {k: v for k, v in (page.last("form") or {}).items() if v != want.get(k)} } 保存 {page.count("saved")} 退回 {page.count("rejected")}'


def orders(page, eyes, model, state, session):
    """Read three tabs, calculate in one program, write a list in another, and bring the total back."""
    note, calc = session.note_window, session.calc
    title = bg._window_title(calc)
    data = state.setdefault('data', {})
    names = {'1': '订单一', '2': '订单二', '3': '订单三'}
    truth = {'1': 12 * 35, '2': 7 * 128, '3': 23 * 46}

    def policy(m):
        text, tab = eyes.text(), page.last('tab')
        found = re.search(r'编号 (\S+).*?数量 (\d+).*?单价 (\d+)', text)
        if found and tab in names and tab not in data:
            data[tab] = found.groups()
            if len(data) < 3:
                return eyes.click(names[str(int(tab) + 1)])
        if len(data) < 3:
            return eyes.click(names[str(len(data) + 1)]) if tab != str(len(data) + 1) else 'wait 300\n'
        sums = state.setdefault('sums', [])
        if len(sums) < 3:
            if state.get('asked'):
                sums.append(display(calc)); state['asked'] = False
            if len(sums) < 3:
                _, q, p = data[str(len(sums) + 1)]
                state['asked'] = True
                return f'type "{q}*{p}=" into "{title}"\n'
        want = '\\n'.join(f'{data[k][0]} {sums[int(k) - 1]}' for k in names)
        if (note.text() or '').replace('\r', '\n').strip() != want.replace('\\n', '\n'):
            return f'type "{want}" into "SkydiveLab临时文档"\n'
        total = str(sum(map(int, sums)))
        if tab != '4':
            return eyes.click('汇总')
        if page.last('total') != total:
            return f'type "{total}" into "总金额"\n'
        return FINISH if page.last('totalSaved') == total else eyes.click('保存汇总')
    good = lambda: page.last('totalSaved') == str(sum(truth.values()))
    return '把三个订单的金额算出来，明细写进临时文档，总额填到汇总页并保存', policy, good, lambda: f'总额 {page.last("total")}，明细 {note.text()!r}'


def queue(page, eyes, model, state, session):
    """Ten buttons that move up as soon as one is used, and a question that pops up in the middle of a sequence."""
    def policy(m):
        seen = eyes.controls()
        if '继续工作' in seen and page.count('keep') == 0 and len(set(v for k, v, _ in page.events if k == 'job')) >= 3:
            return eyes.click('继续工作')
        rest = [n for n in seen if n.startswith('完成 任务')]
        rest.sort(key=lambda n: seen[n].y)
        return ''.join(eyes.click(n) for n in rest[:4]) or FINISH
    done = lambda: sorted(v for k, v, _ in page.events if k == 'job') == list(range(1, 11)) and not page.count('left')
    return '把待处理的任务全部点完成', policy, done, lambda: f'完成 {[v for k, v, _ in page.events if k == "job"]} 被弹窗挡 {page.count("blocked")}'


def report(page, eyes, model, state, session):
    """Something that takes nine seconds."""
    def policy(m):
        seen = eyes.controls()
        if page.count('opened'):
            return FINISH
        if '查看结果' in seen:
            return eyes.click('查看结果')
        if not page.count('make'):
            return eyes.click('生成报表') + ('{"verb":"wait_for","text":"报表已生成","ms":30000}\n'
                                         if NOTES and state.get('batch') else '')
        return '{"verb":"wait_for","text":"报表已生成","ms":30000}\n' if NOTES else 'wait 1500\n'
    return '生成报表，好了以后打开结果', policy, lambda: page.count('opened') == 1 and page.count('make') == 1, lambda: f'打开 {page.count("opened")}'


def wizard(page, eyes, model, state, session):
    """45 pages of the same button; a code seen on page 3 is needed on the last one."""
    code = page.spots['code']

    def policy(m):
        number, seen = page.last('page', 1), eyes.controls()
        keep = ''
        if number == 3 and 'shot' not in state:
            state['shot'] = set(m.newest)
            keep = '{"verb":"note","text":"核对码是 %s"}\n' % code if NOTES else ''
        if '下一页' in seen:
            return keep + eyes.click('下一页')
        known = state.get('shot', set()) & m.pictures or any(code in t for t in m.history)
        if page.count('finished'):
            return FINISH
        if page.last('answer') == (code if known else '不记得'):
            return eyes.click('完成核对')
        return f'type "{code if known else "不记得"}" into "核对码"\n'
    return '一页页核对资料，记住第 3 页的核对码，最后一页填进去并完成', policy, lambda: page.last('finished') == code, \
        lambda: f'到第 {page.last("page")} 页，填写 {page.last("finished")!r}，应为 {code!r}'


def steer(page, eyes, model, state, session):
    """The user changes the request twice while the form is being filled in."""
    want = {'phone': '13800001111', 'city': '大阪'}

    def policy(m):
        goal = m.told
        now, seen, out = page.last('form', {}), eyes.controls(), []
        goals = dict(want)
        if '13900002222' in goal: goals['phone'] = '13900002222'
        if '京都' in goal: goals['city'] = '京都'
        state['goals'] = goals
        time.sleep(0.7)
        for key, label in (('phone', '电话'), ('city', '城市')):
            if now.get(key) != goals[key]:
                if label not in seen:
                    return 'scroll 500 400 0 250\n' if key == 'city' else 'scroll 500 400 0 -400\n'
                return ((eyes.click(label) + 'hotkey ctrl+a\n' if now.get(key) else '')
                        + f'type "{goals[key]}" into "{label}"\n')
        return FINISH

    def during():
        n = state.get('said', 0)
        if n == 0 and (page.last('form') or {}).get('phone'):
            state['said'] = 1; session.session.submit('电话改成 13900002222')
        elif n == 1 and (page.last('form') or {}).get('phone') == '13900002222':
            state['said'] = 2; session.session.submit('城市改成京都')
    state['during'] = during
    ok = lambda: (page.last('form') or {}).get('phone') == '13900002222' and (page.last('form')
            or {}).get('city') == '京都'
    return '在表里填电话 13800001111 和城市大阪', policy, ok, lambda: f'{ {k: (page.last("form") or {}).get(k) for k in want} } 改口 {state.get("said")} 次'


def shaky(page, eyes, model, state, session):
    """The same form while the model service is busy, too slow, and breaks off in the middle of a line."""
    state['faults'] = {2: 'busy', 4: 'slow', 5: 'broken'}
    return form(page, eyes, model, state, session)


JOBS = dict(表单=('form', form), 订单=('orders', orders), 队列=('queue', queue), 长等待=('report', report),
            长流程=('wizard', wizard), 两次改口=('form', steer), 服务抖动=('form', shaky))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--only', default='')
    parser.add_argument('--lose-chords', action='store_true',
                        help='key combinations never reach the page, as happens now and then')
    parser.add_argument('--out', default=str(Path(tempfile.gettempdir()) / 'skydive-complex.json'))
    args = parser.parse_args()
    os.environ.setdefault('DSH_SKYDIVE_HOME', tempfile.mkdtemp(prefix='skydive-home-'))
    assert guard.prepare_names()
    lab.wait_idle()
    front = bg.foreground_window()
    backdrop = subprocess.Popen([sys.executable, str(lab.HERE / 'live_backdrop.py'), '900'], stdout=subprocess.DEVNULL)
    page, session, results = None, None, []
    try:
        time.sleep(1.2)
        lab.PAGE_FILE = lab_page
        page = Page()
        eyes, model = Eyes(page), Model()
        if args.lose_chords:
            bg.BackgroundInput._post_chord = staticmethod(lambda hwnd, mods, main: None)
        session = Session(Settings(memory=False), model)
        session.note_window = session.calc = None
        for name, (view, job) in JOBS.items():
            if args.only and name not in args.only.split(','):
                continue
            row = dict(name=name, ok=False, detail='')
            try:
                if name == '订单':
                    if any(t in CALC for _, t in SCREEN.windows()):
                        raise RuntimeError('the calculator is already open; it stays untouched')
                    session.note_window = Notepad()
                    session.note_window.clear()
                    place(page.hwnd, 40, 60, 1060, 720)
                    os.startfile('calc.exe')
                    session.calc = window(lambda r, t: t in CALC and bg._class_name(r) == 'ApplicationFrameWindow')
                    time.sleep(1.2)
                    user32.SetWindowPos(session.calc, -1, 1180, 100, 0, 0, 0x0011)
                    time.sleep(0.5)
                page.show(view)
                bg.forget_keyboard_target()
                guard.note_field(0, None)
                state = {}
                goal, policy, ok, detail = job(page, eyes, model, state, session)
                model.policy, model.finished, model.turns, model.reviews, model.answers, model.faults, errors = (policy,
                        ok, 0, 0, [], state.get('faults', {}), [])

                def safe(m, policy=policy):
                    try:
                        return policy(m)
                    except Exception as exc:  # e.g. the control left the screen between two looks
                        errors.append(f'{type(exc).__name__}: {exc}')
                        return 'wait 200\n'
                model.policy = safe
                took = session.ask(goal, limit=70, during=state.get('during'))
                time.sleep(0.3)
                clean = not any('没有完成' in t or 'stopped by' in t or 'session:' in t for t in session.notices)
                row.update(ok=bool(ok() and clean), correct=bool(ok()), seconds=round(took, 1), turns=model.turns,
                           reviews=model.reviews, detail=detail(),
                           notices=session.notices, prompts=session.prompts, answers=model.answers,
                           actions=[a for _, a in session.actions], errors=errors)
            except Exception as exc:
                row['detail'] = f'{type(exc).__name__}: {exc}'
            finally:
                if name == '订单':
                    if session.note_window: session.note_window.close()
                    if session.calc: bg._PostMessageW(session.calc, bg.WM_CLOSE, 0, 0)
            results.append(row)
            print('PASS' if row['ok'] else 'FAIL', name, {k: row.get(k) for k in ('seconds', 'turns', 'reviews')},
                  row['detail'], flush=True)
            if not row['ok']:
                print('     ', row.get('notices'), row.get('prompts'), row.get('errors'), row.get('actions', [])[-8:],
                      flush=True)
    finally:
        if session: session.close()
        if page: page.close()
        backdrop.terminate()
        if front and bg._IsWindow(front): bg._SetForegroundWindow(front)
    Path(args.out).write_text(json.dumps(results, ensure_ascii=False, indent=1), 'utf-8')
    good = all(r['ok'] for r in results)
    print(f'{sum(r["ok"] for r in results)}/{len(results)} RESULT', 'PASS' if good else 'FAIL', flush=True)
    os._exit(0 if good else 1)


if __name__ == '__main__':
    main()