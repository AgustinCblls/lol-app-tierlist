import ctypes
import logging
from ctypes import wintypes
import threading
from typing import Callable, Tuple, Optional

from config import get_setting, set_setting

log = logging.getLogger(__name__)

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

# Constantes Win32
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000  # Evita disparos repetidos mientras se mantiene presionada

WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
WM_USER = 0x0400
WM_RELOAD_HOTKEY = WM_USER + 101
WM_HOOK_HOTKEY = WM_USER + 102

# Hook de teclado de bajo nivel
WH_KEYBOARD_LL = 13
WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP = 0x0100, 0x0101, 0x0104, 0x0105
VK_SHIFT, VK_CONTROL, VK_MENU, VK_LWIN, VK_RWIN = 0x10, 0x11, 0x12, 0x5B, 0x5C


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


LRESULT = ctypes.c_ssize_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
user32.SetWindowsHookExW.restype = wintypes.HHOOK
user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
user32.CallNextHookEx.restype = LRESULT
user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
user32.UnhookWindowsHookEx.restype = wintypes.BOOL
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
user32.RegisterHotKey.restype = wintypes.BOOL
user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
user32.UnregisterHotKey.restype = wintypes.BOOL
user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.GetMessageW.restype = wintypes.BOOL
user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostThreadMessageW.restype = wintypes.BOOL
user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.TranslateMessage.restype = wintypes.BOOL
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.DispatchMessageW.restype = LRESULT
kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE
kernel32.GetCurrentThreadId.argtypes = []
kernel32.GetCurrentThreadId.restype = wintypes.DWORD


def _pressed(vk: int) -> bool:
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


def current_modifiers() -> int:
    """Modificadores pulsados ahora mismo, con los mismos flags que RegisterHotKey."""
    mods = 0
    if _pressed(VK_CONTROL):
        mods |= MOD_CONTROL
    if _pressed(VK_MENU):
        mods |= MOD_ALT
    if _pressed(VK_SHIFT):
        mods |= MOD_SHIFT
    if _pressed(VK_LWIN) or _pressed(VK_RWIN):
        mods |= MOD_WIN
    return mods

HOTKEY_ID = 1

VK_MAP = {
    "tab": 0x09,
    "space": 0x20,
    "~": 0xC0,
    "`": 0xC0,
    "º": 0xC0,
}
for i in range(1, 13):
    VK_MAP[f"f{i}"] = 0x70 + (i - 1)

def parse_combo(combo_str: str) -> Tuple[int, int]:
    """
    Convierte 'ctrl+x', 'f2', 'alt+x' en (modifiers, vk_code).
    """
    modifiers = MOD_NOREPEAT
    vk = 0
    parts = [p.strip().lower() for p in combo_str.split("+") if p.strip()]

    for p in parts:
        if p in ("ctrl", "control"):
            modifiers |= MOD_CONTROL
        elif p == "alt":
            modifiers |= MOD_ALT
        elif p == "shift":
            modifiers |= MOD_SHIFT
        elif p == "win":
            modifiers |= MOD_WIN
        elif p in VK_MAP:
            vk = VK_MAP[p]
        elif len(p) == 1 and p.isalnum():
            vk = ord(p.upper())

    return modifiers, vk

class GlobalHotkeyManager:
    """
    Atajo global de Windows por eventos (sin bucles de sondeo, 0% de CPU en reposo).

    Dos vías en el mismo hilo de mensajes:
    - Hook de teclado de bajo nivel (WH_KEYBOARD_LL), la principal. Es la técnica que usan Discord
      (pulsar para hablar), OBS y otros overlays, y recibe la tecla aunque el juego tenga el foco.
      Con la partida de LoL en primer plano, RegisterHotKey no llegaba a dispararse (los juegos
      suelen registrar el teclado con RIDEV_NOHOTKEYS, que desactiva esos atajos).
    - RegisterHotKey como respaldo si el hook no se puede instalar, y para comprobar que la
      combinación no la usa otra aplicación.
    El callback se ejecuta en otro hilo: el hook debe responder enseguida o Windows lo desactiva.
    """
    # RegisterHotKey se queda con la combinación en todo Windows: evitar atajos
    # de uso común como Ctrl+X (Cortar)
    DEFAULT_HOTKEY = "ctrl+shift+x"

    def __init__(self, on_hotkey_callback: Callable[[], None]):
        self.callback = on_hotkey_callback
        self.current_hotkey = self._load_saved_hotkey()
        self.modifiers, self.vk = parse_combo(self.current_hotkey)
        self.thread_id: Optional[int] = None
        self.ready_event = threading.Event()
        self.lock = threading.Lock()
        # Cambio de atajo pendiente: lo aplica el hilo de mensajes y devuelve el resultado
        self._pending_hotkey: Optional[Tuple[str, int, int]] = None
        self._reload_done = threading.Event()
        self._reload_ok = False
        self._hook = None
        self._hook_proc = None  # referencia viva al callback de ctypes
        self._combo_down = False

        self.thread = threading.Thread(target=self._msg_loop, daemon=True)
        self.thread.start()
        self.ready_event.wait(timeout=2.0)

    def _load_saved_hotkey(self) -> str:
        """Carga la tecla guardada en config.json o usa la predeterminada."""
        saved = get_setting("hotkey") or self.DEFAULT_HOTKEY
        if saved.lower() == "ctrl+x":
            set_setting("hotkey", self.DEFAULT_HOTKEY)
            return self.DEFAULT_HOTKEY
        return saved

    def save_hotkey(self, combo_str: str):
        """Persiste la tecla elegida en config.json."""
        set_setting("hotkey", combo_str)

    def set_hotkey(self, combo_str: str) -> bool:
        """
        Cambia dinámicamente el atajo global notificando al hilo de mensajes.
        Devuelve False si la combinación no es válida o si Windows no deja registrarla
        (por ejemplo, porque otra aplicación ya la usa); en ese caso se mantiene el atajo anterior.
        """
        if combo_str.lower() == "ctrl+x":
            return False
        mods, vk = parse_combo(combo_str)
        if not vk:
            log.warning(f"Tecla inválida o no soportada: {combo_str}")
            return False
        if not self.thread_id:
            return False

        # El lock serializa cambios simultáneos. RegisterHotKey tiene que ejecutarse
        # en el hilo dueño de la cola de mensajes, así que se espera su respuesta
        with self.lock:
            self._pending_hotkey = (combo_str, mods, vk)
            self._reload_done.clear()
            user32.PostThreadMessageW(self.thread_id, WM_RELOAD_HOTKEY, 0, 0)
            ok = self._reload_done.wait(timeout=2.0) and self._reload_ok

        if not ok:
            log.warning(f"No se pudo registrar {combo_str.upper()} (¿ya la usa otra aplicación?). Se mantiene {self.current_hotkey.upper()}.")
            return False

        self.save_hotkey(combo_str)
        log.info(f"Atajo global actualizado: {combo_str.upper()} (Vanguard-Safe Win32 Event)")
        return True

    def get_current_hotkey(self) -> str:
        return self.current_hotkey

    def _fire(self):
        """Ejecuta el callback fuera del hilo de mensajes (el hook no puede bloquearse)."""
        def run():
            try:
                self.callback()
            except Exception as e:
                log.warning(f"Error ejecutando callback de atajo: {e}")
        threading.Thread(target=run, daemon=True, name="hotkey-callback").start()

    def _hook_callback(self, n_code, w_param, l_param):
        if n_code == 0 and self.vk:
            info = ctypes.cast(l_param, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
            if info.vkCode == self.vk:
                if w_param in (WM_KEYDOWN, WM_SYSKEYDOWN):
                    wanted = self.modifiers & ~MOD_NOREPEAT
                    if current_modifiers() == wanted:
                        if not self._combo_down:  # ignorar la repetición al mantener pulsado
                            self._combo_down = True
                            user32.PostThreadMessageW(self.thread_id, WM_HOOK_HOTKEY, 0, 0)
                        return 1  # la combinación es del atajo: no llega a la otra aplicación
                elif w_param in (WM_KEYUP, WM_SYSKEYUP) and self._combo_down:
                    self._combo_down = False
                    return 1
        return user32.CallNextHookEx(self._hook, n_code, w_param, l_param)

    def _install_hook(self) -> bool:
        self._hook_proc = HOOKPROC(self._hook_callback)
        self._hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._hook_proc, kernel32.GetModuleHandleW(None), 0)
        if not self._hook:
            log.warning("No se pudo instalar el hook de teclado; se usa solo RegisterHotKey "
                        "(el atajo puede no funcionar con el juego en primer plano).")
            return False
        return True

    def _msg_loop(self):
        """Hilo dedicado con bomba de mensajes Win32 para el hook y RegisterHotKey."""
        self.thread_id = kernel32.GetCurrentThreadId()

        # Registrar atajo inicial
        success = user32.RegisterHotKey(None, HOTKEY_ID, self.modifiers, self.vk)
        hooked = self._install_hook()
        if success or hooked:
            log.info(f"Atajo global activo: {self.current_hotkey.upper()} "
                     f"(hook de teclado: {'sí' if hooked else 'no'}, RegisterHotKey: {'sí' if success else 'no'})")
        else:
            log.warning(f"Advertencia: No se pudo activar el atajo {self.current_hotkey.upper()}.")

        self.ready_event.set()

        msg = wintypes.MSG()
        # GetMessageW bloquea sin uso de CPU: > 0 mensaje normal, 0 = WM_QUIT, -1 = error
        while True:
            ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if ret <= 0:
                if ret < 0:
                    log.warning("GetMessageW devolvió error (%s); cerrando bucle de atajos.", ctypes.get_last_error())
                break
            if msg.message in (WM_HOTKEY, WM_HOOK_HOTKEY):
                self._fire()
            elif msg.message == WM_RELOAD_HOTKEY and self._pending_hotkey:
                combo_str, mods, vk = self._pending_hotkey
                user32.UnregisterHotKey(None, HOTKEY_ID)
                if user32.RegisterHotKey(None, HOTKEY_ID, mods, vk):
                    self.current_hotkey, self.modifiers, self.vk = combo_str, mods, vk
                    self._combo_down = False
                    self._reload_ok = True
                else:
                    # Combinación ocupada: volver a registrar el atajo anterior
                    user32.RegisterHotKey(None, HOTKEY_ID, self.modifiers, self.vk)
                    self._reload_ok = False
                self._reload_done.set()

            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

        user32.UnregisterHotKey(None, HOTKEY_ID)
        if self._hook:
            user32.UnhookWindowsHookEx(self._hook)
            self._hook = None

    def stop(self):
        """Detiene el listener cerrando la cola de mensajes y esperando la limpieza del hook."""
        if self.thread_id:
            user32.PostThreadMessageW(self.thread_id, WM_QUIT, 0, 0)
        if self.thread and self.thread.is_alive() and threading.current_thread() is not self.thread:
            self.thread.join(timeout=1.5)
