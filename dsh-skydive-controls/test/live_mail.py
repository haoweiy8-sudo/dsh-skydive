"""Mail files with the real Excel and the recognition of Windows. Outlook is not started and no letter is sent; everything is made up.

Run: python -B test/live_mail.py
"""
from email.message import EmailMessage
from email.utils import format_datetime
from datetime import datetime, timedelta, timezone
import io

import live_reshape
from live_reshape import check, near


def letters(job):
    """From a folder of letters to a table, and from their attachments to a list of invoices."""
    import sample_invoices as made
    box = job.out / '邮件'
    box.mkdir()
    facts = [made.invoice(n, seed='mail') for n in range(6)]
    for n, f in enumerate(facts):
        one = EmailMessage()
        one['From'], one['To'] = f'"客户{n}" <kunde{n}@example.com>', 'li@example.com'
        one['Subject'] = f'订单 A-{1000 + n} 的发票'
        one['Date'] = format_datetime(datetime(2026, 12, 1, 9, 30, tzinfo=timezone(timedelta(hours=8))) + timedelta(days=n))
        one.set_content(f'您好：\n\n订单号：A-{1000 + n}\n金额：{f["total"] / 100:,.2f} 元\n备注："加急"，请查收。\n')
        one.add_alternative(f'<p>您好：</p><p>订单号：A-{1000 + n}<br>金额：{f["total"] / 100:,.2f} 元<br>备注："加急"，请查收。</p><table><tr><th>品名</th><th>数量</th><th>单价</th></tr>'
                            f'<tr><td>键盘</td><td>{n + 1}</td><td>99.50</td></tr><tr><td>鼠标</td><td>{2 * n + 1}</td><td>45.00</td></tr></table>', subtype='html')
        picture = io.BytesIO()
        made.draw(f).save(picture, 'PNG')
        one.add_attachment(picture.getvalue(), maintype='image', subtype='png', filename='发票.png')
        (box / f'信{n}.eml').write_bytes(bytes(one))
    job.do('new', sheet='开始')
    told = job.run('mail', 'list', folder='桌面\\邮件')
    check('the letters are listed', '6 letters' in told and '客户5' in told, told)
    told = job.run('mail', 'table', fields=['订单号', '金额', '备注'], sheet='订单')
    rows = job.cells('订单')
    check('a row for each letter', len(rows) == 7 and [r[-3] for r in rows[1:]] == [f'A-{1000 + n}' for n in range(5, -1, -1)], (told, rows[:3]))
    check('quotation marks survive', all('"加急"' in str(r[-1]) for r in rows[1:]), rows[1])
    told = job.run('mail', 'table', what='tables', sheet='明细')
    rows = job.cells('明细')
    check('the tables in the letters', len(rows) == 13 and sum(r[3] for r in rows[1:]) == 57 and near(rows[1][4], 99.5), (told, rows[:4]))
    told = job.run('mail', 'save', to='桌面\\附件', match='发票')
    check('six attachments of one name', len(list((job.out / '附件').glob('发票*.png'))) == 6, told)
    told = job.do('invoices', folder='桌面\\附件')
    rows = job.cells('发票清单')
    right = sorted(f['number'] for f in facts) == sorted(str(r[1]) for r in rows[1:])
    check('the invoices from the letters', right and near(sum(r[7] for r in rows[1:]), sum(f['total'] for f in facts) / 100), (told, [r[:9] for r in rows]))
    told = job.run('mail', 'reply', mail=1, text='收到，谢谢。')
    check('the answer is a draft', 'NOT sent' in told and len(list(box.glob('草稿*.eml'))) == 1, told)
    told = job.run('mail', 'send', draft='d1')
    check('it is not sent from a file', 'REFUSED' in told or 'cannot be sent' in told, told)


if __name__ == '__main__':
    live_reshape.main({'letters': letters}, __file__)