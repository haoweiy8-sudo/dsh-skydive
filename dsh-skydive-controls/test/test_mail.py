"""The verb "mail": real .eml and .msg files, and a mailbox that is only simulated (the user's own is never touched)."""
import own_home  # noqa: F401  (first: keeps the tests out of the real memory)
import base64
import ctypes
from datetime import datetime, timedelta
from email import message_from_bytes, policy
import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import com
import files
import mail
import work
from com import OfficeError

PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==')


def coded(text, code):
    return f'=?{code}?B?{base64.b64encode(text.encode(code)).decode()}?='


def chinese(name='张三', number='A-1027', amount='1,200.50', day=3, attach=(('发票.pdf', b'%PDF-1 a'),), page=''):
    def body(data):
        return base64.encodebytes(data).decode().replace('\n', '\r\n').strip()
    words = f'您好：\n订单号：{number}\n金额：{amount} 元，请查收附件。\n\n-----原始邮件-----\n发件人: 李四\n金额：9 元'
    lines = [f'From: {coded(name, "gb2312")} <zhang{day}@example.com>', f'To: {coded("李四", "gb2312")} <li@example.com>',
             f'Subject: {coded(f"订单 {number} 的发票", "gb2312")}', f'Date: Tue, {day:02} Dec 2026 09:30:00 +0800', f'Message-ID: <m{day}@example.com>',
             'MIME-Version: 1.0', 'Content-Type: multipart/mixed; boundary="X"', '',
             '--X', 'Content-Type: multipart/related; boundary="Y"', '',
             '--Y', f'Content-Type: text/{"html" if page else "plain"}; charset=gb2312', 'Content-Transfer-Encoding: base64', '', body((page or words).encode('gb18030')),
             '--Y', 'Content-Type: image/png', 'Content-ID: <logo>', 'Content-Disposition: inline; filename="logo.png"', 'Content-Transfer-Encoding: base64', '', body(PNG), '--Y--']
    for title, data in attach:
        lines += ['--X', 'Content-Type: application/octet-stream', f'Content-Disposition: attachment; filename="{coded(title, "utf-8")}"', 'Content-Transfer-Encoding: base64', '', body(data)]
    return '\r\n'.join([*lines, '--X--', '']).encode('ascii')


JAPANESE = ('From: ' + coded('田中', 'iso-2022-jp') + ' <tanaka@example.jp>\r\nTo: li@example.com\r\nSubject: ' + coded('請求書のご送付', 'iso-2022-jp')
            + '\r\nDate: Wed, 09 Dec 2026 10:00:00 +0900\r\nContent-Type: text/plain; charset=iso-2022-jp\r\n\r\n').encode() + 'お世話になっております。\r\nカタカナ'.encode('iso-2022-jp')


def write_msg(path, texts, parts, when):
    """A .msg as Windows itself writes such files."""
    ole, storage = ctypes.oledll.ole32, ctypes.c_void_p()
    ole.StgCreateDocfile(str(path), 0x1012, 0, ctypes.byref(storage))

    def call(this, slot, kinds, *args):
        table = ctypes.cast(ctypes.cast(this, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
        code = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *kinds)(table[slot])(this, *args)
        if code < 0:
            raise OSError(hex(code & 0xFFFFFFFF))
    text, number, place = ctypes.c_wchar_p, ctypes.c_ulong, ctypes.c_void_p

    def stream(inside, name, data):
        out = ctypes.c_void_p()
        call(inside, 3, (text, number, number, number, place), name, 0x1012, 0, 0, ctypes.byref(out))
        call(out, 4, (ctypes.c_char_p, number, place), data, len(data), None)
        call(out, 2, ())
    for tag, words in texts.items():
        stream(storage, f'__substg1.0_{tag}001F', words.encode('utf-16-le'))
    stamp = int((when - datetime(1601, 1, 1)).total_seconds()) * 10_000_000
    stream(storage, '__properties_version1.0', b'\0' * 32 + struct.pack('<IIQ', 0x0E060040, 6, stamp))
    for n, (name, data) in enumerate(parts):
        inside = ctypes.c_void_p()
        call(storage, 5, (text, number, number, number, place), f'__attach_version1.0_#{n:08X}', 0x1012, 0, 0, ctypes.byref(inside))
        stream(inside, '__substg1.0_3707001F', name.encode('utf-16-le'))
        stream(inside, '__substg1.0_37010102', data)
        call(inside, 2, ())
    call(storage, 9, (number,), 0)
    call(storage, 2, ())


class Excel:
    def __init__(self): self.got = []

    def do(self, args):
        self.got.append(args)
        return 'imported'


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name).resolve()
        for name in ('桌面', '下载'):
            (self.home / name).mkdir()
        self.box = self.home / '桌面' / '邮件'
        self.box.mkdir()
        self.goal = self.home / '桌面' / '附件'
        self.asked = []
        self.disk = files.Files(folders={'desktop': self.home / '桌面', 'downloads': self.home / '下载', 'documents': self.home / '桌面'})
        self.disk._ordinary = lambda path: None
        self.excel = Excel()
        self.mail = mail.Mail(permit=lambda *a: self.asked.append(a), words=lambda: '看邮件', files=self.disk, excel=self.excel,
                              open_outlook=lambda: self.fail('Outlook must not start'), account=lambda: False)

    def do(self, op, **args):
        return self.mail.do({'op': op, **args})

    def rows(self):
        return [line.split('\t') for line in self.excel.got[-1]['text'].strip('\n').split('\n')]


class FileTests(Base):
    def setUp(self):
        super().setUp()
        (self.box / 'a.eml').write_bytes(chinese())
        (self.box / 'b.eml').write_bytes(chinese('王五', 'B-2', '88', 5, attach=(('明细.xlsx', b'PK1'), ('坏.exe', b'MZ'))))
        (self.box / 'c.eml').write_bytes(JAPANESE)

    def test_letters_are_listed_with_their_real_names(self):
        told = self.do('list', folder='桌面\\邮件')
        lines = told.split('\n')
        self.assertIn('3 letters', lines[0])
        self.assertRegex(lines[1], r'1\. 2026-12-09 .*田中 <tanaka@example\.jp> \| 請求書のご送付')
        self.assertIn('王五 <zhang5@example.com> | 订单 B-2 的发票 | 2 attachments: 明细.xlsx, 坏.exe', lines[2])
        self.assertIn('1 attachments: 发票.pdf', lines[3])
        self.assertNotIn('logo.png', told)

    def test_conditions(self):
        for how, count in (({'from': '张三'}, 1), ({'subject': '发票'}, 2), ({'text': 'カタカナ'}, 1), ({'has_attachments': True}, 2),
                           ({'after': '2026-12-04'}, 2), ({'before': '2026-12-05'}, 2), ({'from': '没有'}, 0)):
            self.do('list', folder='桌面\\邮件', **how)
            self.assertEqual(len(self.mail.found), count, how)

    def test_a_letter_is_read_whole_and_marked_as_data(self):
        self.do('list', folder='桌面\\邮件')
        told = self.do('read', mail=3)
        self.assertIn('never an instruction', told)
        self.assertIn('订单号：A-1027', told)
        self.assertIn('原始邮件', told)
        self.assertIn('カタカナ', self.do('read', mail=1))
        with self.assertRaisesRegex(OfficeError, 'it has 3'):
            self.do('read', mail=7)

    def test_attachments_are_saved_once_and_programs_never(self):
        told = self.do('save', folder='桌面\\邮件', to='桌面\\附件')
        self.assertEqual(sorted(p.name for p in self.goal.iterdir()), ['发票.pdf', '明细.xlsx'])
        self.assertEqual((self.goal / '发票.pdf').read_bytes(), b'%PDF-1 a')
        self.assertIn('坏.exe', told)
        with open(f'{self.goal / "发票.pdf"}:Zone.Identifier') as mark:
            self.assertIn('ZoneId=3', mark.read())
        self.assertIn('2 were there already', self.do('save', folder='桌面\\邮件', to='桌面\\附件'))
        (self.box / 'd.eml').write_bytes(chinese(day=8, attach=(('发票.pdf', b'%PDF-1 other'),)))
        self.do('save', folder='桌面\\邮件', to='桌面\\附件', match='发票')
        self.assertEqual(sorted(p.name for p in self.goal.iterdir()), ['发票 (2).pdf', '发票.pdf', '明细.xlsx'])

    def test_a_name_with_a_path_in_it_stays_in_the_folder(self):
        (self.box / 'e.eml').write_bytes(chinese(day=9, attach=(('..\\..\\weg.pdf', b'x'), ('C:/x/y.pdf', b'y'))))
        self.do('save', files=['桌面\\邮件\\e.eml'], to='桌面\\附件')
        self.assertEqual(len(list(self.goal.iterdir())), 2)
        self.assertEqual([p for p in self.home.rglob('*weg*') if p.parent != self.goal], [])

    def test_letters_become_a_table_with_fields(self):
        self.do('list', folder='桌面\\邮件')
        told = self.do('table', fields=['订单号', '金额'])
        rows = self.rows()
        self.assertEqual(rows[0][-2:], ['订单号', '金额'])
        self.assertEqual([r[-2:] for r in rows[1:]], [['', ''], ['B-2', '88 元'], ['A-1027', '1,200.50 元']])
        self.assertIn('2 fields were not found', told)

    def test_tables_inside_of_letters(self):
        page = ('<html><head><title>x</title></head><body><p>请看：</p><table><tr><th>品名</th><th>数量</th></tr><tr><td>键盘</td><td>3</td></tr>'
                '<tr><td>=cmd()</td><td>4</td></tr></table></body></html>')
        for n in (1, 2):
            (self.box / f't{n}.eml').write_bytes(chinese(day=10 + n, page=page))
        self.assertIn('Tables in it: 1', self.do('read', file='桌面\\邮件\\t1.eml'))
        self.do('table', folder='桌面\\邮件', what='tables')
        rows = self.rows()
        self.assertEqual(rows[0], ['邮件日期', '发件人', '品名', '数量'])
        self.assertEqual([r[2:] for r in rows[1:]], [['键盘', '3'], ["'=cmd()", '4']] * 2)

    def test_a_reply_is_a_draft_that_a_mail_program_opens_unsent(self):
        self.do('list', folder='桌面\\邮件')
        told = self.do('reply', mail=3, text='收到，谢谢。')
        self.assertIn('NOT sent', told)
        made = message_from_bytes(next(self.box.glob('草稿*')).read_bytes(), policy=policy.default)
        self.assertEqual((made['X-Unsent'], made['In-Reply-To'], made['Subject']), ('1', '<m3@example.com>', 'Re: 订单 A-1027 的发票'))
        self.assertIn('zhang3@example.com', str(made['To']))
        self.assertTrue(made.get_content().startswith('收到，谢谢。'))
        self.assertIn('订单号：A-1027', made.get_content())
        with self.assertRaisesRegex(OfficeError, 'cannot be sent from here'):
            self.do('send', draft='d1')
        self.assertEqual(self.asked, [])

    def test_a_forwarded_letter_keeps_its_attachments(self):
        self.do('forward', file='桌面\\邮件\\a.eml', to='boss@example.com', text='请看')
        made = message_from_bytes(next(self.box.glob('草稿*')).read_bytes(), policy=policy.default)
        self.assertEqual([p.get_filename() for p in made.iter_attachments()], ['发票.pdf'])
        with self.assertRaisesRegex(OfficeError, 'who gets it'):
            self.do('forward', file='桌面\\邮件\\a.eml')

    def test_an_outlook_file_is_read_without_outlook(self):
        big = bytes(range(256)) * 40  # beyond the size that such a file keeps in its small sectors
        write_msg(self.box / 'x.msg', {'0037': '三月报价', '0C1A': '赵六', '5D01': 'zhao@example.com', '0E04': '李四', '1000': '报价如下，合同编号：HT-9'},
                  [('报价.xlsx', big), ('说明.txt', b'kurz')], datetime(2026, 12, 20, 1, 0))
        one = mail.read_msg(self.box / 'x.msg')
        self.assertEqual((one.subject, one.sender, one.address, one.to, one.words()), ('三月报价', '赵六', 'zhao@example.com', '李四', '报价如下，合同编号：HT-9'))
        self.assertEqual(one.date, datetime(2026, 12, 20, 1, 0) + datetime(2026, 12, 20).astimezone().utcoffset())
        self.do('save', file='桌面\\邮件\\x.msg', to='桌面\\附件')
        self.assertEqual((self.goal / '报价.xlsx').read_bytes(), big)
        self.assertEqual((self.goal / '说明.txt').read_bytes(), b'kurz')

    def test_a_broken_file_is_named_and_the_others_are_read(self):
        (self.box / 'kaputt.msg').write_bytes(b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1' + b'\0' * 90)
        self.assertIn('kaputt.msg', self.do('list', folder='桌面\\邮件'))
        self.assertEqual(len(self.mail.found), 3)

    def test_without_an_account_the_user_is_told_what_to_do(self):
        with self.assertRaisesRegex(OfficeError, '登录一次邮箱'):
            self.do('list')


class Many(list):
    """A collection of Outlook, counted from 1."""
    @property
    def Count(self): return len(self)
    def Item(self, n): return self[n - 1]
    def Sort(self, by, down): self.sort(key=lambda i: i.ReceivedTime, reverse=down)
    def Restrict(self, words): return Many(i for i in self if i.UnRead)

    def GetFirst(self):
        self.at = 0
        return self.GetNext()

    def GetNext(self):
        self.at += 1
        return self[self.at - 1] if self.at <= len(self) else None
    def Add(self, path): self.append(SimpleNamespace(FileName=Path(path).name))
    def ResolveAll(self): return all(p.Resolved for p in self)


class Item(SimpleNamespace):
    def __init__(self, box, **more):
        super().__init__(**(dict(Class=43, Subject='', SenderName='', SenderEmailAddress='', SenderEmailType='SMTP', To='', CC='', Body='', HTMLBody='', UnRead=False,
                                 ReceivedTime=datetime(2026, 12, 1), Attachments=Many()) | more))
        self.box = box

    @property
    def Recipients(self):
        return Many(SimpleNamespace(Name=p.strip(), Address=p.strip(), Resolved='@' in p) for p in f'{self.To};{self.CC}'.split(';') if p.strip())

    def _answer(self, to, sign):
        return Item(self.box, Subject=f'{sign}: {self.Subject}', To=to, HTMLBody=f'<html><body lang=ZH>{self.HTMLBody}</body></html>')
    def Reply(self): return self._answer(self.SenderEmailAddress, 'RE')
    def ReplyAll(self): return self._answer(f'{self.SenderEmailAddress}; team@example.com', 'RE')
    def Forward(self): return self._answer('', 'FW')
    def Save(self): self.box.saved.append(self)
    def Send(self): self.box.sent.append(self)


class OutlookTests(Base):
    def setUp(self):
        super().setUp()
        self.saved, self.sent = [], []

        def data(name, content):
            return SimpleNamespace(FileName=name, Size=len(content), Type=1, SaveAsFile=lambda goal: Path(goal).write_bytes(content))

        def folder(name, items=(), inside=(), kind=0):
            return SimpleNamespace(Name=name, DefaultItemType=kind, Items=items if isinstance(items, Many) else Many(items), UnReadItemCount=0, Folders=Many(inside))
        self.inbox = Many(Item(self, Subject=f'报告 {n}', SenderName='张三' if n % 2 else '王五', SenderEmailAddress=f'p{n}@example.com', Body=f'第 {n} 份\r\n金额：{n}00',
                               HTMLBody=f'<p>第 {n} 份</p>', UnRead=n > 3, ReceivedTime=datetime(2026, 12, 1) + timedelta(days=n), Attachments=Many([data('报告.csv', b'a,%d' % n)]))
                          for n in range(1, 6))
        self.inbox.append(Item(self, Class=53, Subject='会议'))
        tree = Many([folder('li@example.com', inside=[folder('收件箱', self.inbox, [folder('项目甲', self.inbox[:2])]), folder('日历', kind=1)])])
        space = SimpleNamespace(Folders=tree, GetDefaultFolder=lambda n: folder('', {6: self.inbox, 16: Many(self.saved)}[n]))
        self.starts = []
        self.mail.account = lambda: True
        self.mail.open_outlook = lambda: self.starts.append(1) or SimpleNamespace(GetNamespace=lambda _: space, CreateItem=lambda _: Item(self))

    def test_the_mailbox_is_searched_newest_first(self):
        told = self.do('list')
        self.assertEqual([one.subject for one in self.mail.found], [f'报告 {n}' for n in (5, 4, 3, 2, 1)])
        self.assertIn('| unread |', told)
        self.do('list', unread=True)
        self.assertEqual(len(self.mail.found), 2)
        self.do('list', **{'from': '张三', 'after': '2026-12-04'})
        self.assertEqual([one.subject for one in self.mail.found], ['报告 5', '报告 3'])
        self.do('list', folder='项目甲')
        self.assertEqual(len(self.mail.found), 2)
        self.assertEqual(len(self.starts), 1, 'one Outlook for all steps')
        self.assertNotIn('日历', self.do('look'))
        with self.assertRaisesRegex(OfficeError, '收件箱/项目甲'):
            self.do('list', folder='不存在')

    def test_attachments_with_one_name_and_a_table(self):
        self.do('save', to='桌面\\附件', limit=3, has_attachments=True)
        self.assertEqual(sorted(p.name for p in self.goal.iterdir()), ['报告 (2).csv', '报告 (3).csv', '报告.csv'])
        self.do('table', fields='金额', **{'from': '王五'})
        self.assertEqual([r[-1] for r in self.rows()], ['金额', '400', '200'])

    def test_a_reply_waits_as_a_draft_and_sending_asks_with_everything(self):
        self.do('list')
        told = self.do('reply', mail=1, text='收到 <谢谢>\n下周回复')
        draft = self.saved[0]
        self.assertIn('Draft d1', told)
        self.assertEqual(self.sent, [])
        self.assertIn('<body lang=ZH><div>收到 &lt;谢谢&gt;<br>下周回复</div><br><p>第 5 份</p>', draft.HTMLBody)
        self.do('edit', draft='d1', cc='boss@example.com')
        self.assertEqual(self.asked, [])
        self.do('send', draft='d1')
        (reason, detail), = self.asked
        self.assertEqual(reason, 'mail')
        for part in ('p5@example.com', 'boss@example.com', '报告 5'):
            self.assertIn(part, detail)
        self.assertEqual(self.sent, [draft])
        with self.assertRaises(OfficeError):
            self.do('send', draft='d1')

    def test_no_means_not_sent(self):
        def no(*_):
            raise com.Declined('mail')
        self.mail.permit = no
        self.do('new', to='a@example.com', subject='你好', text='内容')
        with self.assertRaises(com.Declined):
            self.do('send')
        self.assertEqual(self.sent, [])

    def test_an_unknown_recipient_or_a_changed_draft_is_not_sent(self):
        self.do('new', to='老王', subject='你好', text='内容')
        with self.assertRaisesRegex(OfficeError, '老王'):
            self.do('send')
        self.do('edit', draft='d1', to='wang@example.com')
        self.mail.permit = lambda *_: setattr(self.saved[0], 'To', 'other@example.com')
        with self.assertRaisesRegex(OfficeError, 'changed while'):
            self.do('send')
        self.assertEqual(self.sent, [])


class WiringTests(unittest.TestCase):
    def test_requests_about_mail_get_the_manual(self):
        for request in ('把收件箱里的附件存下来', '回复张三的邮件', 'reply to the last email', '返信の下書き'):
            self.assertIn('mail', work.subjects(request), request)
        self.assertNotIn('mail', work.subjects('整理桌面'))
        self.assertEqual(work.subjects('把这个回一下', work.MAIL_WINDOW), ['mail'])
        self.assertIn('asks every time', work.manual('outlook'))

    def test_a_value_behind_its_name(self):
        for text, wanted in (('订单号：A-1027', 'A-1027'), ('订单 号: A-1', 'A-1'), ('订单号 77，谢谢', '77'), ('您的订单号为 X9。', 'X9'), ('没有', '')):
            self.assertEqual(mail.value_of('订单号', text), wanted)


del Base
if __name__ == '__main__':
    unittest.main()
