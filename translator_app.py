"""드래그 번역기 - 선택한 글을 단축키 한 번으로 번역해 마우스 옆에 띄워 줍니다.

동작 순서:
  1. 다른 프로그램에서 글을 드래그(선택)합니다.
  2. 단축키(기본: Ctrl+Alt+T)를 누릅니다.
  3. 앱이 선택 영역을 복사(Ctrl+C)해 번역하고, 마우스 옆 작은 창에 결과를 보여 줍니다.
     (원래 클립보드 내용은 번역 후 복원됩니다.)
"""

import json
import os
import platform
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

import pyperclip
from deep_translator import GoogleTranslator
from pynput import keyboard

APP_NAME = "드래그 번역기"
IS_MAC = platform.system() == "Darwin"

LANGUAGES = {
    "자동 감지": "auto",
    "한국어": "ko",
    "영어": "en",
    "일본어": "ja",
    "중국어(간체)": "zh-CN",
    "중국어(번체)": "zh-TW",
    "프랑스어": "fr",
    "독일어": "de",
    "스페인어": "es",
    "이탈리아어": "it",
    "포르투갈어": "pt",
    "러시아어": "ru",
    "베트남어": "vi",
    "태국어": "th",
    "인도네시아어": "id",
    "아랍어": "ar",
    "힌디어": "hi",
    "튀르키예어": "tr",
    "네덜란드어": "nl",
    "폴란드어": "pl",
}
TARGET_LANGUAGES = {k: v for k, v in LANGUAGES.items() if v != "auto"}
CODE_TO_NAME = {v: k for k, v in LANGUAGES.items()}

DEFAULT_SETTINGS = {
    "source": "auto",
    "target": "ko",
    "fallback": "en",          # 선택한 글이 이미 대상 언어일 때 번역할 언어
    "hotkey": "<cmd>+<alt>+t" if IS_MAC else "<ctrl>+<alt>+t",
    "font_size": 11,
    "popup_width": 380,
}


def settings_path() -> str:
    base = os.path.join(os.path.expanduser("~"), ".drag_translator")
    os.makedirs(base, exist_ok=True)
    return os.path.join(base, "settings.json")


def load_settings() -> dict:
    data = dict(DEFAULT_SETTINGS)
    try:
        with open(settings_path(), encoding="utf-8") as f:
            data.update(json.load(f))
    except (OSError, ValueError):
        pass
    return data


def save_settings(data: dict) -> None:
    with open(settings_path(), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


# --------------------------------------------------------------------------- #
# 번역
# --------------------------------------------------------------------------- #
def _norm(s: str) -> str:
    return " ".join(s.split()).casefold()


def translate(text: str, source: str, target: str, fallback: str) -> tuple[str, str]:
    """(번역 결과, 실제 대상 언어 코드)를 돌려줍니다."""
    result = GoogleTranslator(source=source, target=target).translate(text) or ""
    # 이미 대상 언어로 된 글이면 결과가 원문과 같으므로 보조 언어로 다시 번역합니다.
    if fallback and fallback != target and _norm(result) == _norm(text):
        result = GoogleTranslator(source="auto", target=fallback).translate(text) or ""
        return result, fallback
    return result, target


# --------------------------------------------------------------------------- #
# 전역 단축키 + 선택 영역 복사
# --------------------------------------------------------------------------- #
MODIFIERS = {
    keyboard.Key.ctrl, keyboard.Key.ctrl_l, keyboard.Key.ctrl_r,
    keyboard.Key.alt, keyboard.Key.alt_l, keyboard.Key.alt_r, keyboard.Key.alt_gr,
    keyboard.Key.shift, keyboard.Key.shift_l, keyboard.Key.shift_r,
    keyboard.Key.cmd, keyboard.Key.cmd_l, keyboard.Key.cmd_r,
}


class HotkeyService:
    def __init__(self, on_trigger):
        self.on_trigger = on_trigger
        self.listener = None
        self.hotkey = None
        self.pressed_mods: set = set()
        self.paused = False
        self.controller = keyboard.Controller()

    def start(self, combo: str) -> None:
        self.stop()
        self.hotkey = keyboard.HotKey(keyboard.HotKey.parse(combo), self._fire)
        self.listener = keyboard.Listener(on_press=self._press, on_release=self._release)
        self.listener.daemon = True
        self.listener.start()

    def stop(self) -> None:
        if self.listener:
            self.listener.stop()
            self.listener = None

    def _canonical(self, key):
        # Windows에서는 Ctrl을 누른 채 문자키를 누르면 제어 문자('\x14' 등)가 들어오므로
        # 가상 키 코드로 실제 문자를 복원합니다.
        if isinstance(key, keyboard.KeyCode):
            vk = getattr(key, "vk", None)
            if vk is not None and (0x41 <= vk <= 0x5A or 0x30 <= vk <= 0x39) and (
                key.char is None or not key.char.isprintable()
            ):
                return keyboard.KeyCode.from_char(chr(vk).lower())
        return self.listener.canonical(key)

    def _press(self, key):
        if key in MODIFIERS:
            self.pressed_mods.add(key)
        if not self.paused and self.listener:
            self.hotkey.press(self._canonical(key))

    def _release(self, key):
        self.pressed_mods.discard(key)
        if self.listener:
            self.hotkey.release(self._canonical(key))

    def _fire(self):
        threading.Thread(target=self._grab_selection, daemon=True).start()

    def _grab_selection(self):
        # 단축키의 수정 키(Ctrl/Alt 등)를 뗄 때까지 잠시 기다려야 Ctrl+C가 정확히 전달됩니다.
        deadline = time.time() + 1.0
        while self.pressed_mods and time.time() < deadline:
            time.sleep(0.02)
        time.sleep(0.05)

        try:
            old = pyperclip.paste()
        except Exception:
            old = None
        marker = f"__drag_translator_{time.time()}__"
        try:
            pyperclip.copy(marker)
        except Exception:
            pass

        mod = keyboard.Key.cmd if IS_MAC else keyboard.Key.ctrl
        self.paused = True
        try:
            with self.controller.pressed(mod):
                self.controller.press("c")
                self.controller.release("c")
        finally:
            self.paused = False

        text = ""
        deadline = time.time() + 0.8
        while time.time() < deadline:
            time.sleep(0.03)
            try:
                cur = pyperclip.paste()
            except Exception:
                continue
            if cur != marker:
                text = cur
                break

        if old is not None:
            try:
                pyperclip.copy(old)
            except Exception:
                pass
        self.on_trigger(text.strip())


# --------------------------------------------------------------------------- #
# 마우스 옆 번역 창
# --------------------------------------------------------------------------- #
class Popup:
    BG = "#ffffff"
    FG = "#1f2328"
    SUB = "#6b7280"
    BORDER = "#d0d7de"
    ACCENT = "#2563eb"

    def __init__(self, root: tk.Tk, settings: dict):
        self.root = root
        self.settings = settings
        self.win = None
        self.result = ""

    def show(self, x: int, y: int, original: str):
        self.close()
        w = tk.Toplevel(self.root)
        self.win = w
        w.overrideredirect(True)
        w.attributes("-topmost", True)
        w.configure(bg=self.BORDER)

        width = int(self.settings["popup_width"])
        fs = int(self.settings["font_size"])
        inner = tk.Frame(w, bg=self.BG, padx=12, pady=10)
        inner.pack(fill="both", expand=True, padx=1, pady=1)

        top = tk.Frame(inner, bg=self.BG)
        top.pack(fill="x")
        self.header = tk.Label(top, text="번역 중…", bg=self.BG, fg=self.SUB,
                               font=("", fs - 2))
        self.header.pack(side="left")
        close = tk.Label(top, text="✕", bg=self.BG, fg=self.SUB, cursor="hand2",
                         font=("", fs - 1))
        close.pack(side="right")
        close.bind("<Button-1>", lambda e: self.close())
        self.copy_btn = tk.Label(top, text="복사", bg=self.BG, fg=self.ACCENT,
                                 cursor="hand2", font=("", fs - 2))
        self.copy_btn.pack(side="right", padx=(0, 10))
        self.copy_btn.bind("<Button-1>", lambda e: self._copy())

        preview = original if len(original) <= 120 else original[:117] + "…"
        tk.Label(inner, text=preview, bg=self.BG, fg=self.SUB, justify="left",
                 anchor="w", wraplength=width - 24, font=("", fs - 2)).pack(
            fill="x", pady=(6, 4))
        tk.Frame(inner, bg=self.BORDER, height=1).pack(fill="x", pady=(0, 6))

        self.body = tk.Text(inner, bg=self.BG, fg=self.FG, relief="flat", wrap="word",
                            font=("", fs), width=1, height=1, borderwidth=0,
                            highlightthickness=0)
        self.body.pack(fill="both", expand=True)
        self._set_body("…", width)

        w.bind("<Escape>", lambda e: self.close())
        w.bind("<FocusOut>", self._on_focus_out)
        self._place(x, y, width)
        w.after(50, w.focus_force)

    def _set_body(self, text: str, width: int):
        self.body.configure(state="normal")
        self.body.delete("1.0", "end")
        self.body.insert("1.0", text)
        fs = int(self.settings["font_size"])
        chars_per_line = max(10, (width - 24) // max(6, int(fs * 0.95)))
        lines = sum(max(1, -(-len(p) // chars_per_line)) for p in text.split("\n"))
        self.body.configure(height=min(max(lines, 1), 18), state="disabled")
        self.win.update_idletasks()
        self.win.geometry(f"{width}x{self.win.winfo_reqheight()}")

    def _place(self, x: int, y: int, width: int):
        self.win.update_idletasks()
        h = self.win.winfo_reqheight()
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        px, py = x + 16, y + 20
        if px + width > sw:
            px = max(0, x - width - 16)
        if py + h > sh:
            py = max(0, y - h - 20)
        self.win.geometry(f"{width}x{h}+{px}+{py}")
        self._anchor = (x, y)

    def set_result(self, text: str, target_code: str):
        if not self.win:
            return
        self.result = text
        self.header.configure(text=f"→ {CODE_TO_NAME.get(target_code, target_code)}")
        self._set_body(text, int(self.settings["popup_width"]))
        self._place(*self._anchor, int(self.settings["popup_width"]))

    def set_error(self, msg: str):
        if not self.win:
            return
        self.header.configure(text="오류", fg="#dc2626")
        self._set_body(msg, int(self.settings["popup_width"]))

    def _copy(self):
        if self.result:
            pyperclip.copy(self.result)
            self.copy_btn.configure(text="복사됨 ✓")

    def _on_focus_out(self, _e):
        # 팝업 밖을 클릭하면 닫습니다.
        self.root.after(150, self._close_if_unfocused)

    def _close_if_unfocused(self):
        if self.win and self.root.focus_get() is None:
            self.close()

    def close(self):
        if self.win:
            self.win.destroy()
            self.win = None


# --------------------------------------------------------------------------- #
# 설정 창 (메인 창)
# --------------------------------------------------------------------------- #
class App:
    def __init__(self):
        self.settings = load_settings()
        self.root = tk.Tk()
        self.root.title(APP_NAME)
        self.root.resizable(False, False)
        self.events: queue.Queue = queue.Queue()
        self.popup = Popup(self.root, self.settings)
        self.request_id = 0
        self.hotkeys = HotkeyService(lambda text: self.events.put(("selected", text)))
        self._build_ui()
        self._apply_hotkey(self.settings["hotkey"], save=False)
        self.root.after(30, self._poll)
        self.root.protocol("WM_DELETE_WINDOW", self._quit)

    # UI ------------------------------------------------------------------- #
    def _build_ui(self):
        f = ttk.Frame(self.root, padding=16)
        f.pack(fill="both", expand=True)

        ttk.Label(f, text=APP_NAME, font=("", 14, "bold")).grid(
            row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(f, text="글을 드래그한 뒤 단축키를 누르면 마우스 옆에 번역이 나타납니다.",
                  foreground="#6b7280").grid(row=1, column=0, columnspan=3, sticky="w",
                                             pady=(2, 12))

        self.src_var = tk.StringVar(value=CODE_TO_NAME[self.settings["source"]])
        self.tgt_var = tk.StringVar(value=CODE_TO_NAME[self.settings["target"]])
        self.fb_var = tk.StringVar(value=CODE_TO_NAME.get(self.settings["fallback"], "영어"))

        rows = [
            ("원문 언어", self.src_var, list(LANGUAGES)),
            ("번역할 언어", self.tgt_var, list(TARGET_LANGUAGES)),
            ("보조 언어", self.fb_var, list(TARGET_LANGUAGES)),
        ]
        for i, (label, var, values) in enumerate(rows, start=2):
            ttk.Label(f, text=label).grid(row=i, column=0, sticky="w", pady=4)
            cb = ttk.Combobox(f, textvariable=var, values=values, state="readonly",
                              width=18)
            cb.grid(row=i, column=1, sticky="w", pady=4)
            cb.bind("<<ComboboxSelected>>", lambda e: self._save_langs())
        ttk.Button(f, text="⇄", width=3, command=self._swap).grid(row=2, column=2,
                                                                  rowspan=2, padx=6)
        ttk.Label(f, text="※ 선택한 글이 이미 '번역할 언어'이면 보조 언어로 번역합니다.",
                  foreground="#6b7280", font=("", 9)).grid(row=5, column=0, columnspan=3,
                                                          sticky="w")

        ttk.Separator(f).grid(row=6, column=0, columnspan=3, sticky="ew", pady=12)

        ttk.Label(f, text="단축키").grid(row=7, column=0, sticky="w")
        self.hk_var = tk.StringVar(value=self._pretty(self.settings["hotkey"]))
        self.hk_label = ttk.Label(f, textvariable=self.hk_var, font=("", 11, "bold"))
        self.hk_label.grid(row=7, column=1, sticky="w")
        self.rec_btn = ttk.Button(f, text="변경", command=self._record_hotkey)
        self.rec_btn.grid(row=7, column=2, sticky="e")

        ttk.Label(f, text="글자 크기").grid(row=8, column=0, sticky="w", pady=(8, 0))
        self.fs_var = tk.IntVar(value=self.settings["font_size"])
        ttk.Spinbox(f, from_=8, to=24, textvariable=self.fs_var, width=6,
                    command=self._save_misc).grid(row=8, column=1, sticky="w", pady=(8, 0))
        ttk.Label(f, text="창 너비").grid(row=9, column=0, sticky="w", pady=4)
        self.pw_var = tk.IntVar(value=self.settings["popup_width"])
        ttk.Spinbox(f, from_=240, to=800, increment=20, textvariable=self.pw_var,
                    width=6, command=self._save_misc).grid(row=9, column=1, sticky="w")

        self.status = ttk.Label(f, text="대기 중", foreground="#16a34a")
        self.status.grid(row=10, column=0, columnspan=3, sticky="w", pady=(12, 0))
        ttk.Label(f, text="이 창을 최소화해도 계속 동작합니다. 닫으면 종료됩니다.",
                  foreground="#6b7280", font=("", 9)).grid(row=11, column=0, columnspan=3,
                                                          sticky="w")

    @staticmethod
    def _pretty(combo: str) -> str:
        names = {"<ctrl>": "Ctrl", "<alt>": "Alt", "<shift>": "Shift",
                 "<cmd>": "Cmd" if IS_MAC else "Win"}
        parts = [names.get(p, p.strip("<>").upper()) for p in combo.split("+")]
        return " + ".join(parts)

    # 설정 저장 ------------------------------------------------------------- #
    def _save_langs(self):
        self.settings["source"] = LANGUAGES[self.src_var.get()]
        self.settings["target"] = LANGUAGES[self.tgt_var.get()]
        self.settings["fallback"] = LANGUAGES[self.fb_var.get()]
        save_settings(self.settings)

    def _save_misc(self):
        try:
            self.settings["font_size"] = int(self.fs_var.get())
            self.settings["popup_width"] = int(self.pw_var.get())
        except (tk.TclError, ValueError):
            return
        save_settings(self.settings)

    def _swap(self):
        src, tgt = self.src_var.get(), self.tgt_var.get()
        if src == "자동 감지":
            return
        self.src_var.set(tgt)
        self.tgt_var.set(src)
        self._save_langs()

    # 단축키 변경 ----------------------------------------------------------- #
    def _record_hotkey(self):
        self.hotkeys.stop()
        self.hk_var.set("새 단축키를 누르세요… (Esc 취소)")
        self.rec_btn.state(["disabled"])
        self.root.focus_force()
        self.root.bind("<KeyPress>", self._on_record_key)

    def _on_record_key(self, e):
        if e.keysym == "Escape":
            self._finish_record(self.settings["hotkey"])
            return
        if e.keysym in ("Control_L", "Control_R", "Alt_L", "Alt_R", "Shift_L", "Shift_R",
                        "Meta_L", "Meta_R", "Super_L", "Super_R", "Win_L", "Win_R",
                        "Command"):
            return
        mods = []
        if e.state & 0x4:
            mods.append("<ctrl>")
        if IS_MAC:
            if e.state & 0x8:
                mods.append("<cmd>")
            if e.state & 0x10:
                mods.append("<alt>")
        else:
            if e.state & 0x20000 or e.state & 0x8:
                mods.append("<alt>")
        if e.state & 0x1:
            mods.append("<shift>")
        if not mods:
            self.hk_var.set("Ctrl/Alt 등과 함께 눌러 주세요… (Esc 취소)")
            return
        key = e.keysym.lower()
        if len(key) != 1:
            key = f"<{key}>" if key.startswith("f") and key[1:].isdigit() else None
        if not key:
            return
        self._finish_record("+".join(mods + [key]))

    def _finish_record(self, combo: str):
        self.root.unbind("<KeyPress>")
        self.rec_btn.state(["!disabled"])
        self._apply_hotkey(combo, save=True)

    def _apply_hotkey(self, combo: str, save: bool):
        try:
            self.hotkeys.start(combo)
        except Exception as ex:  # 잘못된 조합이면 기본값으로 되돌립니다.
            messagebox.showerror(APP_NAME, f"단축키를 등록하지 못했습니다: {ex}")
            combo = DEFAULT_SETTINGS["hotkey"]
            self.hotkeys.start(combo)
        self.settings["hotkey"] = combo
        self.hk_var.set(self._pretty(combo))
        if save:
            save_settings(self.settings)

    # 이벤트 처리 ----------------------------------------------------------- #
    def _poll(self):
        try:
            while True:
                kind, *data = self.events.get_nowait()
                if kind == "selected":
                    self._on_selected(data[0])
                elif kind == "done" and data[0] == self.request_id:
                    self.popup.set_result(data[1], data[2])
                    self.status.configure(text="대기 중", foreground="#16a34a")
                elif kind == "error" and data[0] == self.request_id:
                    self.popup.set_error(data[1])
                    self.status.configure(text="번역 실패", foreground="#dc2626")
        except queue.Empty:
            pass
        self.root.after(30, self._poll)

    def _on_selected(self, text: str):
        x, y = self.root.winfo_pointerxy()
        if not text:
            self.popup.show(x, y, "")
            self.popup.set_error("선택된 글을 찾지 못했습니다. 글을 드래그한 뒤 다시 눌러 주세요.")
            return
        text = text[:5000]  # 번역 서비스 한도
        self.request_id += 1
        rid = self.request_id
        self.popup.show(x, y, text)
        self.status.configure(text="번역 중…", foreground="#2563eb")
        s = dict(self.settings)

        def work():
            try:
                result, tgt = translate(text, s["source"], s["target"], s["fallback"])
                self.events.put(("done", rid, result, tgt))
            except Exception as ex:
                self.events.put(("error", rid, f"번역 중 오류가 발생했습니다.\n{ex}"))

        threading.Thread(target=work, daemon=True).start()

    def _quit(self):
        self.hotkeys.stop()
        self.root.destroy()

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    if sys.platform == "win32":
        try:  # 고해상도 화면에서 흐릿하게 보이지 않도록 합니다.
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    App().run()
