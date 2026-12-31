"""How long the same piece of work takes: with the model, as one plain sentence, and as a flow. Real windows, simulated model (free).

    python live_speed.py [--think 1.145] [--out file.json]

Every request to the simulated model takes as long as one with a picture took on average with the real one.
"""
import argparse
import asyncio
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import live_complex as big
import live_lab as lab
from live_complex import FINISH, Eyes, Model, Page
from live_lab import Session, Settings, bg, guard, os

FIELDS = (('电话', 'phone', '13800001111'), ('邮箱', 'mail', 'a@example.com'), ('公司', 'org', '测试公司'), ('城市', 'city', '大阪'), ('邮编', 'zip', '5300001'), ('备注', 'memo', '周五前完成'))


class Thinking(Model):
    think = 1.145

    async def stream_fast_action(self, messages):
        await asyncio.sleep(self.think)
        async for part in super().stream_fast_action(messages):
            yield part


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--think', type=float, default=Thinking.think)
    parser.add_argument('--out', default=str(Path(tempfile.gettempdir()) / 'skydive-speed.json'))
    args = parser.parse_args()
    os.environ.setdefault('DSH_SKYDIVE_HOME', tempfile.mkdtemp(prefix='skydive-home-'))
    Thinking.think = args.think
    assert guard.prepare_names()
    lab.wait_idle()
    front = bg.foreground_window()
    backdrop = subprocess.Popen([sys.executable, str(lab.HERE / 'live_backdrop.py'), '300'], stdout=subprocess.DEVNULL)
    page, session, rows = None, None, []
    try:
        time.sleep(1.2)
        lab.PAGE_FILE = big.lab_page
        page = Page()
        eyes, model = Eyes(page), Thinking()
        session = Session(Settings(memory=False, actionSpeed='balanced'), model)

        def job(name, goal, policy, good):
            before = len(session.notices)
            model.policy, model.finished, model.turns, model.reviews, model.answers = policy, good, 0, 0, []
            took = session.ask(goal, limit=60)
            time.sleep(.3)
            rows.append(dict(name=name, seconds=round(took, 2), turns=model.turns + model.reviews, ok=bool(good()), told=session.notices[before:], answers=model.answers[-3:]))
            print(rows[-1], flush=True)

        def fresh():
            page.show('form')
            bg.forget_keyboard_target()
            guard.note_field(0, None)
            time.sleep(.4)

        def filled():
            now = page.last('form') or {}
            return all(now.get(key) == value for _, key, value in FIELDS) and bool(now.get('urgent'))

        def careful(m):  # one field after the other, as a model does that looks after every step
            now = page.last('form') or {}
            left = [(label, value) for label, key, value in FIELDS if now.get(key) != value]
            if left:
                return f'type "{left[0][1]}" into "{left[0][0]}"\n'
            return FINISH if now.get('urgent') else eyes.click('加急处理')
        nothing = lambda m: 'done "交给模型了"\n'
        fresh()
        job('填表 7 步，模型每步看一次', '把张三的资料填进表里，加急', careful, filled)
        job('保存成流程', '把刚才的操作存成流程，叫填客户表', nothing, lambda: True)
        fresh()
        job('同样的 7 步，流程重放', '跑一下填客户表', nothing, filled)
        fresh()
        job('一句话点一下，模型来做', '帮我把加急处理那一项勾上', lambda m: FINISH if (page.last('form') or {}).get('urgent') else eyes.click('加急处理'), lambda: (page.last('form') or {}).get('urgent'))
        fresh()
        job('一句话点一下，本机直接做', '点击加急处理', nothing, lambda: (page.last('form') or {}).get('urgent'))
        fresh()
        job('一句话填一项，本机直接做', '在 电话 里输入：13800001111', nothing, lambda: (page.last('form') or {}).get('phone') == '13800001111')
        page.show('queue')
        bg.forget_keyboard_target()
        time.sleep(.4)
        jobs = lambda: sorted(v for key, v, _ in page.events if key == 'job') == list(range(1, 11))

        def one_by_one(m):
            seen = eyes.controls()
            if '继续工作' in seen and not page.count('keep'):
                return eyes.click('继续工作')
            rest = sorted((n for n in seen if n.startswith('完成 任务')), key=lambda n: seen[n].y)
            return eyes.click(rest[0]) if rest else FINISH
        job('十个会移动的按钮，每次点一个', '把待处理的任务全部点完成', one_by_one, jobs)
        page.show('queue')
        bg.forget_keyboard_target()
        time.sleep(.4)

        def by_name(m):
            seen = eyes.controls()
            if '继续工作' in seen and not page.count('keep'):
                return eyes.click('继续工作')
            rest = sorted((n for n in seen if n.startswith('完成 任务')), key=lambda n: seen[n].y)
            return ''.join('{"verb":"click","name":"%s"}\n' % n for n in rest) or FINISH
        job('同样十个按钮，一次请求按名字点', '把待处理的任务全部点完成', by_name, jobs)
    finally:
        if session: session.close()
        if page: page.close()
        backdrop.terminate()
        if front and bg._IsWindow(front): bg._SetForegroundWindow(front)
    Path(args.out).write_text(json.dumps(rows, ensure_ascii=False, indent=1), 'utf-8')
    good = all(r['ok'] for r in rows)
    print('RESULT', 'PASS' if good else 'FAIL', flush=True)
    os._exit(0 if good else 1)


if __name__ == '__main__':
    main()
