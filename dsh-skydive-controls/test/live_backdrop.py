"""Neutral full-screen backdrop for the live voice test.

Hides the user's own windows from the agent's screen stream (privacy, and so the agent cannot
mistake the user's apps for the test targets). Never takes focus (WS_EX_NOACTIVATE), and closes
itself after argv[1] seconds (default 900) even if the orchestrator dies.
"""
import ctypes
import sys
import tkinter as tk

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass

LIFETIME_S = int(sys.argv[1]) if len(sys.argv) > 1 else 900

root = tk.Tk()
root.title("MiniSkydive-test-backdrop")
root.overrideredirect(True)
w, h = root.winfo_screenwidth(), root.winfo_screenheight()
root.geometry(f"{w}x{h}+0+0")
root.configure(bg="#2b2f36")
root.attributes("-topmost", True)
tk.Label(
    root,
    text="DSH Skydive 自动测试进行中\n（只操作本机模拟页面，结束后自动关闭）",
    fg="#8d96a3",
    bg="#2b2f36",
    font=("Microsoft YaHei UI", 18),
).place(relx=0.5, rely=0.74, anchor="center")
root.update_idletasks()

user32 = ctypes.windll.user32
hwnd = user32.GetParent(root.winfo_id()) or root.winfo_id()
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE = 0x00000080, 0x08000000
user32.SetWindowLongW(hwnd, GWL_EXSTYLE, user32.GetWindowLongW(hwnd, GWL_EXSTYLE) | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)
print(f"backdrop hwnd={hwnd} size={w}x{h}", flush=True)
root.after(LIFETIME_S * 1000, root.destroy)
root.mainloop()
