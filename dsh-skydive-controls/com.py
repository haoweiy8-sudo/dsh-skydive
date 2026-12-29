"""The bridge to Excel, Word and PowerPoint: their own automation interface, on one thread that belongs to it."""
import ctypes
from ctypes import wintypes
import queue
import re
import threading
import time
import weakref

BUSY = {-2147418111, -2147417846, -2146777998}  # call rejected, retry later, "Excel is editing a cell"
STOP = None  # set by the running task: tells whether the user has stopped it
PIDS = None  # tests set this to the processes they have started; then nothing else is touched


class GivenUp(BaseException):
    """Ends a step that took too long, as soon as the program answers it. It must not write into what the next step works on."""


class OfficeError(ValueError):
    """What went wrong, in words for the model."""


class Declined(Exception):
    """The user said no to a step."""


def rgb(colour):
    """'#257de0' or a few names -> the number Office wants."""
    names = {'red': '#d13438', 'green': '#008a17', 'blue': '#257de0', 'yellow': '#ffe699', 'orange': '#f47230',
             'white': '#ffffff', 'black': '#191919', 'gray': '#8a8a8a', 'grey': '#8a8a8a',
             'purple': '#6a4ce2', 'pink': '#ee7fac', '红': '#d13438', '红色': '#d13438', '绿': '#008a17', '绿色': '#008a17',
             '蓝': '#257de0', '蓝色': '#257de0', '黄': '#ffe699', '黄色': '#ffe699',
             '橙': '#f47230', '橙色': '#f47230', '白': '#ffffff', '白色': '#ffffff', '黑': '#191919', '黑色': '#191919',
             '灰': '#8a8a8a', '灰色': '#8a8a8a', '紫': '#6a4ce2', '紫色': '#6a4ce2'}
    text = names.get(str(colour).strip().lower(), str(colour).strip())
    if not re.fullmatch(r'#?[0-9a-fA-F]{6}', text):
        raise OfficeError(f'"{colour}" is no colour. Use #rrggbb')
    text = text.lstrip('#')
    return int(text[4:6] + text[2:4] + text[:2], 16)


def tint(colour, share=.85):
    """The colour mixed with white."""
    parts = [int(colour[i:i + 2], 16) for i in (1, 3, 5)]
    return '#' + ''.join(f'{round(p + (255 - p) * share):02x}' for p in parts)


def grid(rows):
    """A two-dimensional array for Range.Value2 or Range.Formula. comtypes itself only makes one-dimensional ones."""
    from comtypes import _safearray
    from comtypes.automation import VARIANT, VT_ARRAY, VT_VARIANT
    high, wide = len(rows), len(rows[0])
    auto = ctypes.windll.oleaut32
    make = auto.SafeArrayCreate
    make.restype = ctypes.c_void_p
    bounds = (_safearray.SAFEARRAYBOUND * 2)(_safearray.SAFEARRAYBOUND(high, 1), _safearray.SAFEARRAYBOUND(wide, 1))
    array = make(VT_VARIANT, 2, bounds)
    if not array:
        raise MemoryError('SafeArrayCreate')
    holder = VARIANT()  # owns the array from here on and frees it
    holder.vt = VT_ARRAY | VT_VARIANT
    ctypes.c_void_p.from_address(ctypes.addressof(holder) + 8).value = array
    data = ctypes.c_void_p()
    if auto.SafeArrayAccessData(ctypes.c_void_p(array), ctypes.byref(data)):
        raise MemoryError('SafeArrayAccessData')
    try:
        cells = ctypes.cast(data, ctypes.POINTER(VARIANT))
        for r, row in enumerate(rows):
            for c, value in enumerate(row):
                if value is not None:
                    cells[c * high + r].value = value
    finally:
        auto.SafeArrayUnaccessData(ctypes.c_void_p(array))
    return holder


def wrap(pointer):
    from comtypes.client.dynamic import Dispatch
    return Dispatch(pointer)


def speak_english():
    """Formats and formulas are written the American way on every PC, whatever the region settings are: without this,
    'General' or '[Red]' is refused on a Chinese or Japanese Windows."""
    from comtypes.automation import IDispatch
    if getattr(IDispatch._invoke, 'english', False):
        return
    plain = IDispatch._invoke

    def invoke(self, memid, invkind, lcid, *args):
        return plain(self, memid, invkind, lcid or 0x409, *args)
    invoke.english = True
    IDispatch._invoke = invoke


def check():
    """Called between the parts of a long step: ends it when the user has stopped the task, or when nobody waits for it any more."""
    if threading.current_thread() in WORKER.given_up:
        raise GivenUp
    if STOP is not None and STOP():
        raise Declined('stopped')


def create(name):
    from comtypes.client import CreateObject
    if PIDS is None:
        return CreateObject(name, dynamic=True)
    kind = {'Excel': 'XLMAIN', 'Word': 'OpusApp', 'PowerPoint': 'PPTFrameClass'}[name.partition('.')[0]]
    before = {pid_of(h) for h in windows(None, True) if class_of(h) == kind}
    app = CreateObject(name, dynamic=True)
    if kind == 'PPTFrameClass':
        app.Visible = True  # it has no window before
    for _ in range(50):
        fresh = {pid_of(h) for h in windows(None, True) if class_of(h) == kind} - before
        if fresh or before & PIDS:
            PIDS.update(fresh)
            return app
        time.sleep(.1)
    raise OfficeError('This program was open before the test')

def pid_of(hwnd):
    pid = wintypes.DWORD()
    ctypes.windll.user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
    return pid.value


def class_of(hwnd):
    name = ctypes.create_unicode_buffer(64)
    ctypes.windll.user32.GetClassNameW(wintypes.HWND(hwnd), name, 64)
    return name.value


def windows(kind, hidden=False):
    """Visible top-level windows of a class, the frontmost first. None gives those of all programs."""
    out, user32 = [], ctypes.windll.user32
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def each(hwnd, _):
        if ((hidden or user32.IsWindowVisible(wintypes.HWND(hwnd))) and (kind is None or class_of(hwnd) == kind)
                and (PIDS is None or kind is None or pid_of(hwnd) in PIDS)):
            out.append(hwnd)
        return True
    user32.EnumWindows(proc(each), 0)
    return out


def object_in(window, kind):
    """The automation object behind the document area of a window: Window of Excel, Word or PowerPoint, or None."""
    from comtypes.automation import IDispatch
    found, user32 = [], ctypes.windll.user32
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def each(hwnd, _):
        if class_of(hwnd) == kind:
            found.append(hwnd)
        return not found
    user32.EnumChildWindows(wintypes.HWND(window), proc(each), 0)
    if not found:
        return None
    pointer = ctypes.POINTER(IDispatch)()
    code = ctypes.oledll.oleacc.AccessibleObjectFromWindow
    try:
        code(wintypes.HWND(found[0]), ctypes.c_ulong(0xFFFFFFF0), ctypes.byref(IDispatch._iid_), ctypes.byref(pointer))
    except OSError:
        return None
    return wrap(pointer) if pointer else None


def explain(error):
    """A COM error as one sentence."""
    code = getattr(error, 'hresult', 0)
    if code in BUSY:
        return ('Office is busy: a cell is being edited or a dialog is open there. Finish that first, for example with `press enter into "window title"` '
                'or by answering the dialog')
    if code in (-2147023174, -2147023170, -2147417848):
        return 'The program was closed meanwhile. Look at the screen, then start again'
    details = getattr(error, 'details', None) or ()
    told = (next((str(d) for d in details[:2] if isinstance(d, str) and d.strip()), '')
            or str(getattr(error, 'text', '') or error))
    return 'Office refused this: ' + re.sub(r'\s+', ' ', told)[:300]


def step_of(owner, args, aliases):
    """The name of the step in ``args`` and the method ``op_<name>`` of ``owner`` that carries it out. An option that the
    step does not know is refused."""
    name = str(args.get('op') or args.get('action') or args.get('do') or '').strip().lower()
    name = aliases.get(name, name)
    step = getattr(owner, 'op_' + name, None)
    if step is None:
        known = sorted(k[3:] for k in dir(owner) if k.startswith('op_'))
        raise OfficeError(f'Unknown step "{name}". Steps: ' + ', '.join(known))
    import options  # it needs OfficeError from here
    options.check(type(owner).__name__.lower(), name, args)
    return name, step


def _filter():
    """While a program is busy for a moment, wait and try again instead of failing at once."""
    from comtypes import COMMETHOD, COMObject, GUID, IUnknown

    class IMessageFilter(IUnknown):
        _iid_ = GUID('{00000016-0000-0000-C000-000000000046}')
        _methods_ = [COMMETHOD([], ctypes.c_ulong, 'HandleInComingCall', (['in'], ctypes.c_ulong, 'a'),
                               (['in'], ctypes.c_void_p, 'b'), (['in'], ctypes.c_ulong, 'c'),
                               (['in'], ctypes.c_void_p, 'd')),
                     COMMETHOD([], ctypes.c_ulong, 'RetryRejectedCall', (['in'], ctypes.c_void_p, 'a'),
                               (['in'], ctypes.c_ulong, 'b'), (['in'], ctypes.c_ulong, 'c')),
                     COMMETHOD([], ctypes.c_ulong, 'MessagePending', (['in'], ctypes.c_void_p, 'a'),
                               (['in'], ctypes.c_ulong, 'b'), (['in'], ctypes.c_ulong, 'c'))]

    class Patient(COMObject):
        _com_interfaces_ = [IMessageFilter]

        def HandleInComingCall(self, this, *rest): return 0
        def RetryRejectedCall(self, this, task, elapsed, kind): return 150 if kind in (1,
                2) and elapsed < 8000 else 0xFFFFFFFF
        def MessagePending(self, this, *rest): return 2
    patient = Patient()
    held = patient.QueryInterface(IMessageFilter)
    ctypes.windll.ole32.CoRegisterMessageFilter(held, None)
    return patient, held


class Worker:
    """One thread for all automation. When a program hangs, the thread is given up and the next job gets a new one."""

    def __init__(self):
        self._jobs, self._thread = None, None
        self._lock = threading.Lock()
        self.waiting = 0.0  # seconds spent on questions to the user; they do not count
        self.given_up = weakref.WeakSet()  # threads whose step ran out of time

    def _serve(self, jobs):
        ctypes.windll.ole32.CoInitializeEx(None, 2)
        keep = None
        try:
            speak_english()
            keep = _filter()
        except Exception:
            pass  # without it a busy program answers with an error at once, which is reported as such
        while True:
            job = jobs.get()
            if job is None:
                break
            work, box, done = job
            try:
                box.append((True, work()))
            except BaseException as error:
                box.append((False, error))
            done.set()
            del job, work, box, done
        del keep

    def run(self, work, limit=180.0, alive=lambda: None):
        """Do `work` there and wait. `alive` is called meanwhile and may raise to give up waiting."""
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._jobs = queue.SimpleQueue()
                self._thread = threading.Thread(target=self._serve, args=(self._jobs,), daemon=True,
                                                name='skydive-office')
                self._thread.start()
            jobs, box, done = self._jobs, [], threading.Event()
            jobs.put((work, box, done))
        until, self.waiting = time.monotonic() + limit, 0.0
        while not done.wait(.1):
            alive()
            if time.monotonic() > until + self.waiting:
                with self._lock:
                    if self._jobs is jobs and not done.is_set():
                        self.given_up.add(self._thread)  # for parts that catch every error, `check` says it again
                        ctypes.pythonapi.PyThreadState_SetAsyncExc(ctypes.c_ulong(self._thread.ident), ctypes.py_object(GivenUp))
                        jobs.put(None)
                        self._jobs = self._thread = None
                raise OfficeError(f'No answer from the program for {limit:.0f} s, so this step was ended; it may have done a part of its work. A dialog may be open there: look at the screen')
        good, result = box[0]
        if good:
            return result
        raise result


WORKER = Worker()
