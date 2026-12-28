"""Rings around small things in a real browser window, with a scripted model whose eyes are bad.

Numbers of a table, a word in a paragraph, a button and a number that only exists as a drawing. The page tells where
they really are; every ring must hold its target and no other number. No model is called.
Run: python -B test/live_mark.py
"""
import json
import subprocess
import tempfile
import time
from pathlib import Path

import live_lab as lab
from live_lab import Quiet, Script, Session, Settings, bg, model_point, place, window
import taskbar

PAGE = """<!doctype html><meta charset=utf-8><title>SkydiveMark</title><style>body{font:14px sans-serif;margin:20px}
td{width:60px;text-align:right;padding:1px 4px;border:1px solid #ccc}table{border-collapse:collapse}</style>
<table id=t></table><p id=p>这一段文字里有一个很小的词 kiwi 和另一个词 kiwis，还有数字 12 和 2。</p><button id=b>提交订单</button>
<canvas id=c width=400 height=120></canvas><script>
const cells={};for(let r=0;r<12;r++){const row=t.insertRow();for(let k=0;k<6;k++){const c=row.insertCell(),n=r*6+k+1;c.innerHTML='<span>'+n+'</span>';cells[n]=c.firstChild}}
const g=c.getContext('2d');g.font='14px sans-serif';for(let i=0;i<20;i++)g.fillText(100+i,10+(i%10)*38,30+Math.floor(i/10)*22);
function box(e){const r=e.getBoundingClientRect();return[r.left,r.top,r.right,r.bottom]}
function word(w){const n=p.firstChild,i=n.data.indexOf(w),r=document.createRange();r.setStart(n,i);r.setEnd(n,i+w.length);return box(r)}
const o=box(c),d={};for(let i=0;i<20;i++){const m=g.measureText(100+i);d[100+i]=[o[0]+10+(i%10)*38,o[1]+19+Math.floor(i/10)*22,o[0]+10+(i%10)*38+m.width,o[1]+30+Math.floor(i/10)*22]}
document.title='SkydiveMark '+JSON.stringify({s:devicePixelRatio,cell:Object.fromEntries(Object.entries(cells).map(([n,e])=>[n,box(e)])),word:word('kiwi'),button:box(b),drawn:d})
</script>"""
rows = []


def main():
    lab.wait_idle()
    shown = []
    Quiet.show = lambda self, cmd, point: shown.append([point(x, y) for x, y in cmd.args['points']]) or True
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        file = Path(folder) / 'mark.html'
        file.write_text(PAGE, 'utf-8')
        edge = subprocess.Popen([r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',
                                 f'--user-data-dir={folder}/profile', '--no-first-run',
                                 '--disable-sync', '--force-renderer-accessibility',
                                 '--disable-features=msEdgeSidebarV2,CalculateNativeWinOcclusion',
                                 f'--app={file.as_uri()}'])
        script = Script()
        session = Session(Settings(memory=False), script)
        try:
            hwnd = window(lambda r, title: 'SkydiveMark {' in title)
            place(hwnd, 100, 100, 1100, 850)
            time.sleep(1.5)
            uia = bg._Uia.client()
            page = uia.ElementFromHandle(hwnd).FindFirst(4, uia.CreatePropertyCondition(30003, 50030))
            # a window title is cut off after 255 characters
            truth = json.loads(page.CurrentName.split('SkydiveMark ')[1])
            area = page.CurrentBoundingRectangle

            def real(box):
                return tuple(v * truth['s'] + (area.left, area.top)[i % 2] for i, v in enumerate(box))
            numbers = {**truth['cell'], **truth['drawn']}
            jobs = [(n, truth['cell'][n], False) for n in ('2', '7', '12', '40', '72')]
            jobs += [('kiwi', truth['word'], False), ('提交订单', truth['button'], False)]
            jobs += [(n, truth['drawn'][n], True) for n in ('104', '117')]
            for i, (text, box, drawn) in enumerate(jobs):
                box = real(box)
                middle = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
                off = ((14, 9), (-12, 11), (10, -12), (-15, -8))[i % 4]  # pixels: about a whole row
                x, y = model_point(round(middle[0] + off[0]), round(middle[1] + off[1]))
                line = {'verb': 'mark', 'text': text, 'x': x, 'y': y, 'color': 'red'}

                def closer():
                    zoomed = session.session.zoomed
                    if not zoomed:
                        return 'done "no picture"\n'
                    wide, high = zoomed[2] - zoomed[0], zoomed[3] - zoomed[1]
                    zoom = [round(v) for v in ((box[0] - zoomed[0]) / wide * 100, (box[1] - zoomed[1]) / high * 100,
                                               (box[2] - zoomed[0]) / wide * 100, (box[3] - zoomed[1]) / high * 100)]
                    return json.dumps({**line, 'zoom': zoom}, ensure_ascii=False) + '\ndone "好"\n'
                first = json.dumps(line, ensure_ascii=False) + '\n'
                script.replies, script.asked = [first, closer] if drawn else [first + 'done "好"\n'], []
                shown.clear()
                took = session.ask(f'把 {text} 圈出来', limit=25)
                ok, why = len(shown) == 1, f'{len(shown)} rings {session.notices}'
                if ok:
                    xs, ys = zip(*shown[0])
                    has = (min(xs) <= box[0] + 2 and max(xs) >= box[2] - 2 and min(ys) <= middle[1] - 4
                           and max(ys) >= middle[1] + 4)
                    others = [n for n, b in numbers.items() if n != text and min(xs) < sum(real(b)[::2]) / 2 < max(xs)
                              and min(ys) < sum(real(b)[1::2]) / 2 < max(ys)]
                    ok, why = (has and not others,
                               f'圈 {max(xs) - min(xs):.0f}×{max(ys) - min(ys):.0f}，字 {box[2] - box[0]:.0f}×{box[3] - box[1]:.0f}，圈进别的数字 {others}')
                rows.append(ok)
                print('PASS' if ok else 'FAIL', f'圈「{text}」{"（画在图片里）" if drawn else ""}', why, f'{took:.1f} 秒',
                      flush=True)
            bar = taskbar.Taskbar(bg)
            for action, check in (('minimize', lambda: lab.user32.IsIconic(hwnd)),
                                  ('front', lambda: not lab.user32.IsIconic(hwnd)),
                                  ('maximize', lambda: lab.user32.IsZoomed(hwnd)),
                                  ('front', lambda: lab.user32.IsZoomed(hwnd)),
                                  ('restore', lambda: not lab.user32.IsZoomed(hwnd))):
                script.replies = [json.dumps({'verb': 'window', 'action': action, 'text': 'SkydiveMark'}) + '\n',
                                  'done "好"\n']
                script.asked = []
                session.ask('调整这个窗口', limit=25)
                ok = bool(check())
                rows.append(ok)
                print('PASS' if ok else 'FAIL', f'窗口 {action}', '' if ok else str(session.notices), flush=True)
            print('用户窗口只核对名字，不操作：', end='')
            for name in ('DSH', 'Claude'):
                try:
                    print(name, '->', taskbar.pick([(w[0], bg._window_title(w[0]), w[3]) for w in bar._windows()],
                                                   name)[1][-20:], end='；')
                except ValueError:
                    print(name, '-> 没开', end='；')
            print()
        finally:
            session.close()
            edge.terminate()
            time.sleep(.8)
    print(f'{sum(rows)}/{len(rows)} RESULT', 'PASS' if rows and all(rows) else 'FAIL')
    return 0 if rows and all(rows) else 1


if __name__ == '__main__':
    raise SystemExit(main())
