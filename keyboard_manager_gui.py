# -*- coding: utf-8 -*-
"""
笔记本键盘管理器 —— 图形界面绿色单文件版
==================================================
把“禁用”与“恢复”合并到一个带 GUI 的 exe 里；双击自动提权(UAC)，
整个 exe 可拷贝到 U 盘，在任意 Windows 电脑使用（无需装 Python）。

底层逻辑复用自 keyboard_manager.py（已实测通过的 SetupAPI + 键盘钩子）。

功能：
  · 图形列表显示所有键盘设备（描述 / 类型 / 状态 / 实例ID）
  · 禁用选中键盘、禁用所有内置键盘（保留外接）、恢复所有键盘
  · 输入拦截模式（任何环境可用的兜底方案）：启动/停止按钮 + Ctrl+Shift+Q 退出
"""

import ctypes
import os
import sys
import tkinter as tk
from tkinter import ttk, messagebox, scrolledtext

import keyboard_manager as km

# 复用底层已验证的 DLL 句柄、常量、结构体与函数
user32 = km.user32
kernel32 = km.kernel32

HOOKPROC = km.HOOKPROC
KBDLLHOOKSTRUCT = km.KBDLLHOOKSTRUCT

WH_KEYBOARD_LL = km.WH_KEYBOARD_LL
WM_KEYDOWN = km.WM_KEYDOWN
WM_SYSKEYDOWN = km.WM_SYSKEYDOWN
VK_CONTROL = km.VK_CONTROL
VK_SHIFT = km.VK_SHIFT
VK_Q = km.VK_Q

enumerate_keyboards = km.enumerate_keyboards
apply_state = km.apply_state
DICS_DISABLE = km.DICS_DISABLE
DICS_ENABLE = km.DICS_ENABLE
is_admin = km.is_admin
is_disabled_by_registry = km.is_disabled_by_registry
set_disabled_by_registry = km.set_disabled_by_registry


# ===========================================================================
# 键盘钩子（GUI 版）：用全局标志位停止，避免跨线程操作 tkinter
# ===========================================================================
_g_hook = None
_g_hook_proc = None      # 必须持有引用，防止被 GC 回收导致钩子失效
_g_blocking = False
_g_stop_requested = False


def _kbd_proc(nCode, wParam, lParam):
    """低级键盘钩子回调：拦截所有按键；Ctrl+Shift+Q 触发停止标志。"""
    global _g_stop_requested
    if nCode >= 0:
        kb = ctypes.cast(lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
        if wParam in (WM_KEYDOWN, WM_SYSKEYDOWN) and kb.vkCode == VK_Q:
            # GetAsyncKeyState 读的是物理键状态，不受钩子拦截影响
            ctrl = user32.GetAsyncKeyState(VK_CONTROL) & 0x8000
            shift = user32.GetAsyncKeyState(VK_SHIFT) & 0x8000
            if ctrl and shift:
                _g_stop_requested = True
        return 1  # 拦截该键盘输入
    return user32.CallNextHookEx(_g_hook, nCode, wParam, lParam)


# ===========================================================================
# GUI
# ===========================================================================
class KeyboardManagerApp:
    def __init__(self, root):
        self.root = root
        self.devices = []
        self._build_ui()
        self.refresh_devices()
        # 定时轮询钩子停止标志（GUI 线程安全）
        self.root.after(100, self._poll_hook)

    # ------------------------------------------------------------------
    def _build_ui(self):
        self.root.title("笔记本键盘管理器  ·  绿色版")
        self.root.geometry("940x620")
        self.root.minsize(820, 540)

        try:
            self.root.iconbitmap(default="")
        except Exception:
            pass

        # ---- 顶部标题栏 ----
        head = ttk.Frame(self.root, padding=(12, 10))
        head.pack(fill="x")
        ttk.Label(head, text="笔记本键盘管理器",
                  font=("Microsoft YaHei UI", 15, "bold")).pack(anchor="w")

        admin_txt = "管理员权限：已获得 ✔" if is_admin() else "管理员权限：未获得（禁用/恢复会请求 UAC）"
        self.lbl_admin = ttk.Label(
            head, text=admin_txt,
            foreground="#0a7d3f" if is_admin() else "#c0392b")
        self.lbl_admin.pack(anchor="w", pady=(2, 0))

        # ---- 按钮区 ----
        bar = ttk.LabelFrame(self.root, text=" 操作 ", padding=(10, 8))
        bar.pack(fill="x", padx=12, pady=(4, 6))

        self.btn_refresh = ttk.Button(bar, text="刷新设备", command=self.refresh_devices)
        self.btn_disable_sel = ttk.Button(bar, text="禁用选中键盘", command=self.disable_selected)
        self.btn_disable_all = ttk.Button(bar, text="禁用所有内置键盘 ★", command=self.disable_all_internal)
        self.btn_restore = ttk.Button(bar, text="恢复所有键盘", command=self.restore_all)
        self.btn_block = ttk.Button(bar, text="启动输入拦截（兜底）", command=self.toggle_block)

        self.btn_refresh.grid(row=0, column=0, padx=4, pady=3, sticky="ew")
        self.btn_disable_sel.grid(row=0, column=1, padx=4, pady=3, sticky="ew")
        self.btn_disable_all.grid(row=0, column=2, padx=4, pady=3, sticky="ew")
        self.btn_restore.grid(row=0, column=3, padx=4, pady=3, sticky="ew")
        self.btn_block.grid(row=0, column=4, padx=4, pady=3, sticky="ew")
        for i in range(5):
            bar.columnconfigure(i, weight=1)

        # ---- 设备列表 ----
        lst = ttk.LabelFrame(self.root, text=" 键盘设备列表 ", padding=(6, 6))
        lst.pack(fill="both", expand=True, padx=12, pady=4)

        cols = ("idx", "desc", "kind", "status", "inst")
        self.tree = ttk.Treeview(lst, columns=cols, show="headings", selectmode="extended")
        heads = {
            "idx": ("编号", 56),
            "desc": ("设备描述", 190),
            "kind": ("类型", 110),
            "status": ("状态", 84),
            "inst": ("实例 ID", 470),
        }
        for c in cols:
            text, w = heads[c]
            self.tree.heading(c, text=text)
            self.tree.column(c, width=w, anchor="w")
        vs = ttk.Scrollbar(lst, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vs.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vs.pack(side="right", fill="y")

        # ---- 日志区 ----
        logf = ttk.LabelFrame(self.root, text=" 操作日志 ", padding=(6, 6))
        logf.pack(fill="both", padx=12, pady=(4, 10))
        self.log = scrolledtext.ScrolledText(
            logf, height=7, font=("Consolas", 10), wrap="word", state="disabled")
        self.log.pack(fill="both", expand=True)

        self._log("就绪。双击 exe 已自动申请管理员权限；如弹出 UAC 请点“是”。")
        self._log("说明：键盘是系统关键设备，无法即时禁用。本程序写入禁用标志，重启后生效；")
        self._log("      想撤销就在重启前点“恢复所有键盘”；也可改用“输入拦截”即时禁用。")

    # ------------------------------------------------------------------
    def _log(self, msg):
        self.log.configure(state="normal")
        self.log.insert("end", msg + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _set_busy(self, busy):
        state = "disabled" if busy else "normal"
        for b in (self.btn_refresh, self.btn_disable_sel,
                  self.btn_disable_all, self.btn_restore):
            b.configure(state=state)

    # ------------------------------------------------------------------
    def refresh_devices(self):
        try:
            self.devices = enumerate_keyboards()
        except Exception as e:
            self._log("[错误] 枚举键盘失败：{}".format(e))
            return
        for item in self.tree.get_children():
            self.tree.delete(item)
        for d in self.devices:
            reg_disabled = is_disabled_by_registry(d["inst"])
            state = "已禁用(待重启)" if reg_disabled and not d["disabled"] else (
                "已禁用" if d["disabled"] else "已启用")
            self.tree.insert("", "end", values=(
                d["index"],
                d["desc"],
                d["kind"],
                state,
                d["inst"],
            ))
        self._log("已刷新：检测到 {} 个键盘设备。".format(len(self.devices)))

    def _sel_indexes(self):
        idxs = set()
        for item in self.tree.selection():
            val = self.tree.item(item, "values")[0]
            if str(val).isdigit():
                idxs.add(int(val))
        return idxs

    def _disable_one(self, d):
        """禁用单个设备：优先即时禁用；不可禁用则写注册表标志(重启生效)。返回 (ok, msg, need_reboot)。"""
        # 1) 先试设备级即时禁用
        ok, msg = apply_state([d], DICS_DISABLE)
        if ok:
            return True, "", False
        # 2) 回退：写 ConfigFlags 禁用位（重启后生效）
        ok2, msg2 = set_disabled_by_registry(d["inst"], True)
        if ok2:
            return True, "", True
        return False, "即时禁用失败：{}；注册表方式失败：{}".format(msg, msg2), False

    def _restore_one(self, d):
        """恢复单个设备：清注册表标志 + 尝试即时启用。返回 (ok, msg, need_reboot)。"""
        ok1, msg1 = set_disabled_by_registry(d["inst"], False)
        ok2, msg2 = apply_state([d], DICS_ENABLE)
        if ok1 or ok2:
            return True, "", True  # 清标志需重启才完全反映
        return False, "清除标志失败：{}；启用失败：{}".format(msg1, msg2), False

    # ------------------------------------------------------------------
    def _require_admin(self):
        if is_admin():
            return True
        ok = messagebox.askyesno(
            "需要管理员权限",
            "禁用/恢复键盘需要管理员权限。\n是否现在提权重新启动？（UAC 请点“是”）")
        if ok:
            km.elevate()
        return False

    def disable_selected(self):
        idxs = self._sel_indexes()
        if not idxs:
            messagebox.showinfo("提示", "请先在列表中选择要禁用的键盘设备（可多选）。")
            return
        if not self._require_admin():
            return
        targets = [d for d in self.devices if d["index"] in idxs]
        names = "\n".join("  · {}".format(d["desc"]) for d in targets)
        if not messagebox.askyesno("确认禁用", "即将禁用以下键盘：\n{}\n\n确定吗？".format(names)):
            return

        self._set_busy(True)
        self._log("正在禁用 {} 个键盘设备……".format(len(targets)))
        self.root.update_idletasks()
        ok_count = 0
        need_reboot = False
        errors = []
        for d in targets:
            ok, msg, reboot = self._disable_one(d)
            if ok:
                ok_count += 1
                need_reboot = need_reboot or reboot
                self._log("  · {} -> {}".format(d["desc"],
                          "已写入禁用标志（重启生效）" if reboot else "已即时禁用"))
            else:
                errors.append("{}: {}".format(d["desc"], msg))
        self._set_busy(False)
        self._log("[结果] 成功 {} / {} 个设备。".format(ok_count, len(targets)))
        for e in errors:
            self._log("  [失败] {}".format(e))
        self.refresh_devices()
        if ok_count and need_reboot:
            messagebox.showinfo(
                "需要重启",
                "已写入禁用标志。\n\n键盘是系统关键设备，无法即时禁用，"
                "禁用将在【重启电脑后】生效。\n\n"
                "重启前若想撤销，请点“恢复所有键盘”。")
        elif ok_count:
            messagebox.showinfo("完成", "已即时禁用 {} 个键盘设备。".format(ok_count))
        else:
            messagebox.showwarning("失败", "禁用失败，可改用“启动输入拦截（兜底）”。")

    def disable_all_internal(self):
        if not self._require_admin():
            return
        targets = [d for d in self.devices if not d["external"]]
        if not targets:
            messagebox.showinfo("提示", "没有识别到内置键盘（当前设备均为 USB/蓝牙外接）。")
            return
        names = "\n".join("  · {} [{}]".format(d["desc"], d["inst"]) for d in targets)
        if not messagebox.askyesno(
                "确认禁用",
                "识别为“内置键盘”的设备（USB/蓝牙外接将被保留）：\n{}\n\n确定全部禁用吗？".format(names)):
            return

        self._set_busy(True)
        self._log("正在禁用 {} 个内置键盘……".format(len(targets)))
        self.root.update_idletasks()
        ok_count = 0
        need_reboot = False
        errors = []
        for d in targets:
            ok, msg, reboot = self._disable_one(d)
            if ok:
                ok_count += 1
                need_reboot = need_reboot or reboot
                self._log("  · {} -> {}".format(d["desc"],
                          "已写入禁用标志（重启生效）" if reboot else "已即时禁用"))
            else:
                errors.append("{}: {}".format(d["desc"], msg))
        self._set_busy(False)
        self._log("[结果] 成功 {} / {} 个设备。".format(ok_count, len(targets)))
        for e in errors:
            self._log("  [失败] {}".format(e))
        self.refresh_devices()
        if ok_count and need_reboot:
            messagebox.showinfo(
                "需要重启",
                "已对 {} 个内置键盘写入禁用标志，USB/蓝牙外接键盘已保留。\n\n"
                "键盘是系统关键设备，无法即时禁用，禁用将在【重启电脑后】生效。\n\n"
                "重启前若想撤销，请点“恢复所有键盘”。".format(ok_count))
        elif ok_count:
            messagebox.showinfo("完成", "已即时禁用 {} 个内置键盘。".format(ok_count))
        else:
            messagebox.showwarning("失败", "禁用失败，可改用“启动输入拦截（兜底）”。")

    def restore_all(self):
        if not self._require_admin():
            return
        # 恢复对象：注册表标记为禁用 或 当前状态显示已禁用
        targets = [d for d in self.devices
                   if is_disabled_by_registry(d["inst"]) or d["disabled"]]
        if not targets:
            messagebox.showinfo("提示", "当前没有被禁用的键盘设备。")
            return
        self._set_busy(True)
        self._log("正在恢复 {} 个键盘设备……".format(len(targets)))
        self.root.update_idletasks()
        ok_count = 0
        errors = []
        for d in targets:
            ok, msg, reboot = self._restore_one(d)
            if ok:
                ok_count += 1
                self._log("  · {} -> 已清除禁用标志".format(d["desc"]))
            else:
                errors.append("{}: {}".format(d["desc"], msg))
        self._set_busy(False)
        self._log("[结果] 成功恢复 {} / {} 个设备。".format(ok_count, len(targets)))
        for e in errors:
            self._log("  [失败] {}".format(e))
        self.refresh_devices()
        messagebox.showinfo(
            "完成",
            "已清除 {} 个键盘的禁用标志。\n\n"
            "如果之前是“重启后生效”的禁用，需要【重启电脑】后键盘才会恢复。\n"
            "若想立即恢复，也可在设备管理器中手动启用设备。".format(ok_count))

    # ------------------------------------------------------------------
    def toggle_block(self):
        if _g_blocking:
            self.stop_block()
        else:
            self.start_block()

    def start_block(self):
        global _g_hook, _g_hook_proc, _g_blocking, _g_stop_requested
        hmod = kernel32.GetModuleHandleW(None)
        proc = HOOKPROC(_kbd_proc)
        hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, proc, hmod, 0)
        if not hook:
            self._log("[错误] 安装键盘钩子失败，错误码 {}".format(km.last_error()))
            messagebox.showerror("失败", "安装键盘钩子失败。")
            return
        _g_hook = hook
        _g_hook_proc = proc          # 持有引用
        _g_blocking = True
        _g_stop_requested = False
        self.btn_block.configure(text="停止输入拦截 (Ctrl+Shift+Q)")
        self.btn_block.configure(style="Stop.TButton")
        self._log("[拦截已启动] 所有键盘输入被拦截，鼠标仍可用。按 Ctrl+Shift+Q 或点按钮停止。")

    def stop_block(self):
        global _g_hook, _g_hook_proc, _g_blocking, _g_stop_requested
        if _g_hook:
            user32.UnhookWindowsHookEx(_g_hook)
            _g_hook = None
        _g_hook_proc = None
        _g_blocking = False
        _g_stop_requested = False
        self.btn_block.configure(text="启动输入拦截（兜底）", style="TButton")
        self._log("[拦截已停止] 键盘输入已恢复正常。")

    def _poll_hook(self):
        if _g_blocking and _g_stop_requested:
            self.stop_block()
        self.root.after(100, self._poll_hook)

    def on_close(self):
        if _g_blocking:
            self.stop_block()
        self.root.destroy()


def main():
    root = tk.Tk()
    app = KeyboardManagerApp(root)
    # 自定义“停止”按钮样式
    style = ttk.Style()
    style.configure("Stop.TButton", foreground="#ffffff", background="#c0392b")
    root.protocol("WM_DELETE_WINDOW", app.on_close)
    root.mainloop()
    if _g_blocking:
        app.stop_block()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        # GUI 无控制台，弹窗报错便于排障
        try:
            root = tk.Tk()
            root.withdraw()
            messagebox.showerror("程序异常", str(exc))
        except Exception:
            pass
