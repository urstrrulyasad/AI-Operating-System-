"""Universal Wayland/XWayland GUI automation & structured screen reading for Vision OS.

CPU-only, offline-first (< 50 MB RAM, no giant GPU vision-language model required):
1. Screen reading:
   - Primary: AT-SPI2 accessibility tree (GTK, Qt, Electron, Chromium, LibreOffice,
     and Java/IntelliJ via libatk-wrapper-java-jni) — fast, structured widget names & bounds.
   - Fallback: ``grim`` screenshot + ``tesseract-ocr --tsv`` word bounding boxes.
2. Input control (strict ``shell=False`` argv execution):
   - Keyboard: ``wtype`` (native Wayland Unicode + hotkeys), fallback ``ydotool``.
   - Mouse: ``ydotool`` (universal Wayland & XWayland pointer/click/scroll).

Security invariants (ALWAYS enforced in Python outside the LLM):
- Refuses typing/clicking into password fields, lock screens, polkit/pkexec/sudo
  prompts, keyrings, or Vision OS's own approval/security dialogs (no self-approval!).
- Rejects dangerous system hotkeys (Ctrl+Alt+Del, Ctrl+Alt+Backspace, TTY switch).
- Validates coordinates, button names, scroll directions, key chords, and text caps.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

MAX_ELEMENTS = 80
MAX_TYPE_CHARS = 2000
MAX_COORD = 16384
MIN_OCR_CONF = 45.0

_VALID_BUTTONS = {"left": "0xC0", "right": "0xC1", "middle": "0xC2"}
_ALLOWED_MODS = frozenset({"ctrl", "control", "alt", "shift", "super", "meta", "win"})
_ALLOWED_KEYS = frozenset(
    {
        *(chr(c) for c in range(ord("a"), ord("z") + 1)),
        *(str(d) for d in range(10)),
        *(f"f{i}" for i in range(1, 13)),
        "enter",
        "return",
        "escape",
        "esc",
        "tab",
        "space",
        "backspace",
        "delete",
        "home",
        "end",
        "pageup",
        "pagedown",
        "up",
        "down",
        "left",
        "right",
        "minus",
        "equal",
        "plus",
        "slash",
        "comma",
        "period",
        "semicolon",
        "apostrophe",
        "bracketleft",
        "bracketright",
    }
)
_BLOCKED_HOTKEYS = frozenset(
    {
        "ctrl+alt+delete",
        "ctrl+alt+backspace",
        "super+l",
        "ctrl+alt+l",
        *(f"ctrl+alt+f{i}" for i in range(1, 13)),
    }
)
_BLOCKED_WINDOW_PATTERNS = re.compile(
    r"(swaylock|polkit|pkexec|pinentry|gnome-keyring|default\s+keyring|"
    r"choose\s+password|vision\s+approval|confirm\s+action|sudo\s+password|"
    r"unlock\s+keyring|authenticate|authentication\s+required)",
    re.IGNORECASE,
)
_INTERACTIVE_ROLES = frozenset(
    {
        "push button",
        "toggle button",
        "check box",
        "radio button",
        "menu item",
        "check menu item",
        "radio menu item",
        "text",
        "entry",
        "password text",
        "combo box",
        "list item",
        "page tab",
        "link",
        "tree item",
        "table cell",
        "icon",
        "spin button",
        "slider",
    }
)

_WTYPE_MOD_MAP = {
    "ctrl": "ctrl",
    "control": "ctrl",
    "alt": "alt",
    "shift": "shift",
    "super": "logo",
    "meta": "logo",
    "win": "logo",
}
_WTYPE_KEY_MAP = {
    "enter": "Return",
    "return": "Return",
    "escape": "Escape",
    "esc": "Escape",
    "tab": "Tab",
    "space": "space",
    "backspace": "BackSpace",
    "delete": "Delete",
    "home": "Home",
    "end": "End",
    "pageup": "Prior",
    "pagedown": "Next",
    "up": "Up",
    "down": "Down",
    "left": "Left",
    "right": "Right",
    "plus": "plus",
    "minus": "minus",
    "equal": "equal",
    "slash": "slash",
    "comma": "comma",
    "period": "period",
    "semicolon": "semicolon",
    "apostrophe": "apostrophe",
    "bracketleft": "bracketleft",
    "bracketright": "bracketright",
    **{f"f{i}": f"F{i}" for i in range(1, 13)},
}


@dataclass(frozen=True, slots=True)
class UIElement:
    id: int
    role: str
    name: str
    x: int
    y: int
    width: int
    height: int
    source: str  # "atspi" | "ocr"
    focused: bool = False
    is_password: bool = False

    @property
    def center(self) -> tuple[int, int]:
        return (self.x + self.width // 2, self.y + self.height // 2)

    def to_dict(self) -> dict[str, Any]:
        cx, cy = self.center
        data = asdict(self)
        data["cx"] = cx
        data["cy"] = cy
        return data


def is_blocked_window(title: str, app_name: str = "") -> bool:
    """Return True if automating this window could self-approve dialogs or leak passwords."""
    combined = f"{title} {app_name}".strip()
    return bool(combined and _BLOCKED_WINDOW_PATTERNS.search(combined))


def normalize_hotkey(keys: str) -> tuple[list[str], str] | tuple[None, str]:
    """Validate and canonicalize a hotkey chord like ``Ctrl+Shift+P``."""
    if not isinstance(keys, str) or not keys.strip():
        return None, "Empty hotkey."
    raw_parts = [p.strip().lower() for p in keys.split("+") if p.strip()]
    if not raw_parts or len(raw_parts) > 4:
        return None, "Hotkey must contain 1 to 4 '+'-separated keys."
    mods: list[str] = []
    main_key = ""
    for part in raw_parts:
        if part in _ALLOWED_MODS:
            canon = "ctrl" if part == "control" else ("super" if part in {"meta", "win"} else part)
            if canon not in mods:
                mods.append(canon)
        elif part in _ALLOWED_KEYS:
            if main_key:
                return None, "Only one non-modifier key is allowed per hotkey chord."
            main_key = part
        else:
            return None, f"Disallowed or unknown key: '{part}'."
    if not main_key:
        return None, "Hotkey must include a non-modifier key."
    # Normalize ordering for blocklist check.
    ordered_mods = [m for m in ("ctrl", "alt", "shift", "super") if m in mods]
    combo = "+".join([*ordered_mods, main_key])
    if combo in _BLOCKED_HOTKEYS:
        return None, f"Hotkey '{combo}' is blocked for system safety."
    return [*ordered_mods, main_key], ""


def parse_tesseract_tsv(tsv_text: str, *, min_conf: float = MIN_OCR_CONF, max_items: int = MAX_ELEMENTS) -> list[UIElement]:
    """Parse ``tesseract --tsv`` output into clickable word UIElements."""
    lines = tsv_text.splitlines()
    if len(lines) < 2:
        return []
    elements: list[UIElement] = []
    for line in lines[1:]:
        cols = line.split("\t")
        if len(cols) < 12:
            continue
        text = cols[11].strip()
        if not text:
            continue
        try:
            conf = float(cols[10])
            x, y, w, h = int(cols[6]), int(cols[7]), int(cols[8]), int(cols[9])
        except ValueError:
            continue
        if conf < min_conf or w <= 0 or h <= 0:
            continue
        elements.append(
            UIElement(
                id=len(elements) + 1,
                role="ocr_text",
                name=text[:80],
                x=x,
                y=y,
                width=w,
                height=h,
                source="ocr",
            )
        )
        if len(elements) >= max_items:
            break
    return elements


def match_element(elements: list[UIElement], query: str) -> UIElement | None:
    """Find best clickable UI element by exact or substring name match."""
    q = query.strip().lower()
    if not q:
        return None
    exact = next((el for el in elements if el.name.strip().lower() == q and not el.is_password), None)
    if exact is not None:
        return exact
    return next((el for el in elements if q in el.name.strip().lower() and not el.is_password), None)


def _validate_coords(x: Any, y: Any) -> tuple[int, int] | None:
    if isinstance(x, bool) or isinstance(y, bool):
        return None
    if not isinstance(x, (int, float)) or not isinstance(y, (int, float)):
        return None
    xi, yi = int(round(x)), int(round(y))
    if 0 <= xi <= MAX_COORD and 0 <= yi <= MAX_COORD:
        return xi, yi
    return None


def _inspect_atspi(max_items: int = MAX_ELEMENTS) -> tuple[str, str, list[UIElement], bool]:
    """Query the active window's AT-SPI2 accessibility tree.

    Returns ``(app_name, window_title, elements, password_focused)``.
    """
    try:
        import gi  # type: ignore[import-not-found]

        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi  # type: ignore[import-not-found]
    except Exception:
        return "", "", [], False

    elements: list[UIElement] = []
    app_name = ""
    win_title = ""
    password_focused = False

    def _walk(node: Any, depth: int = 0) -> None:
        nonlocal password_focused
        if node is None or depth > 10 or len(elements) >= max_items:
            return
        try:
            role = (node.get_role_name() or "").lower()
            name = (node.get_name() or "").strip()
            states = node.get_state_set()
            focused = bool(states and states.contains(Atspi.StateType.FOCUSED))
            is_pw = role == "password text"
            if is_pw and focused:
                password_focused = True
            if role in _INTERACTIVE_ROLES and (name or is_pw):
                comp = node.get_component_iface()
                if comp is not None:
                    ext = comp.get_extents(Atspi.CoordType.SCREEN)
                    if ext.width > 0 and ext.height > 0:
                        elements.append(
                            UIElement(
                                id=len(elements) + 1,
                                role=role,
                                name="[password field]" if is_pw else name[:80],
                                x=int(ext.x),
                                y=int(ext.y),
                                width=int(ext.width),
                                height=int(ext.height),
                                source="atspi",
                                focused=focused,
                                is_password=is_pw,
                            )
                        )
            count = min(node.get_child_count(), 60)
            for idx in range(count):
                if len(elements) >= max_items:
                    break
                _walk(node.get_child_at_index(idx), depth + 1)
        except Exception:
            return

    try:
        desktop = Atspi.get_desktop(0)
        for i in range(desktop.get_child_count()):
            app = desktop.get_child_at_index(i)
            if app is None:
                continue
            for j in range(app.get_child_count()):
                win = app.get_child_at_index(j)
                if win is None:
                    continue
                st = win.get_state_set()
                if st and st.contains(Atspi.StateType.ACTIVE):
                    app_name = app.get_name() or ""
                    win_title = win.get_name() or ""
                    _walk(win, 0)
                    return app_name, win_title, elements, password_focused
    except Exception:
        pass
    return app_name, win_title, elements, password_focused


def _capture_screenshot(out_path: Path | None = None) -> tuple[Path | None, str]:
    grim = shutil.which("grim")
    if not grim:
        return None, "grim is not installed."
    if out_path is None:
        fd, name = tempfile.mkstemp(prefix="vision_screen_", suffix=".png")
        os.close(fd)
        target = Path(name)
    else:
        target = out_path
        target.parent.mkdir(parents=True, exist_ok=True)
    try:
        proc = subprocess.run([grim, str(target)], capture_output=True, text=True, timeout=8, check=False)
        if proc.returncode != 0 or not target.is_file():
            return None, proc.stderr.strip() or "Screenshot capture failed."
        try:
            os.chmod(target, 0o600)
        except OSError:
            pass
        return target, ""
    except (OSError, subprocess.SubprocessError) as exc:
        return None, str(exc)


def _inspect_ocr(max_items: int = MAX_ELEMENTS) -> tuple[list[UIElement], str]:
    tesseract = shutil.which("tesseract")
    if not tesseract:
        return [], "tesseract-ocr is not installed."
    shot, err = _capture_screenshot()
    if shot is None:
        return [], err
    try:
        proc = subprocess.run(
            [tesseract, str(shot), "stdout", "--psm", "11", "tsv"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if proc.returncode != 0:
            return [], proc.stderr.strip() or "OCR failed."
        return parse_tesseract_tsv(proc.stdout, max_items=max_items), ""
    except (OSError, subprocess.SubprocessError) as exc:
        return [], str(exc)
    finally:
        shot.unlink(missing_ok=True)


def inspect_screen(*, max_items: int = MAX_ELEMENTS, allow_ocr_fallback: bool = True) -> dict[str, Any]:
    """Read the active window's interactive UI elements via AT-SPI2, with OCR fallback."""
    app_name, win_title, elements, pw_focused = _inspect_atspi(max_items=max_items)
    source = "atspi"
    error = ""
    if not elements and allow_ocr_fallback:
        ocr_elements, ocr_err = _inspect_ocr(max_items=max_items)
        if ocr_elements:
            elements = ocr_elements
            source = "ocr"
        else:
            error = ocr_err
    blocked = is_blocked_window(win_title, app_name)
    return {
        "ok": bool(elements) or not error,
        "source": source,
        "app": app_name,
        "window": win_title,
        "blocked_window": blocked,
        "password_focused": pw_focused,
        "elements": [el.to_dict() for el in elements],
        "count": len(elements),
        **({"error": error} if error and not elements else {}),
    }


def _guard_active_window() -> tuple[bool, str, bool]:
    """Check active window & focused password field before emitting input."""
    app_name, win_title, _, pw_focused = _inspect_atspi(max_items=20)
    if is_blocked_window(win_title, app_name):
        return False, f"GUI automation blocked on protected window '{win_title or app_name}'.", pw_focused
    return True, "", pw_focused


def _ydotool_env() -> dict[str, str]:
    env = dict(os.environ)
    if "YDOTOOL_SOCKET" not in env:
        xdg = env.get("XDG_RUNTIME_DIR", "")
        if xdg:
            sock = Path(xdg) / ".ydotool_socket"
            if sock.exists():
                env["YDOTOOL_SOCKET"] = str(sock)
    return env


def click_xy(x: int, y: int, *, button: str = "left", double: bool = False) -> dict[str, Any]:
    coords = _validate_coords(x, y)
    if coords is None:
        return {"ok": False, "error": "Invalid screen coordinates."}
    btn_lower = button.lower()
    btn_code = _VALID_BUTTONS.get(btn_lower)
    if btn_code is None:
        return {"ok": False, "error": f"Invalid mouse button: '{button}'."}
    ok, reason, _ = _guard_active_window()
    if not ok:
        return {"ok": False, "error": reason}
    xi, yi = coords
    ydotool = shutil.which("ydotool")
    xdotool = shutil.which("xdotool")
    wlrctl = shutil.which("wlrctl")
    try:
        if ydotool:
            env = _ydotool_env()
            subprocess.run([ydotool, "mousemove", "--absolute", "-x", str(xi), "-y", str(yi)], capture_output=True, env=env, timeout=5, check=True)
            click_cmd = [ydotool, "click", btn_code]
            if double:
                click_cmd = [ydotool, "click", "--repeat", "2", "--next-delay", "80", btn_code]
            subprocess.run(click_cmd, capture_output=True, env=env, timeout=5, check=True)
            return {"ok": True, "x": xi, "y": yi, "button": btn_lower, "double": double, "backend": "ydotool"}
        if xdotool:
            xbtn = {"left": "1", "middle": "2", "right": "3"}[btn_lower]
            cmd = [xdotool, "mousemove", "--sync", str(xi), str(yi), "click"]
            if double:
                cmd.extend(["--repeat", "2", "--delay", "80"])
            cmd.append(xbtn)
            subprocess.run(cmd, capture_output=True, timeout=5, check=True)
            return {"ok": True, "x": xi, "y": yi, "button": btn_lower, "double": double, "backend": "xdotool"}
        if wlrctl:
            subprocess.run([wlrctl, "pointer", "move", str(xi), str(yi)], capture_output=True, timeout=5, check=True)
            subprocess.run([wlrctl, "pointer", "click", btn_lower], capture_output=True, timeout=5, check=True)
            if double:
                subprocess.run([wlrctl, "pointer", "click", btn_lower], capture_output=True, timeout=5, check=True)
            return {"ok": True, "x": xi, "y": yi, "button": btn_lower, "double": double, "backend": "wlrctl"}
        return {"ok": False, "error": "No pointer automation backend installed (xdotool, wlrctl, or ydotool)."}
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "error": f"Mouse click failed: {exc}"}


def click_element(query: str, *, button: str = "left", double: bool = False) -> dict[str, Any]:
    snap = inspect_screen(allow_ocr_fallback=True)
    if snap.get("blocked_window"):
        return {"ok": False, "error": f"GUI automation blocked on protected window '{snap.get('window') or snap.get('app')}'."}
    elements = [
        UIElement(
            id=e["id"],
            role=e["role"],
            name=e["name"],
            x=e["x"],
            y=e["y"],
            width=e["width"],
            height=e["height"],
            source=e["source"],
            focused=e.get("focused", False),
            is_password=e.get("is_password", False),
        )
        for e in snap.get("elements", [])
    ]
    found = match_element(elements, query)
    if found is None:
        return {"ok": False, "error": f"UI element matching '{query}' not found on screen."}
    cx, cy = found.center
    res = click_xy(cx, cy, button=button, double=double)
    res["matched"] = found.name
    res["source"] = found.source
    return res


def type_text(text: str, *, submit: bool = False) -> dict[str, Any]:
    if not isinstance(text, str) or not text:
        return {"ok": False, "error": "Text must be non-empty."}
    if submit:
        # Small LLMs sometimes emit a trailing newline alongside submit=True; avoid double-Enter.
        text = text.rstrip("\r\n")
        if not text:
            return {"ok": False, "error": "Text must be non-empty."}
    if len(text) > MAX_TYPE_CHARS:
        return {"ok": False, "error": f"Text exceeds max length ({MAX_TYPE_CHARS})."}
    ok, reason, pw_focused = _guard_active_window()
    if not ok:
        return {"ok": False, "error": reason}
    if pw_focused:
        return {"ok": False, "error": "Refusing to type into a focused password field."}
    wtype = shutil.which("wtype")
    ydotool = shutil.which("ydotool")
    try:
        if wtype:
            # Separate invocation so `-k Return` is NOT swallowed after `--`.
            subprocess.run([wtype, "--", text], capture_output=True, timeout=8, check=True)
            if submit:
                subprocess.run([wtype, "-k", "Return"], capture_output=True, timeout=4, check=True)
            return {"ok": True, "typed_chars": len(text), "submit": submit, "backend": "wtype"}
        if ydotool:
            env = _ydotool_env()
            subprocess.run([ydotool, "type", "--", text], capture_output=True, env=env, timeout=8, check=True)
            if submit:
                subprocess.run([ydotool, "key", "28:1", "28:0"], capture_output=True, env=env, timeout=4, check=True)
            return {"ok": True, "typed_chars": len(text), "submit": submit, "backend": "ydotool"}
        return {"ok": False, "error": "Neither wtype nor ydotool is installed."}
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "error": f"Typing failed: {exc}"}


def press_hotkey(keys: str) -> dict[str, Any]:
    parts, err = normalize_hotkey(keys)
    if parts is None:
        return {"ok": False, "error": err}
    ok, reason, _ = _guard_active_window()
    if not ok:
        return {"ok": False, "error": reason}
    wtype = shutil.which("wtype")
    if not wtype:
        return {"ok": False, "error": "wtype is not installed."}
    mods, main_key = parts[:-1], parts[-1]
    w_key = _WTYPE_KEY_MAP.get(main_key, main_key)
    cmd = [wtype]
    for m in mods:
        cmd.extend(["-M", _WTYPE_MOD_MAP[m]])
    cmd.extend(["-k", w_key])
    for m in reversed(mods):
        cmd.extend(["-m", _WTYPE_MOD_MAP[m]])
    try:
        subprocess.run(cmd, capture_output=True, timeout=5, check=True)
        return {"ok": True, "hotkey": "+".join(parts)}
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "error": f"Hotkey failed: {exc}"}


def scroll(direction: str = "down", amount: int = 3) -> dict[str, Any]:
    d = direction.strip().lower()
    if d not in {"up", "down", "left", "right"}:
        return {"ok": False, "error": "Direction must be up, down, left, or right."}
    clicks = max(1, min(20, int(amount)))
    ok, reason, _ = _guard_active_window()
    if not ok:
        return {"ok": False, "error": reason}
    ydotool = shutil.which("ydotool")
    xdotool = shutil.which("xdotool")
    wlrctl = shutil.which("wlrctl")
    try:
        if ydotool:
            dx, dy = {"up": (0, clicks), "down": (0, -clicks), "left": (-clicks, 0), "right": (clicks, 0)}[d]
            subprocess.run([ydotool, "mousemove", "--wheel", "-x", str(dx), "-y", str(dy)], capture_output=True, env=_ydotool_env(), timeout=5, check=True)
            return {"ok": True, "direction": d, "amount": clicks, "backend": "ydotool"}
        if xdotool:
            xbtn = {"up": "4", "down": "5", "left": "6", "right": "7"}[d]
            subprocess.run([xdotool, "click", "--repeat", str(clicks), "--delay", "30", xbtn], capture_output=True, timeout=5, check=True)
            return {"ok": True, "direction": d, "amount": clicks, "backend": "xdotool"}
        if wlrctl:
            dy = -clicks * 30 if d == "up" else (clicks * 30 if d == "down" else 0)
            dx = -clicks * 30 if d == "left" else (clicks * 30 if d == "right" else 0)
            subprocess.run([wlrctl, "pointer", "scroll", str(dy), str(dx)], capture_output=True, timeout=5, check=True)
            return {"ok": True, "direction": d, "amount": clicks, "backend": "wlrctl"}
        return {"ok": False, "error": "No scroll backend installed (xdotool, wlrctl, or ydotool)."}
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "error": f"Scroll failed: {exc}"}


def capture_screenshot_b64_or_path(out_path: str | None = None) -> dict[str, Any]:
    target = Path(out_path).expanduser() if out_path else None
    path, err = _capture_screenshot(target)
    if path is None:
        return {"ok": False, "error": err}
    return {"ok": True, "path": str(path)}


__all__ = [
    "UIElement",
    "capture_screenshot_b64_or_path",
    "click_element",
    "click_xy",
    "inspect_screen",
    "is_blocked_window",
    "match_element",
    "normalize_hotkey",
    "parse_tesseract_tsv",
    "press_hotkey",
    "scroll",
    "type_text",
]
