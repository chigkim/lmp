"""What a pystray tray needs on top of pystray: no console windows for its children, focus handed back after its menu
on Windows, and opening a file in its own app."""
import os
import subprocess
import sys


def windowless():
    """On Windows a tray runs as pythonw.exe, with no console, so each console program it runs would open a window of
    its own. Give every child this process starts no window instead."""
    if sys.platform != "win32":
        return
    original = subprocess.Popen.__init__

    def hidden(self, *args, creationflags=0, **kwargs):
        original(self, *args, creationflags=creationflags | subprocess.CREATE_NO_WINDOW, **kwargs)
    subprocess.Popen.__init__ = hidden


def accessible():
    """Keep pystray's invisible menu owner window from keeping focus on Windows.

    pystray must bring a hidden window to the foreground before TrackPopupMenuEx. When the menu is dismissed with
    Escape, screen readers report that hidden owner as an unknown window in the foreground. This hands the foreground
    back to the window that had it once the menu closes. Taken from the ftp tray."""
    if sys.platform != "win32":
        return
    import ctypes
    import ctypes.wintypes
    try:
        import pystray._win32 as pystray_win32
        from pystray._util import win32
    except Exception:
        return
    if getattr(pystray_win32.Icon, "_accessible_focus_patch", False):
        return
    user32 = ctypes.windll.user32
    user32.GetForegroundWindow.restype = ctypes.wintypes.HWND

    def restore_foreground(previous, owned):
        # Let Windows finish cancelling the menu, then move focus off pystray's hidden windows if one still has it.
        for hwnd in owned:
            try:
                win32.PostMessage(hwnd, 0, 0, 0)  # WM_NULL
            except Exception:
                pass
        try:
            current = user32.GetForegroundWindow()
            if previous and current in owned and previous not in owned:
                win32.SetForegroundWindow(previous)
        except Exception:
            pass

    def on_notify(self, wparam, lparam):
        if lparam == win32.WM_LBUTTONUP:
            self()
        elif self._menu_handle and lparam == win32.WM_RBUTTONUP:
            previous = user32.GetForegroundWindow()
            owned = {hwnd for hwnd in (self._hwnd, self._menu_hwnd) if hwnd}
            # TrackPopupMenuEx does not behave unless the tray's window is in the foreground.
            win32.SetForegroundWindow(self._hwnd)
            point = ctypes.wintypes.POINT()
            win32.GetCursorPos(ctypes.byref(point))
            hmenu, descriptors = self._menu_handle
            index = win32.TrackPopupMenuEx(hmenu, win32.TPM_RIGHTALIGN | win32.TPM_BOTTOMALIGN | win32.TPM_RETURNCMD,
                                           point.x, point.y, self._menu_hwnd, None)
            restore_foreground(previous, owned)
            if index > 0:
                descriptors[index - 1](self)

    pystray_win32.Icon._on_notify = on_notify
    pystray_win32.Icon._accessible_focus_patch = True


def stable_label():
    """Keep the app name in the tray's accessible label as the status changes."""
    if sys.platform == "darwin":
        from pystray._darwin import Icon

        def update_title(self):
            # AppKit exposes the tooltip as AXHelp. Put the summary only in the accessible label so it isn't repeated.
            label = "LMP" if not self.title or self.title == self.name else f"LMP, {self.title}"
            self._status_item.button().setAccessibilityLabel_(label)

        Icon._update_title = update_title
        return
    if sys.platform != "win32":
        return
    from pystray._win32 import Icon
    from pystray._util import win32

    def show(self):
        # Windows can keep the NIM_ADD tooltip as the accessible name's prefix, including after a display change.
        self._assert_icon_handle()
        self._message(win32.NIM_ADD, win32.NIF_MESSAGE | win32.NIF_ICON | win32.NIF_TIP,
                      uCallbackMessage=win32.WM_NOTIFY, hIcon=self._icon_handle, szTip=self.name)
        if self.title != self.name:
            self._update_title()

    Icon._show = show


def on_main(job):
    """Run JOB, a change to the icon, where the platform wants it. pystray's macOS backend calls AppKit from whatever
    thread changes the icon, and AppKit takes changes on the main thread only, so there it is handed to the main run
    loop. Windows takes the change from any thread."""
    if sys.platform == "darwin":
        from PyObjCTools import AppHelper
        AppHelper.callAfter(job)
    else:
        job()


def prepared():
    """Apply platform-specific tray workarounds before the icon is made."""
    windowless()
    accessible()
    stable_label()


def confirm_update():
    """Ask whether to update now. On macOS this must run on the main thread."""
    title = "LMP update available"
    detail = "Update now? The gateway will restart."
    if sys.platform == "darwin":
        from AppKit import (NSAlert, NSAlertFirstButtonReturn, NSApplication, NSApplicationActivationPolicyAccessory,
                            NSApplicationActivationPolicyProhibited)

        app = NSApplication.sharedApplication()
        if app.activationPolicy() == NSApplicationActivationPolicyProhibited:
            # An unbundled Python tray can start with a policy that prevents it from showing a dialog.
            app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)
        alert = NSAlert.alloc().init()
        alert.setMessageText_(title)
        alert.setInformativeText_(detail)
        alert.addButtonWithTitle_("Update")
        alert.addButtonWithTitle_("Later").setKeyEquivalent_("\x1b")
        app.activateIgnoringOtherApps_(True)
        return alert.runModal() == NSAlertFirstButtonReturn
    if sys.platform == "win32":
        import ctypes

        # MB_YESNO | MB_ICONQUESTION | MB_DEFBUTTON2 | MB_SETFOREGROUND; IDYES is 6.
        return ctypes.windll.user32.MessageBoxW(None, detail, title, 0x00010324) == 6
    return False


def copied(text):
    """Put TEXT, which is ASCII, on the clipboard with the system's own copy command."""
    if sys.platform == "win32":
        command = ["clip"]
    elif sys.platform == "darwin":
        command = ["pbcopy"]
    else:
        command = ["xclip", "-selection", "clipboard"]
    subprocess.run(command, input=text.encode("ascii"), check=True, timeout=5)


def opened(path):
    """Open PATH in the app the system gives its type."""
    if sys.platform == "win32":
        os.startfile(path)
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])
