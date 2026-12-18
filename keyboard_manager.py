# -*- coding: utf-8 -*-
"""
笔记本键盘管理器（绿色单文件版）
==================================================
两种禁用方式：
  A. 设备级禁用（SetupAPI DIF_PROPERTYCHANGE / DICS_DISABLE）
     —— 真正的“设备管理器式”禁用，重启后依然生效，可精确只禁内置键盘、保留外接。
  B. 输入拦截模式（WH_KEYBOARD_LL 低级键盘钩子）
     —— 某些机器/虚拟机禁止设备级禁用时的兜底方案；程序运行时拦截全部键盘输入，
        按 Ctrl+Shift+Q 立即退出并恢复。

命令行用法：
  keyboard_manager.exe                  双击 -> 交互菜单
  keyboard_manager.exe --list           只列出键盘设备（不需要管理员）
  keyboard_manager.exe --disable-all    禁用所有内置键盘（保留 USB/蓝牙外接键盘）
  keyboard_manager.exe --restore-all    启用所有键盘
  keyboard_manager.exe --block          进入输入拦截模式（Ctrl+Shift+Q 退出）
  把 exe 改名为 “恢复键盘.exe” 后双击    -> 自动恢复所有键盘（纯鼠标操作）

本程序仅操作本机键盘设备，所有改动都能通过“恢复”撤销。
"""

import ctypes
from ctypes import wintypes
import os
import sys
import time
import threading


# ===========================================================================
# 0. 控制台编码
# ===========================================================================
def setup_console():
    try:
        ctypes.windll.kernel32.SetConsoleOutputCP(65001)
        ctypes.windll.kernel32.SetConsoleCP(65001)
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


# ===========================================================================
# 1. 常量
# ===========================================================================
DIGCF_PRESENT = 0x00000002

SPDRP_DEVICEDESC = 0x00000000
SPDRP_HARDWAREID = 0x00000001
SPDRP_LOCATION_INFORMATION = 0x0000000D
CR_SUCCESS = 0x00000000

DIF_PROPERTYCHANGE = 0x00000012
DICS_ENABLE = 0x00000001
DICS_DISABLE = 0x00000002
DICS_FLAG_GLOBAL = 0x00000001
DIREG_DEV = 0x00000000
KEY_READ = 0x00020019
CONFIGFLAG_DISABLED = 0x00000001

# 低级键盘钩子
WH_KEYBOARD_LL = 13
HC_ACTION = 0
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105
WM_QUIT = 0x0012
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12
VK_Q = 0x51
PM_REMOVE = 0x0001

INVALID_HANDLE = ctypes.c_void_p(-1).value


# ===========================================================================
# 2. 结构体
# ===========================================================================
class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    def __init__(self, d1=0, d2=0, d3=0, d4=(0,) * 8):
        super().__init__()
        self.Data1, self.Data2, self.Data3 = d1, d2, d3
        for i, b in enumerate(d4):
            self.Data4[i] = b


class SP_DEVINFO_DATA(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("ClassGuid", GUID),
        ("DevInst", wintypes.DWORD),
        ("Reserved", ctypes.c_void_p),
    ]


class SP_CLASSINSTALL_HEADER(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("InstallFunction", wintypes.DWORD),
    ]


class SP_PROPCHANGE_PARAMS(ctypes.Structure):
    _fields_ = [
        ("ClassInstallHeader", SP_CLASSINSTALL_HEADER),
        ("StateChange", wintypes.DWORD),
        ("Scope", wintypes.DWORD),
        ("HwProfile", wintypes.DWORD),
    ]


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_void_p),
    ]


class MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("message", wintypes.UINT),
        ("wParam", wintypes.WPARAM),
        ("lParam", wintypes.LPARAM),
        ("time", wintypes.DWORD),
        ("pt", wintypes.POINT),
    ]


# 键盘设备类 GUID: {4D36E96B-E325-11CE-BFC1-08002BE10318}
GUID_DEVCLASS_KEYBOARD = GUID(
    0x4D36E96B, 0xE325, 0x11CE, (0xBF, 0xC1, 0x08, 0x00, 0x2B, 0xE1, 0x03, 0x18)
)

HOOKPROC = ctypes.WINFUNCTYPE(
    wintypes.LPARAM, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM
)


# ===========================================================================
# 3. API 声明
# ===========================================================================
setupapi = ctypes.windll.setupapi
advapi32 = ctypes.windll.advapi32
kernel32 = ctypes.windll.kernel32
shell32 = ctypes.windll.shell32
cfgmgr32 = ctypes.windll.cfgmgr32
user32 = ctypes.windll.user32

# 指针大小句柄统一用 c_void_p，避免 64 位下被 wintypes.HANDLE 截断
HDEVINFO = ctypes.c_void_p
HKEY_T = ctypes.c_void_p

setupapi.SetupDiGetClassDevsW.argtypes = [
    ctypes.POINTER(GUID), wintypes.LPCWSTR, wintypes.HWND, wintypes.DWORD
]
setupapi.SetupDiGetClassDevsW.restype = HDEVINFO

setupapi.SetupDiEnumDeviceInfo.argtypes = [
    HDEVINFO, wintypes.DWORD, ctypes.POINTER(SP_DEVINFO_DATA)
]
setupapi.SetupDiEnumDeviceInfo.restype = wintypes.BOOL

setupapi.SetupDiGetDeviceRegistryPropertyW.argtypes = [
    HDEVINFO, ctypes.POINTER(SP_DEVINFO_DATA), wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p, wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
]
setupapi.SetupDiGetDeviceRegistryPropertyW.restype = wintypes.BOOL

setupapi.SetupDiGetDeviceInstanceIdW.argtypes = [
    HDEVINFO, ctypes.POINTER(SP_DEVINFO_DATA), wintypes.LPWSTR,
    wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
]
setupapi.SetupDiGetDeviceInstanceIdW.restype = wintypes.BOOL

setupapi.SetupDiOpenDevRegKey.argtypes = [
    HDEVINFO, ctypes.POINTER(SP_DEVINFO_DATA), wintypes.DWORD,
    wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
]
setupapi.SetupDiOpenDevRegKey.restype = HKEY_T

setupapi.SetupDiSetClassInstallParamsW.argtypes = [
    HDEVINFO, ctypes.POINTER(SP_DEVINFO_DATA),
    ctypes.POINTER(SP_CLASSINSTALL_HEADER), wintypes.DWORD,
]
setupapi.SetupDiSetClassInstallParamsW.restype = wintypes.BOOL

setupapi.SetupDiCallClassInstaller.argtypes = [
    wintypes.DWORD, HDEVINFO, ctypes.POINTER(SP_DEVINFO_DATA)
]
setupapi.SetupDiCallClassInstaller.restype = wintypes.BOOL

setupapi.SetupDiDestroyDeviceInfoList.argtypes = [HDEVINFO]
setupapi.SetupDiDestroyDeviceInfoList.restype = wintypes.BOOL

advapi32.RegQueryValueExW.argtypes = [
    HKEY_T, wintypes.LPCWSTR, ctypes.c_void_p,
    ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD),
]
advapi32.RegQueryValueExW.restype = wintypes.LONG
advapi32.RegOpenKeyExW.argtypes = [
    HKEY_T, wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
    ctypes.POINTER(HKEY_T),
]
advapi32.RegOpenKeyExW.restype = wintypes.LONG
advapi32.RegSetValueExW.argtypes = [
    HKEY_T, wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
    ctypes.c_void_p, wintypes.DWORD,
]
advapi32.RegSetValueExW.restype = wintypes.LONG
advapi32.RegCloseKey.argtypes = [HKEY_T]
advapi32.RegCloseKey.restype = wintypes.LONG

shell32.IsUserAnAdmin.restype = wintypes.BOOL
shell32.ShellExecuteW.argtypes = [
    wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR,
    wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_int,
]
shell32.ShellExecuteW.restype = wintypes.HINSTANCE

cfgmgr32.CM_Get_Parent.argtypes = [
    ctypes.POINTER(wintypes.DWORD), wintypes.DWORD, wintypes.DWORD
]
cfgmgr32.CM_Get_Parent.restype = wintypes.DWORD
cfgmgr32.CM_Get_Device_IDW.argtypes = [
    wintypes.DWORD, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD
]
cfgmgr32.CM_Get_Device_IDW.restype = wintypes.DWORD

kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.GetModuleHandleW.restype = HDEVINFO
user32.SetWindowsHookExW.argtypes = [
    ctypes.c_int, HOOKPROC, HDEVINFO, wintypes.DWORD
]
user32.SetWindowsHookExW.restype = HDEVINFO
user32.CallNextHookEx.argtypes = [
    HDEVINFO, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM
]
user32.CallNextHookEx.restype = wintypes.LPARAM
user32.UnhookWindowsHookEx.argtypes = [HDEVINFO]
user32.UnhookWindowsHookEx.restype = wintypes.BOOL
user32.GetMessageW.argtypes = [
    ctypes.POINTER(MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT
]
user32.GetMessageW.restype = ctypes.c_int
user32.TranslateMessage.argtypes = [ctypes.POINTER(MSG)]
user32.TranslateMessage.restype = wintypes.BOOL
user32.DispatchMessageW.argtypes = [ctypes.POINTER(MSG)]
user32.DispatchMessageW.restype = wintypes.LPARAM
user32.PeekMessageW.argtypes = [
    ctypes.POINTER(MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT
]
user32.PeekMessageW.restype = wintypes.BOOL
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.PostQuitMessage.argtypes = [ctypes.c_int]
user32.PostQuitMessage.restype = None


# ===========================================================================
# 4. 通用辅助
# ===========================================================================
def last_error():
    return kernel32.GetLastError() & 0xFFFFFFFF


def format_error(code):
    buf = ctypes.create_unicode_buffer(1024)
    n = kernel32.FormatMessageW(0x1000 | 0x200, None, code, 0, buf, 1024, None)
    return buf.value if n else "未知错误(0x{:X})".format(code)


def is_admin():
    try:
        return shell32.IsUserAnAdmin() != 0
    except Exception:
        return False


def elevate():
    args = " ".join('"{}"'.format(a) for a in sys.argv[1:])
    rc = shell32.ShellExecuteW(None, "runas", sys.executable, args, None, 1)
    return int(rc) > 32


def ensure_admin():
    if is_admin():
        return True
    print("正在请求管理员权限（UAC 窗口请点“是”）……")
    if not elevate():
        print("[错误] 提权失败，请右键 -> 以管理员身份运行。")
        return False
    return False  # 已拉起新进程，本进程应退出


# ===========================================================================
# 5. SetupAPI 设备操作
# ===========================================================================
def get_string_prop(hdev, dev, prop):
    buf = ctypes.create_unicode_buffer(2048)
    ok = setupapi.SetupDiGetDeviceRegistryPropertyW(
        hdev, ctypes.byref(dev), prop, None,
        ctypes.cast(buf, ctypes.c_void_p), ctypes.sizeof(buf), None,
    )
    return buf.value if ok else ""


def get_multi_string_prop(hdev, dev, prop):
    buf = ctypes.create_unicode_buffer(4096)
    required = wintypes.DWORD(0)
    ok = setupapi.SetupDiGetDeviceRegistryPropertyW(
        hdev, ctypes.byref(dev), prop, None,
        ctypes.cast(buf, ctypes.c_void_p), ctypes.sizeof(buf),
        ctypes.byref(required),
    )
    if not ok:
        return []
    nbytes = min(required.value, ctypes.sizeof(buf))
    raw = ctypes.string_at(ctypes.addressof(buf), nbytes).decode(
        "utf-16-le", errors="replace")
    return [p for p in raw.split("\x00") if p]


def get_instance_id(hdev, dev):
    buf = ctypes.create_unicode_buffer(2048)
    ok = setupapi.SetupDiGetDeviceInstanceIdW(
        hdev, ctypes.byref(dev), buf, ctypes.sizeof(buf), None
    )
    return buf.value if ok else ""


def get_ancestor_ids(dev_inst, max_depth=8):
    ids = []
    current = dev_inst
    for _ in range(max_depth):
        parent = wintypes.DWORD(0)
        if cfgmgr32.CM_Get_Parent(ctypes.byref(parent), current, 0) != CR_SUCCESS:
            break
        buf = ctypes.create_unicode_buffer(1024)
        if cfgmgr32.CM_Get_Device_IDW(parent.value, buf, ctypes.sizeof(buf), 0) == CR_SUCCESS:
            if buf.value:
                ids.append(buf.value)
        current = parent.value
    return ids


def classify_keyboard(inst, hwids, ancestor_ids):
    """按设备树祖先链上的总线类型判断内置 / 外接。"""
    blob = " ".join([inst] + list(hwids) + list(ancestor_ids)).upper()
    if "USB\\" in blob or "BTHENUM\\" in blob or "BTH\\" in blob:
        return "外接/USB", True
    return "内置(疑似)", False


HKEY_LOCAL_MACHINE = 0x80000002
KEY_READ_R = 0x00020019
KEY_WRITE_R = 0x00020006


def _device_reg_path(inst):
    """由设备实例 ID 得到其注册表设备键路径。"""
    return "SYSTEM\\CurrentControlSet\\Enum\\" + inst


def read_config_flags(inst):
    """读取设备注册表键里的 ConfigFlags，失败返回 None。"""
    key = HKEY_T()
    path = _device_reg_path(inst)
    rc = advapi32.RegOpenKeyExW(
        HKEY_LOCAL_MACHINE, path, 0, KEY_READ_R, ctypes.byref(key))
    if rc != 0:
        return None
    try:
        value = wintypes.DWORD(0)
        size = wintypes.DWORD(ctypes.sizeof(value))
        typ = wintypes.DWORD(0)
        rc = advapi32.RegQueryValueExW(
            key, "ConfigFlags", None, ctypes.byref(typ),
            ctypes.byref(value), ctypes.byref(size))
        return value.value if rc == 0 else 0
    finally:
        advapi32.RegCloseKey(key)


def write_config_flags(inst, value):
    """写 ConfigFlags；返回 (是否成功, 错误信息)。"""
    key = HKEY_T()
    path = _device_reg_path(inst)
    rc = advapi32.RegOpenKeyExW(
        HKEY_LOCAL_MACHINE, path, 0, KEY_WRITE_R, ctypes.byref(key))
    if rc != 0:
        return False, "打开设备注册表键失败 (错误 {})".format(rc)
    try:
        rc = advapi32.RegSetValueExW(
            key, "ConfigFlags", 0, 4,
            ctypes.byref(wintypes.DWORD(value & 0xFFFFFFFF)), 4)
        if rc != 0:
            return False, "写 ConfigFlags 失败 (错误 {})".format(rc)
        return True, ""
    finally:
        advapi32.RegCloseKey(key)


def is_disabled_by_registry(inst):
    flags = read_config_flags(inst)
    return flags is not None and bool(flags & CONFIGFLAG_DISABLED)


def set_disabled_by_registry(inst, disable):
    """通过 ConfigFlags 禁用/启用设备（禁用在重启后生效）。"""
    flags = read_config_flags(inst)
    if flags is None:
        return False, "无法读取设备 ConfigFlags"
    if disable:
        new = flags | CONFIGFLAG_DISABLED
    else:
        new = flags & (~CONFIGFLAG_DISABLED & 0xFFFFFFFF)
    if new == flags:
        return True, ""  # 已经是目标状态
    return write_config_flags(inst, new)


def is_disabled(hdev, dev):
    """保留旧接口；优先用注册表标志判断。"""
    inst = get_instance_id(hdev, dev)
    return is_disabled_by_registry(inst) if inst else False


def set_device_state(hdev, dev, state):
    params = SP_PROPCHANGE_PARAMS()
    params.ClassInstallHeader.cbSize = ctypes.sizeof(SP_CLASSINSTALL_HEADER)
    params.ClassInstallHeader.InstallFunction = DIF_PROPERTYCHANGE
    params.StateChange = state
    params.Scope = DICS_FLAG_GLOBAL
    params.HwProfile = 0

    kernel32.SetLastError(0)
    ok = setupapi.SetupDiSetClassInstallParamsW(
        hdev, ctypes.byref(dev),
        ctypes.cast(ctypes.byref(params), ctypes.POINTER(SP_CLASSINSTALL_HEADER)),
        ctypes.sizeof(params),
    )
    if not ok:
        code = last_error()
        return False, "SetupDiSetClassInstallParamsW 失败：{} (0x{:X})".format(
            format_error(code), code)

    kernel32.SetLastError(0)
    ok = setupapi.SetupDiCallClassInstaller(
        DIF_PROPERTYCHANGE, hdev, ctypes.byref(dev)
    )
    if not ok:
        code = last_error()
        return False, "SetupDiCallClassInstaller 失败：{} (0x{:X})".format(
            format_error(code), code)
    return True, ""


def enumerate_keyboards():
    hdev = setupapi.SetupDiGetClassDevsW(
        ctypes.byref(GUID_DEVCLASS_KEYBOARD), None, None, DIGCF_PRESENT
    )
    if not hdev or hdev == INVALID_HANDLE:
        raise RuntimeError("SetupDiGetClassDevsW 失败，错误码 {}".format(last_error()))

    devices = []
    try:
        index = 0
        while True:
            dev = SP_DEVINFO_DATA()
            dev.cbSize = ctypes.sizeof(SP_DEVINFO_DATA)
            if not setupapi.SetupDiEnumDeviceInfo(hdev, index, ctypes.byref(dev)):
                break
            index += 1

            desc = get_string_prop(hdev, dev, SPDRP_DEVICEDESC) or "(无描述)"
            inst = get_instance_id(hdev, dev)
            hwids = get_multi_string_prop(hdev, dev, SPDRP_HARDWAREID)
            ancestors = get_ancestor_ids(dev.DevInst)
            kind, external = classify_keyboard(inst, hwids, ancestors)

            devices.append({
                "index": len(devices) + 1,
                "desc": desc,
                "inst": inst,
                "hwids": hwids,
                "ancestors": ancestors,
                "kind": kind,
                "disabled": is_disabled(hdev, dev),
                "external": external,
            })
    finally:
        setupapi.SetupDiDestroyDeviceInfoList(hdev)
    return devices


def apply_state(devices, state, only_internal=False):
    hdev = setupapi.SetupDiGetClassDevsW(
        ctypes.byref(GUID_DEVCLASS_KEYBOARD), None, None, DIGCF_PRESENT
    )
    if not hdev or hdev == INVALID_HANDLE:
        raise RuntimeError("SetupDiGetClassDevsW 失败，错误码 {}".format(last_error()))

    ok_count = 0
    errors = []
    try:
        real = []
        for _ in devices:
            dev = SP_DEVINFO_DATA()
            dev.cbSize = ctypes.sizeof(SP_DEVINFO_DATA)
            if not setupapi.SetupDiEnumDeviceInfo(hdev, len(real), ctypes.byref(dev)):
                break
            real.append(dev)

        if len(real) != len(devices):
            errors.append("设备列表发生变化，请重新枚举后再操作。")
            return 0, errors

        for d, dev in zip(devices, real):
            if only_internal and d["external"]:
                continue
            ok, msg = set_device_state(hdev, dev, state)
            if ok:
                ok_count += 1
            else:
                errors.append("{}: {}".format(d["desc"], msg))
    finally:
        setupapi.SetupDiDestroyDeviceInfoList(hdev)
    return ok_count, errors


# ===========================================================================
# 6. 输入拦截模式（键盘钩子兜底）
# ===========================================================================
g_hook = None
g_hook_proc = None          # 必须持有引用，防止被 GC 回收导致钩子失效
g_blocking = False
g_auto_stop_at = 0.0        # 仅用于自测：到点自动退出


def _kbd_hook_proc(nCode, wParam, lParam):
    global g_hook
    if nCode >= 0:
        kb = ctypes.cast(lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
        # Ctrl+Shift+Q -> 退出拦截
        if wParam in (WM_KEYDOWN, WM_SYSKEYDOWN) and kb.vkCode == VK_Q:
            ctrl = user32.GetAsyncKeyState(VK_CONTROL) & 0x8000
            shift = user32.GetAsyncKeyState(VK_SHIFT) & 0x8000
            if ctrl and shift:
                user32.PostQuitMessage(0)
                return 1
        return 1  # 拦截所有键盘输入
    return user32.CallNextHookEx(g_hook, nCode, wParam, lParam)


def block_keyboard_mode(auto_stop_seconds=0):
    """拦截所有键盘输入，Ctrl+Shift+Q 退出；鼠标不受影响。"""
    global g_hook, g_hook_proc, g_blocking, g_auto_stop_at

    print("\n" + "=" * 68)
    print("输入拦截模式（键盘钩子）——兜底方案")
    print("=" * 68)
    print("说明：此模式会拦截【所有】键盘输入（含外接键盘），鼠标不受影响。")
    print("     该模式仅在当前程序运行时有效，退出后键盘立即恢复。")
    print("     退出快捷键：Ctrl + Shift + Q\n")

    hmod = kernel32.GetModuleHandleW(None)
    g_hook_proc = HOOKPROC(_kbd_hook_proc)
    g_hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, g_hook_proc, hmod, 0)
    if not g_hook:
        print("[错误] 安装键盘钩子失败，错误码 {}".format(last_error()))
        return

    g_blocking = True
    g_auto_stop_at = time.time() + auto_stop_seconds if auto_stop_seconds else 0
    print("[运行中] 键盘输入已被拦截。按 Ctrl+Shift+Q 退出。")

    # 用 PeekMessage 轮询：既能处理钩子回调投递的 WM_QUIT，也能检查自测超时
    msg = MSG()
    try:
        while True:
            if user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_REMOVE):
                if msg.message == WM_QUIT:
                    break
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
            else:
                if g_auto_stop_at and time.time() >= g_auto_stop_at:
                    break
                time.sleep(0.02)
    finally:
        user32.UnhookWindowsHookEx(g_hook)
        g_hook = None
        g_hook_proc = None
        g_blocking = False
        print("\n[已恢复] 键盘输入已恢复正常。")


# ===========================================================================
# 7. 界面与业务流程
# ===========================================================================
def print_banner():
    print("=" * 68)
    print("            笔记本键盘管理器  (Windows 绿色单文件版)")
    print("=" * 68)
    print("权限状态：{}\n".format("已获得管理员权限" if is_admin()
                                 else "未提权（禁用/启用操作会自动请求 UAC）"))


def print_devices(devices):
    if not devices:
        print("[提示] 没有检测到任何键盘设备。\n")
        return
    print("检测到的键盘设备：")
    print("-" * 68)
    for d in devices:
        status = "已禁用" if d["disabled"] else "已启用"
        print("  [{}] {}".format(d["index"], d["desc"]))
        print("      类型   : {}".format(d["kind"]))
        print("      状态   : {}".format(status))
        print("      实例ID : {}".format(d["inst"]))
        if d["hwids"]:
            print("      硬件ID : {}".format(d["hwids"][0]))
        print()
    print("-" * 68)


def print_recovery_tip():
    print()
    print("!" * 68)
    print("重要：禁用内置键盘后，如果没有外接键盘，电脑将无法输入文字！")
    print("恢复办法（任选其一，全部只需鼠标）：")
    print("  1) 双击本目录下的 “恢复键盘.exe”")
    print("  2) 设备管理器 -> 键盘 -> 右键被禁用的设备 -> 启用设备")
    print("  3) 命令提示符运行：  {} --restore-all".format(
        os.path.basename(sys.executable)))
    print("!" * 68)


def confirm(prompt):
    try:
        return input(prompt).strip().upper() in ("Y", "YES", "是")
    except EOFError:
        return False


def do_disable(devices, indexes):
    targets = [d for d in devices if d["index"] in indexes]
    if not targets:
        print("[错误] 没有选中有效设备。\n")
        return
    print("\n即将禁用以下键盘：")
    for d in targets:
        print("  - {}".format(d["desc"]))
    if not confirm("确认禁用？输入 Y 回车继续，其它键取消： "):
        print("已取消。\n")
        return
    if not ensure_admin():
        return

    ok, errors = apply_state(targets, DICS_DISABLE)
    print("\n[结果] 成功禁用 {} 个键盘设备。".format(ok))
    for e in errors:
        print("  [失败] {}".format(e))
    if errors:
        print("\n提示：部分设备被系统策略保护而无法禁用，可改用菜单第 4 项“输入拦截模式”。")
    print_recovery_tip()
    time.sleep(1)


def do_disable_all_internal(devices):
    targets = [d for d in devices if not d["external"]]
    if not targets:
        print("[提示] 没有识别到内置键盘，可能全部为 USB/蓝牙设备。\n")
        return
    print("\n自动识别为“内置键盘”的设备（将保留 USB/蓝牙外接键盘）：")
    for d in targets:
        print("  - {}  [{}]".format(d["desc"], d["inst"]))
    if not confirm("确认全部禁用？输入 Y 回车继续，其它键取消： "):
        print("已取消。\n")
        return
    if not ensure_admin():
        return

    ok, errors = apply_state(targets, DICS_DISABLE, only_internal=True)
    print("\n[结果] 成功禁用 {} 个键盘设备。".format(ok))
    for e in errors:
        print("  [失败] {}".format(e))
    if errors:
        print("\n提示：部分设备被系统策略保护而无法禁用，可改用菜单第 4 项“输入拦截模式”。")
    print_recovery_tip()
    time.sleep(1)


def do_restore_all(devices):
    targets = [d for d in devices if d["disabled"]]
    if not targets:
        print("[提示] 当前没有被禁用的键盘设备。\n")
        return
    if not ensure_admin():
        return

    ok, errors = apply_state(targets, DICS_ENABLE)
    print("\n[结果] 成功启用 {} 个键盘设备。".format(ok))
    for e in errors:
        print("  [失败] {}".format(e))
    print("\n已完成恢复。\n")
    time.sleep(1)


def interactive_loop():
    while True:
        devices = enumerate_keyboards()
        print_devices(devices)
        print("操作菜单：")
        print("  1  禁用指定键盘（输入设备编号，多个用逗号分隔）")
        print("  2  禁用所有内置键盘（保留 USB/蓝牙外接键盘）★常用")
        print("  3  恢复所有键盘（启用全部）")
        print("  4  输入拦截模式（拦全部键盘，Ctrl+Shift+Q 退出）★兜底")
        print("  5  刷新设备列表")
        print("  0  退出")
        choice = input("\n请输入选项后回车： ").strip()

        if choice == "0":
            print("已退出。")
            break
        elif choice == "1":
            raw = input("请输入要禁用的设备编号，如 1 或 1,3： ").strip()
            nums = set()
            for part in raw.replace("，", ",").split(","):
                part = part.strip()
                if part.isdigit():
                    nums.add(int(part))
            do_disable(devices, nums)
        elif choice == "2":
            do_disable_all_internal(devices)
        elif choice == "3":
            do_restore_all(devices)
        elif choice == "4":
            block_keyboard_mode()
        elif choice == "5":
            continue
        else:
            print("[错误] 无效选项，请重新输入。\n")


# ===========================================================================
# 8. 入口
# ===========================================================================
def main():
    setup_console()

    args = [a.lower() for a in sys.argv[1:]]
    exe_name = os.path.basename(sys.executable).lower()

    # 把 exe 改名为“恢复键盘.exe”即可实现纯鼠标恢复
    if "恢复键盘" in exe_name or "restore" in exe_name:
        args = ["--restore-all"]

    if "--list" in args:
        print_banner()
        print_devices(enumerate_keyboards())
        return 0

    if "--restore-all" in args:
        if not ensure_admin():
            return 0
        print_banner()
        do_restore_all(enumerate_keyboards())
        return 0

    if "--disable-all" in args:
        if not ensure_admin():
            return 0
        print_banner()
        do_disable_all_internal(enumerate_keyboards())
        return 0

    if "--block" in args:
        # 钩子模式普通权限即可（同桌面会话），无需提权
        auto = 0
        for a in sys.argv[1:]:
            if a.startswith("--auto-stop="):
                try:
                    auto = float(a.split("=", 1)[1])
                except ValueError:
                    pass
        block_keyboard_mode(auto_stop_seconds=auto)
        return 0

    print_banner()
    if not is_admin():
        print("检测到未提权，完整功能需要管理员权限。")
        if elevate():
            print("已发起提权请求，请在 UAC 窗口点击“是”。")
            return 0
        print("提权失败，将以受限模式继续（可用 --list 查看设备）。")

    try:
        interactive_loop()
    except KeyboardInterrupt:
        print("\n已退出。")
    except Exception as exc:
        print("\n[异常] {}".format(exc))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
