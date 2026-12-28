"""Stand-in for targets.Screen: controls and windows without Windows."""
from targets import Control

BUTTON = 50000


class FakeScreen:
    """Without controls every point is a button called `everywhere`; otherwise controls are 20 px squares."""

    def __init__(self, controls=(), *, everywhere='确定', windows=((1, '窗口'),), keypad=False, root=0):
        self.items, self.everywhere = list(controls), everywhere
        self.open, self.keypad, self.root, self.selected, self.said = list(windows), keypad, root, False, []
        self.field, self.boxes, self.dialog, self.password, self.files, self.position = (None, None, None, False, False,
                None)
        self.web = False
        self.taskbar, self.pressed = False, []

    def at(self, x, y):
        if not self.items:
            return Control(self.everywhere, '', BUTTON, x, y)
        return next((Control(i.name, i.ident, i.kind, x, y)
                     for i in self.items if abs(i.x - x) <= 10 and abs(i.y - y) <= 10),
                    Control(x=x, y=y))

    def root_at(self, x, y): return self.open[0][0]
    def is_taskbar(self, root): return self.taskbar
    def press_taskbar(self, control, apps=None):
        self.pressed.append(control.name)
        return f'brought "{control.name}" to the front'
    def controls(self, root): return list(self.items)
    def pieces(self, root): return list(self.items)
    def page_fields(self, root): return list(self.items), []
    def reveal(self, root, name): return False
    def focus_text(self, root): pass
    def select_all(self, root): return None
    def layout(self): return list(self.boxes or [])
    def blocked(self, root): return self.dialog
    def is_password(self): return self.password
    def is_files(self, root): return self.files
    def is_web(self, root): return self.web
    def in_field(self, root): return self.field is not None and self.field[0] == root
    def slider_value(self, x, y): return None
    def scroll_state(self, x, y): return self.position
    def texts(self, root): return self.said
    def windows(self): return self.open
    arranged, places = (), {}
    def arrange(self, action, name):
        self.arranged = (*self.arranged, (action, name))
        if name == '没有':
            raise ValueError('no window is called "没有"')
        return f'"{name}" is minimized now'
    def look_up(self, text, at): return self.places.get(text, (None, 0))
    def keyboard(self): return self.root
    def front(self): return self.open[0][0] if self.open else 0
    def visible(self): return [title for _, title in self.open]
    def work_in(self, root): self.root = root
    def field_selected(self, root): return self.selected
    def field_text(self): return None
    def needs_controls(self, root): return self.keypad


def keypad():
    """A calculator with localized names, laid out like the real one (points as on a 1000 px wide screen)."""
    rows = (('num7Button', '7'), ('num8Button', '8'), ('num9Button', '9'), ('multiplyButton', '乗算')), \
           (('num4Button', '4'), ('num5Button', '5'), ('num6Button', '6'), ('minusButton', 'マイナス')), \
           (('num1Button', '1'), ('num2Button', '2'), ('num3Button', '3'), ('plusButton', 'プラス')), \
           (('negateButton', '正負'), ('num0Button', '0'), ('decimalSeparatorButton', '小数点'), ('equalButton', '等号'))
    return [Control(name, ident, BUTTON, 100 + 40 * c, 100 + 40 * r) for r, row in enumerate(rows)
            for c, (ident, name) in enumerate(row)]
