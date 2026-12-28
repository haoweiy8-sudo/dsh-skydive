import unittest
from dataclasses import replace
from types import SimpleNamespace as NS
from unittest.mock import patch

from handoff import Handoff
from ai_target import (OneShot, Target, WindowsTarget, deliver_external, send_pairs,
                       identify, editor_ok, NativeInput, inspect_editor, chat_button)


CHAT = Target(10, 22, (1, 3), (1, 4), 'chatgpt', 'https://chatgpt.com/c/abc-123', True)
SEND = Handoff('send', 'chatgpt', '你好，世界')


class Editor:
    def __init__(self):
        self.target = CHAT
        self.text = ''
        self.actions = []
        self.write = self.set_text
        self.submit = lambda: self.actions.append('invoke')
        self.button = None

    def snapshot(self): return self.target
    def inspect(self): return self
    def set_text(self, text):
        self.actions.append('set'); self.text = text
    def type_text(self, text, guard):
        guard(); self.actions.append('type'); self.text += text
    def enter(self, guard): guard(); self.actions.append('enter')
    def click(self, button, guard): guard(); self.actions.append('click')


class Routing(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.adapter = Editor()
        self.shot = OneShot(lambda: self.now)

    def grant(self):
        self.shot.begin()
        self.now += 3
        self.assertTrue(self.shot.bind(CHAT))

    def run_request(self, request=SEND, check=lambda: None, target=CHAT):
        return deliver_external(request,target,self.adapter,check,self.shot)

    def test_selection_expiry_and_consumption(self):
        self.shot.begin()
        self.assertFalse(self.shot.bind(CHAT))
        self.assertTrue(self.shot.selecting)
        self.now = 3
        self.assertTrue(self.shot.bind(CHAT))
        self.now = 33
        self.assertFalse(self.shot.active)
        self.adapter.write = None
        self.assertEqual(self.run_request(), 'blocked')
        self.grant()
        self.assertEqual(self.run_request(), 'requested')
        self.assertEqual(self.adapter.actions,['type','invoke'])
        self.adapter.text = ''
        self.assertEqual(self.run_request(), 'blocked')
        self.assertFalse(self.shot.active)

    def test_switch_in_same_window(self):
        for changed in [None, replace(CHAT,page='other'), replace(CHAT,editor=(1,6)),
                        replace(CHAT,document=(2,4)),replace(CHAT,pid=99),replace(CHAT,hwnd=11)]:
            self.grant(); self.adapter.target = changed
            self.assertEqual(self.run_request(), 'blocked')
            self.assertFalse(self.adapter.actions)
            self.assertFalse(self.shot.active)

    def test_target_alias_and_existing_draft(self):
        self.assertEqual(self.run_request(replace(SEND,target='claude')), 'blocked')
        self.adapter.text = ' '
        self.assertEqual(self.run_request(), 'blocked')
        self.assertFalse(self.adapter.actions)

    def test_no_conversation_identity_draft_only(self):
        target = self.adapter.target = replace(CHAT,conversation=False)
        self.grant()
        self.assertEqual(self.run_request(target=target),'blocked')  # mismatched manual selection
        self.assertEqual(self.run_request(target=target),'manual')
        self.assertEqual(self.adapter.actions,['set'])

    def test_background_first(self):
        self.grant()
        self.assertEqual(self.run_request(replace(SEND,target='current')),'requested')
        self.assertEqual(self.adapter.actions,['set','invoke'])
        self.assertFalse(self.shot.active)

    def test_mixed_route(self):
        self.adapter.submit = None
        self.assertEqual(self.run_request(),'manual')
        self.assertEqual(self.adapter.actions,['set'])
        for button, event in [(None,'enter'), (object(),'click')]:
            self.grant(); self.adapter.button = button
            self.adapter.text = ''; self.adapter.actions.clear()
            self.assertEqual(self.run_request(),'requested')
            self.assertEqual(self.adapter.actions,['set',event])

    def test_draft_not_sent_even_with_lease(self):
        self.grant(); self.adapter.write = None
        self.assertEqual(self.run_request(replace(SEND,mode='draft')),'draft')
        self.assertEqual(self.adapter.actions,['type'])

    def test_last_check_rejects_attached_disabled_or_replaced_submit_control(self):
        for route in ('invoke','click','enter'):
            for change in ('blocked','replaced'):
                self.adapter = Editor(); self.grant()
                if route != 'invoke': self.adapter.submit = None
                self.adapter.button = object() if route != 'enter' else None
                reads = 0
                def inspect():
                    nonlocal reads
                    reads += 1
                    if reads >= 3:  # before write, after write, immediately before submission
                        if change == 'blocked': self.adapter.blocked = True
                        else: self.adapter.button = object()
                    return self.adapter
                self.adapter.inspect = inspect
                with self.subTest(route=route, change=change):
                    self.assertNotEqual(self.run_request(),'requested')
                    self.assertEqual(self.adapter.actions,['set'])

    def test_unreleased_input_is_not_downgraded_to_ordinary_partial_result(self):
        self.grant(); self.adapter.write = None
        def broken(_text, _guard):
            send_pairs(['dn','up'],lambda items: 1 if len(items)==2 else 0)
        self.adapter.type_text = broken
        with self.assertRaisesRegex(OSError, 'release'):
            self.run_request()
        self.assertFalse(self.shot.active)

    def test_uncertain_send(self):
        def throw():
            self.adapter.actions.append('invoke'); raise OSError
        self.adapter.submit = throw; self.grant()
        self.assertEqual(self.run_request(),'uncertain')
        self.assertEqual(self.adapter.actions,['set','invoke'])

    def test_failed_or_silent_background_write_never_replayed(self):
        for result in ['partial','failed','silent']:
            def write(_):
                self.adapter.actions.append('set')
                if result == 'failed': raise OSError
                if result == 'partial': self.adapter.text = '你'
            self.adapter.write = write; self.grant(); self.adapter.text = ''; self.adapter.actions.clear()
            self.assertIn(self.run_request(), ('uncertain','partial'))
            self.assertEqual(self.adapter.actions,['set'])

    def test_revoke_during_write_or_navigation_prevents_send(self):
        for cause in ['stop','switch','timeout','edit']:
            def write(text):
                self.adapter.set_text(text)
                if cause == 'stop': self.shot.cancel()
                if cause == 'timeout': self.now += 31
                if cause == 'switch': self.adapter.target = replace(CHAT,page='elsewhere')
                if cause == 'edit': self.adapter.text += '!'
            self.adapter = Editor(); self.adapter.write = write; self.grant()
            self.assertNotEqual(self.run_request(),'requested')
            self.assertEqual(self.adapter.actions,['set'])

    def test_interrupted_real_input_revokes_claim(self):
        self.grant(); self.adapter.write = None
        def type_text(text, guard):
            self.adapter.text = text[:1]; self.shot.cancel(); guard()
        self.adapter.type_text = type_text
        self.assertEqual(self.run_request(),'partial')
        self.assertFalse(self.adapter.actions)


def element(role=50004, name='Message ChatGPT', rid=(1,3), **kwargs):
    props = dict(CurrentControlType=role,CurrentName=name,CurrentAutomationId='',CurrentHelpText='',
                 CurrentIsPassword=False, CurrentIsEnabled=True, CurrentIsOffscreen=False,
                 CurrentHasKeyboardFocus=True,CurrentIsKeyboardFocusable=True,CurrentNativeWindowHandle=0,
                 CurrentProcessId=22,GetRuntimeId=lambda:rid)
    return NS(**{**props,**kwargs})


class NativeBoundary(unittest.TestCase):
    def test_browser_url_and_app_identity_must_match(self):
        for host, path, name in [('chatgpt.com','/c/abc-123','chatgpt'),('claude.ai','/chat/abcdef','claude'),
                                 ('gemini.google.com','/app/ab23','gemini'),
                                 ('chat.deepseek.com','/a/chat/s/1-2','deepseek'),
                                 ('copilot.microsoft.com','/chats/abc','copilot')]:
            self.assertEqual(identify('msedge.exe','https://'+host+path), (name,True))
        for url in ['https://chatgpt.com.evil.test/c/1', 'https://chatgpt.com@evil.test/c/1',
                    'https://chatgpt.com/login', 'https://chatgpt.com/settings', 'http://claude.ai/chat/x',
                    'https://chatgpt.com:9090/c/1', 'https://chatgpt.com/c/abc#settings', 'file:///chatgpt.com/c/abc',
                    '']:
            self.assertIsNone(identify('chrome.exe',url))
        self.assertIsNone(identify('powershell.exe',CHAT.page))
        self.assertIsNone(identify('claude.exe',CHAT.page))
        self.assertEqual(identify('ChatGPT.exe',''), ('chatgpt', False))
        self.assertEqual(identify('chrome.exe','https://chatgpt.com/'), ('chatgpt',False))

    def test_address_password_dialog_and_search_never_become_editor(self):
        self.assertTrue(editor_ok(element(), 'chatgpt'))
        for overrides in [dict(name='Address and search bar'),dict(name='Search chats'),dict(name='Password'),
                          dict(CurrentIsPassword=True),dict(CurrentIsOffscreen=True),
                          dict(CurrentHasKeyboardFocus=False),
                          dict(name='Terminal'),dict(name='Allow access'),dict(role=50000),dict(name='Message Claude')]:
            self.assertFalse(editor_ok(element(**overrides),'chatgpt'))
        self.assertFalse(chat_button(element(50000,'Approve and send')))
        self.assertTrue(chat_button(element(50000,'发送消息')))

    def test_brand_name_or_non_composer_is_not_an_editor(self):
        for name in ['ChatGPT', 'Edit ChatGPT nickname', 'Message subject', 'Rename message']:
            self.assertFalse(editor_ok(element(name=name),'chatgpt'), name)
        self.assertTrue(editor_ok(element(name='Ask anything'),'chatgpt'))
        self.assertTrue(editor_ok(element(name='', CurrentAutomationId='prompt-textarea'),'chatgpt'))

    def test_cleanup_retries_only_the_release_and_escalates_if_never_accepted(self):
        for counts, message in [([1,0,1],'partial'),([1,0,0],'release')]:
            sent = []
            def send(items): sent.append(items); return counts.pop(0)
            with self.assertRaisesRegex(OSError, message): send_pairs(['down','up'],send)
            self.assertEqual(sent,[['down','up'],['up'],['up']])

    def test_partial_input_only_releases_unmatched_down(self):
        sent = []
        def send(items): sent.append(items); return 3 if len(items)==4 else len(items)
        with self.assertRaises(OSError): send_pairs(['d1','u1','d2','u2'],send)
        self.assertEqual(sent,[['d1','u1','d2','u2'],['u2']])

    def test_unicode_and_mouse_only_use_verified_events(self):
        from skydive_agent.actions import windows_executor as win
        sent = []
        def send(items): sent.extend(items); return len(items)
        native = NativeInput(send=send, ready=lambda: True)
        native.type_text('字😀',lambda: None)
        self.assertEqual(len(sent),6)
        self.assertEqual(sent[0].u.ki.wScan, ord('字'))
        self.assertTrue(sent[-1].u.ki.dwFlags & win.KEYEVENTF_KEYUP)
        native.enter(lambda: None)
        self.assertEqual(sent[-1].u.ki.wVk,13)
        with patch.object(win,'get_windows_virtual_bounds',return_value=(0,0,100,100)):
            with self.assertRaises(OSError): native.click_at((30,40),lambda: None,lambda: False)
        self.assertFalse(any(i.type==win.INPUT_MOUSE and i.u.mi.dwFlags & win.MOUSEEVENTF_LEFTDOWN for i in sent))

    def test_synthetic_uia_readback_and_invoke(self):
        editor = element(); doc = element(50030,'chat',(1,4)); frame = element(50032,'browser',(1,5),
                CurrentNativeWindowHandle=10)
        group = element(50026,'compose',(1,6)); button = element(50000,'Send message',(1,7))
        val = NS(CurrentValue='',CurrentIsReadOnly=False); val.SetValue = lambda s: setattr(val,'CurrentValue',s)
        invoked = []
        patterns = {(id(editor),10002):val,(id(doc),10002):NS(CurrentValue=CHAT.page),
                    (id(button),10000):NS(Invoke=lambda: invoked.append('sent'))}
        parents = {id(editor):group,id(button):group,id(group):doc,id(doc):frame}
        walker = NS(GetFirstChildElement=lambda node: editor if node is group else None,
                    GetNextSiblingElement=lambda node: button if node is editor else None)
        uia = NS(GetFocusedElement=lambda:editor,ControlViewWalker=walker)
        api = NS(client=lambda:uia,pattern=lambda el,k,_:patterns.get((id(el),k)),parent=lambda u,e:parents.get(id(e)))
        def observe(): return inspect_editor(api,10,22,'chrome.exe')
        self.assertEqual(observe().target,CHAT)
        adapter = WindowsTarget(); adapter.inspect = observe
        self.assertEqual(deliver_external(SEND,CHAT,adapter,lambda:None,OneShot()),'requested')
        self.assertEqual((val.CurrentValue,invoked),(SEND.text,['sent']))
        parents[id(editor)] = frame
        self.assertIsNone(observe())
        parents[id(editor)] = group; group.CurrentName = 'Grant access to ChatGPT'
        self.assertIsNone(observe())
