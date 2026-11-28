#!/usr/bin/env python3
"""
smanager - GUI manager for the smdlinux_repo_3party AUR package repository.

Workflow: Check -> select -> pull & review -> build -> publish -> pacman -Syu.
See README.md for details.
"""

from __future__ import annotations

import ctypes
import re
import shutil
import sys
import threading
import traceback
from datetime import datetime, timezone
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk, Pango  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core  # noqa: E402

APP_ID = "me.sethdawson.smanager"

STATUS_ORDER = {
    core.ST_OUTDATED: 0, core.ST_NOT_BUILT: 1, core.ST_VCS_DUE: 2,
    core.ST_NOT_IN_AUR: 3, core.ST_CHECK_FAILED: 3, core.ST_PKGBUILD_BEHIND: 2, core.ST_LOCAL_NEWER: 4, core.ST_UNKNOWN: 5,
    core.ST_OK: 6,
}
STATUS_CSS = {
    core.ST_OUTDATED: "error", core.ST_NOT_BUILT: "warning", core.ST_VCS_DUE: "warning",
    core.ST_NOT_IN_AUR: "dim-label", core.ST_CHECK_FAILED: "error", core.ST_PKGBUILD_BEHIND: "warning",
    core.ST_LOCAL_NEWER: "accent",
    core.ST_UNKNOWN: "dim-label", core.ST_OK: "success",
}

CSS = """
.log-view, .review-view { font-family: monospace; font-size: 10pt; }
.pkg-table { font-size: 10pt; }
"""


def fmt_date(d) -> str:
    if not d:
        return "—"
    return d.astimezone().strftime("%Y-%m-%d")


def days_ago(d) -> str:
    if not d:
        return ""
    n = (datetime.now(timezone.utc) - d).days
    return "today" if n == 0 else f"{n}d ago"


class PkgItem(GObject.Object):
    __gtype_name__ = "SmPkgItem"

    def __init__(self, pkg: core.Package, selected: bool):
        super().__init__()
        self.pkg = pkg
        self.selected = selected


# ---------------------------------------------------------------------------

class MainWindow(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="smanager")
        self.set_default_size(1200, 850)

        self.state = core.State()
        self.aur: dict | None = None          # cached AUR results from last Check
        self.heads: dict | None = None        # cached upstream commits of "git" repo packages
        self.packages: list[core.Package] = []
        self.busy = False
        self.cancel_requested = False
        self.runner = core.PtyRunner(self._on_output)
        self.runner.ask_secret = lambda prompt, retry: self.call_main(self.dlg_secret, prompt, retry)
        self._input_masked = False
        self._out_lock = threading.Lock()
        self._out_pending: list[tuple[str, str | None]] = []
        self._cr_pending = False
        self._file_line = ""
        self._logfile = None

        self._build_ui()
        GLib.timeout_add(60, self._flush_output)
        GLib.timeout_add(150, self._update_input_mask)
        self.reload_local(initial=True)
        GLib.idle_add(self.on_check)

    # ----- UI construction -------------------------------------------------

    def _build_ui(self):
        provider = Gtk.CssProvider()
        provider.load_from_string(CSS)
        Gtk.StyleContext.add_provider_for_display(
            self.get_display(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        tv = Adw.ToolbarView()
        header = Adw.HeaderBar()
        self.win_title = Adw.WindowTitle(title="smanager", subtitle=f"v{core.VERSION}")
        header.set_title_widget(self.win_title)

        self.btn_check = self._button("view-refresh-symbolic", "Check", "Check AUR for updates", self.on_check)
        self.btn_add = self._button("list-add-symbolic", "Add", "Add an AUR package", self.on_add)
        header.pack_start(self.btn_check)
        header.pack_start(self.btn_add)

        self.btn_sysupd = self._button("system-software-update-symbolic", "System update",
                                       "Run pacman -Syu", self.on_sysupdate)
        self.btn_publish = self._button("send-to-symbolic", "Publish",
                                        "Rebuild repo database, sign and upload", self.on_publish)
        self.btn_update = self._button("emblem-synchronizing-symbolic", "Update selected",
                                       "Pull, review and build the selected packages", self.on_update)
        self.btn_update.add_css_class("suggested-action")
        header.pack_end(self.btn_sysupd)
        header.pack_end(self.btn_publish)
        header.pack_end(self.btn_update)
        tv.add_top_bar(header)

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)

        # Filter / selection bar
        bar = Gtk.Box(spacing=8, margin_start=12, margin_end=12, margin_top=8, margin_bottom=8)
        self.search = Gtk.SearchEntry(placeholder_text="Filter packages", hexpand=True)
        self.search.connect("search-changed", lambda *_: self._refilter())
        self.repo_filter = Gtk.DropDown.new_from_strings(["All repos"] + [r.label for r in core.REPOS])
        self.repo_filter.set_tooltip_text("Show packages from one repo")
        self.repo_filter.connect("notify::selected", lambda *_: self._refilter())
        self.only_needed = Gtk.CheckButton(label="Only needing update")
        self.only_needed.connect("toggled", lambda *_: self._refilter())
        sel_needed = Gtk.Button(label="Select needed")
        sel_needed.connect("clicked", lambda *_: self._select(lambda p: p.status in core.NEEDS_UPDATE))
        sel_none = Gtk.Button(label="Select none")
        sel_none.connect("clicked", lambda *_: self._select(lambda p: False))
        self.count_label = Gtk.Label(css_classes=["dim-label"])
        for w in (self.search, self.repo_filter, self.only_needed, sel_needed, sel_none, self.count_label):
            bar.append(w)
        outer.append(bar)

        paned = Gtk.Paned(orientation=Gtk.Orientation.VERTICAL, vexpand=True,
                          resize_start_child=True, resize_end_child=True,
                          shrink_start_child=False, shrink_end_child=False)
        paned.set_start_child(self._build_table())
        paned.set_end_child(self._build_log())
        paned.set_position(470)
        outer.append(paned)

        tv.set_content(outer)
        self.toasts = Adw.ToastOverlay(child=tv)
        self.set_content(self.toasts)
        self._set_busy(False)

    def _button(self, icon, label, tooltip, cb):
        content = Adw.ButtonContent(icon_name=icon, label=label)
        b = Gtk.Button(child=content, tooltip_text=tooltip)
        b.connect("clicked", lambda *_: cb())
        return b

    def _build_table(self):
        self.store = Gio.ListStore(item_type=PkgItem)
        self.filter = Gtk.CustomFilter.new(self._filter_func)
        filtered = Gtk.FilterListModel(model=self.store, filter=self.filter)
        self.colview = Gtk.ColumnView(css_classes=["pkg-table", "data-table"],
                                      show_row_separators=True, reorderable=False)
        self.sorted = Gtk.SortListModel(model=filtered, sorter=self.colview.get_sorter())
        self.colview.set_model(Gtk.NoSelection(model=self.sorted))

        # checkbox column
        f = Gtk.SignalListItemFactory()
        f.connect("setup", lambda _f, li: li.set_child(Gtk.CheckButton()))
        f.connect("bind", self._bind_check)
        f.connect("unbind", self._unbind_check)
        col = Gtk.ColumnViewColumn(title="", factory=f)
        self.colview.append_column(col)

        def text_col(title, getter, key, expand=False, css=None, tooltip=None):
            fac = Gtk.SignalListItemFactory()
            fac.connect("setup", lambda _f, li: li.set_child(
                Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END)))

            def bind(_f, li):
                lbl, item = li.get_child(), li.get_item()
                lbl.set_text(getter(item.pkg))
                for c in STATUS_CSS.values():
                    lbl.remove_css_class(c)
                if css:
                    c = css(item.pkg)
                    if c:
                        lbl.add_css_class(c)
                lbl.set_tooltip_text(tooltip(item.pkg) if tooltip else None)
            fac.connect("bind", bind)
            c = Gtk.ColumnViewColumn(title=title, factory=fac, expand=expand, resizable=True)
            c.set_sorter(Gtk.CustomSorter.new(
                lambda a, b, _u: self._cmp(key(a.pkg), key(b.pkg), a.pkg.name, b.pkg.name), None))
            self.colview.append_column(c)
            return c

        text_col("Package", lambda p: p.name, lambda p: p.name, expand=True,
                 tooltip=lambda p: " ".join(p.pkgnames) if p.pkgnames != [p.name] else None)
        text_col("Repo", lambda p: p.repo.label, lambda p: p.repo.label)
        text_col("Built", lambda p: p.built_ver or "—", lambda p: p.built_ver)
        text_col("Local clone", lambda p: p.local_ver, lambda p: p.local_ver)
        text_col("Upstream", lambda p: p.aur_ver or "—", lambda p: p.aur_ver,
                 tooltip=lambda p: "Latest commit of the package's GitHub source" if p.repo.source == "git"
                 else "Version on the AUR")
        text_col("Last built", lambda p: f"{fmt_date(p.last_built)}  {days_ago(p.last_built)}",
                 lambda p: p.last_built.timestamp() if p.last_built else 0)
        status_col = text_col("Status", lambda p: p.status, lambda p: STATUS_ORDER.get(p.status, 9),
                              css=lambda p: STATUS_CSS.get(p.status))
        text_col("Note", lambda p: p.note, lambda p: p.note)
        self.colview.sort_by_column(status_col, Gtk.SortType.ASCENDING)

        sw = Gtk.ScrolledWindow(child=self.colview, vexpand=True)
        return sw

    @staticmethod
    def _cmp(a, b, na, nb):
        if a == b:
            a, b = na, nb
        if a < b:
            return Gtk.Ordering.SMALLER
        return Gtk.Ordering.LARGER if a > b else Gtk.Ordering.EQUAL

    def _bind_check(self, _f, li):
        cb, item = li.get_child(), li.get_item()
        cb.set_active(item.selected)
        cb.set_sensitive(item.pkg.status != core.ST_NOT_IN_AUR)

        def toggled(btn):
            item.selected = btn.get_active()
            self._update_count()
        cb._handler = cb.connect("toggled", toggled)

    def _unbind_check(self, _f, li):
        cb = li.get_child()
        if getattr(cb, "_handler", None):
            cb.disconnect(cb._handler)
            cb._handler = None

    def _build_log(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.logbuf = Gtk.TextBuffer()
        self.logbuf.create_tag("app", weight=Pango.Weight.BOLD, foreground="#3584e4")
        self.logbuf.create_tag("err", weight=Pango.Weight.BOLD, foreground="#e01b24")
        self.logbuf.create_tag("ok", weight=Pango.Weight.BOLD, foreground="#26a269")
        self.log_end = self.logbuf.create_mark("end", self.logbuf.get_end_iter(), False)
        self.logview = Gtk.TextView(buffer=self.logbuf, editable=False, cursor_visible=False,
                                    monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR,
                                    css_classes=["log-view"], left_margin=8, right_margin=8,
                                    top_margin=6, bottom_margin=6)
        sw = Gtk.ScrolledWindow(child=self.logview, vexpand=True)
        box.append(sw)

        row = Gtk.Box(spacing=6, margin_start=8, margin_end=8, margin_top=6, margin_bottom=8)
        self.input = Gtk.Entry(hexpand=True,
                               placeholder_text="Reply to the running command (e.g. y / n) and press Enter")
        self.input.set_invisible_char("*")
        self.input.connect("activate", lambda *_: self._send_input())
        self.btn_send = Gtk.Button(label="Send")
        self.btn_send.connect("clicked", lambda *_: self._send_input())
        self.btn_stop = Gtk.Button(label="Stop", css_classes=["destructive-action"])
        self.btn_stop.connect("clicked", lambda *_: self._stop())
        self.job_label = Gtk.Label(css_classes=["dim-label"])
        for w in (self.input, self.btn_send, self.btn_stop, self.job_label):
            row.append(w)
        box.append(row)
        return box

    # ----- table data ------------------------------------------------------

    def _filter_func(self, item):
        p = item.pkg
        sel = self.repo_filter.get_selected()
        if sel > 0 and p.repo is not core.REPOS[sel - 1]:
            return False
        if self.only_needed.get_active() and p.status not in core.NEEDS_UPDATE:
            return False
        q = self.search.get_text().strip().lower()
        return not q or q in p.name.lower()

    def _refilter(self):
        self.filter.changed(Gtk.FilterChange.DIFFERENT)

    def _set_packages(self, pkgs, reset_selection: bool):
        old = {it.pkg.name: it.selected for it in self.store}
        items = []
        for p in pkgs:
            sel = (p.status in core.NEEDS_UPDATE) if (reset_selection or p.name not in old) else old[p.name]
            if p.status == core.ST_NOT_IN_AUR:
                sel = False
            items.append(PkgItem(p, sel))
        self.packages = pkgs
        self.store.splice(0, self.store.get_n_items(), items)
        self._update_count()

    def _select(self, pred):
        for it in self.store:
            it.selected = pred(it.pkg) and it.pkg.status != core.ST_NOT_IN_AUR
        self.store.items_changed(0, self.store.get_n_items(), self.store.get_n_items())
        self._update_count()

    def _update_count(self):
        n = sum(1 for it in self.store if it.selected)
        need = sum(1 for it in self.store if it.pkg.status in core.NEEDS_UPDATE)
        self.count_label.set_text(f"{n} selected · {need} need update · {self.store.get_n_items()} total")

    def selected_packages(self):
        return [it.pkg for it in self.store if it.selected]

    def reload_local(self, initial=False, reset_selection=False):
        """Re-read package folders (fast) and recompute status with cached AUR data."""
        pkgs = core.discover(self.state)
        for p in pkgs:
            core.compute_status(p, self.aur, self.heads)
        self._set_packages(pkgs, reset_selection=initial or reset_selection)

    # ----- logging ---------------------------------------------------------

    def _on_output(self, text, tag=None):
        with self._out_lock:
            self._out_pending.append((text, tag))

    def log(self, msg, tag="app"):
        self._on_output(f"{msg}\n", tag)

    def _flush_output(self):
        with self._out_lock:
            pending, self._out_pending = self._out_pending, []
        if not pending:
            return True
        buf = self.logbuf
        for text, tag in pending:
            text = core.strip_ansi(text).replace("\r\n", "\n")
            for piece in re.split(r"(\r|\n)", text):
                if piece == "\n":
                    buf.insert(buf.get_end_iter(), "\n")
                    self._cr_pending = False
                    self._write_file(self._file_line + "\n")
                    self._file_line = ""
                elif piece == "\r":
                    self._cr_pending = True
                elif piece:
                    if self._cr_pending:
                        end = buf.get_end_iter()
                        start = end.copy()
                        start.set_line_offset(0)
                        buf.delete(start, end)
                        self._file_line = ""
                        self._cr_pending = False
                    if tag:
                        buf.insert_with_tags_by_name(buf.get_end_iter(), piece, tag)
                    else:
                        buf.insert(buf.get_end_iter(), piece)
                    self._file_line += piece
        if buf.get_line_count() > 30000:
            buf.delete(buf.get_start_iter(), buf.get_iter_at_line(10000)[1])
        self.logview.scroll_to_mark(self.log_end, 0.0, False, 0.0, 1.0)
        return True

    def _update_input_mask(self):
        """Show ***** in the input box while the running command reads a password."""
        masked = self.runner.echo_off()
        if masked != self._input_masked:
            self._input_masked = masked
            self.input.set_visibility(not masked)
            self.input.set_input_purpose(Gtk.InputPurpose.PASSWORD if masked
                                         else Gtk.InputPurpose.FREE_FORM)
            self.input.set_placeholder_text(
                "Password requested \u2014 typing is hidden" if masked
                else "Reply to the running command (e.g. y / n) and press Enter")
            if masked:
                self.input.grab_focus()
        return True

    def _write_file(self, s):
        if self._logfile:
            try:
                self._logfile.write(s)
                self._logfile.flush()
            except OSError:
                pass

    # ----- busy / jobs -----------------------------------------------------

    def _set_busy(self, busy, label=""):
        self.busy = busy
        for b in (self.btn_check, self.btn_add, self.btn_update, self.btn_publish, self.btn_sysupd):
            b.set_sensitive(not busy)
        for w in (self.input, self.btn_send, self.btn_stop):
            w.set_sensitive(busy)
        self.job_label.set_text(label)
        self.win_title.set_subtitle(label or f"v{core.VERSION}")

    def start_job(self, name, label, fn):
        if self.busy:
            return
        core.LOG_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
        try:
            self._logfile = open(core.LOG_DIR / f"{stamp}_{name}.log", "w")
        except OSError:
            self._logfile = None
        self.cancel_requested = False
        self.runner.cancelled = False
        self._set_busy(True, label)
        self.log(f"\n===== {label} — {datetime.now():%Y-%m-%d %H:%M:%S} =====")

        def worker():
            try:
                fn()
            except core.Cancelled:
                self.log("Stopped by user.", "err")
            except Exception as e:  # noqa: BLE001
                self.log(f"Error: {e}", "err")
                self._on_output(traceback.format_exc())
            finally:
                GLib.idle_add(self._job_done)
        threading.Thread(target=worker, daemon=True).start()

    def _job_done(self):
        self._flush_output()
        if self._logfile:
            self._write_file(self._file_line)
            self._logfile.close()
            self._logfile = None
            self._file_line = ""
        try:
            self.reload_local()
        except Exception as e:  # noqa: BLE001
            self.log(f"Could not reload packages: {e}", "err")
        self._set_busy(False)
        return False

    def check_cancel(self):
        if self.cancel_requested:
            raise core.Cancelled()

    def _stop(self):
        self.cancel_requested = True
        self.runner.cancel()
        self.log("Stopping…", "err")

    def _send_input(self):
        text = self.input.get_text()
        if self.runner.running:
            self.runner.write(text + "\n")
        self.input.set_text("")

    def call_main(self, fn, *args):
        """From a worker thread: run fn(*args, done) on the main thread, wait for done(value)."""
        ev = threading.Event()
        box = {}

        def done(value=None):
            box["v"] = value
            ev.set()

        def run():
            try:
                fn(*args, done)
            except Exception as e:  # noqa: BLE001
                self.log(f"Dialog error: {e}", "err")
                done(None)
            return False
        GLib.idle_add(run)
        ev.wait()
        return box.get("v")

    def toast(self, msg):
        GLib.idle_add(lambda: (self.toasts.add_toast(Adw.Toast(title=msg, timeout=4)), False)[1])

    # ----- dialogs (main thread) -------------------------------------------

    def dlg_confirm(self, heading, body, ok_label, destructive, detail, done):
        d = Adw.AlertDialog(heading=heading, body=body)
        if detail:
            d.set_extra_child(self._text_box(detail, 360))
        d.add_response("cancel", "Cancel")
        d.add_response("ok", ok_label)
        d.set_response_appearance("ok", Adw.ResponseAppearance.DESTRUCTIVE if destructive
                                  else Adw.ResponseAppearance.SUGGESTED)
        d.set_default_response("cancel" if destructive else "ok")
        d.set_close_response("cancel")
        d.connect("response", lambda _d, r: done(r == "ok"))
        d.present(self)

    @staticmethod
    def _secret_entry():
        """Entry that shows ***** instead of what is typed."""
        e = Gtk.Entry(visibility=False, activates_default=True,
                      input_purpose=Gtk.InputPurpose.PASSWORD)
        e.set_invisible_char("*")
        return e

    def dlg_secret(self, prompt, retry, done):
        what = "SSH key passphrase" if "passphrase" in prompt else "SSH password"
        body = (f"{prompt}\n\nIt's kept in memory until smanager closes, so you only "
                "enter it once per session.")
        if retry:
            body = "That was not accepted. Try again.\n\n" + body
        self.dlg_password(what, body, done)

    def dlg_password(self, heading, body, done):
        """A separate pop-up window (not a sheet inside the main window) asking for a secret.
        Typed text shows as *****. Enter = OK, Escape or closing the window = Cancel."""
        win = Adw.Window(transient_for=self, modal=True, title=heading,
                         default_width=480, resizable=False)
        answered = {"v": False}

        def finish(value, close=True):
            if answered["v"]:
                return
            answered["v"] = True
            if close:
                win.destroy()
            done(value)

        tv = Adw.ToolbarView()
        tv.add_top_bar(Adw.HeaderBar(title_widget=Adw.WindowTitle(title=heading, subtitle="smanager")))
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                      margin_start=24, margin_end=24, margin_top=12, margin_bottom=20)
        box.append(Gtk.Image(icon_name="dialog-password-symbolic", pixel_size=48))
        box.append(Gtk.Label(label=body, wrap=True, max_width_chars=60, justify=Gtk.Justification.CENTER))
        entry = self._secret_entry()
        entry.connect("activate", lambda *_: finish(entry.get_text()))
        box.append(entry)
        btns = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        b_cancel = Gtk.Button(label="Cancel")
        b_cancel.connect("clicked", lambda *_: finish(None))
        b_ok = Gtk.Button(label="OK", css_classes=["suggested-action"])
        b_ok.connect("clicked", lambda *_: finish(entry.get_text()))
        btns.append(b_cancel)
        btns.append(b_ok)
        box.append(btns)
        tv.set_content(box)
        win.set_content(tv)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", lambda _c, kv, _kc, _st:
                     (finish(None), True)[1] if kv == Gdk.KEY_Escape else False)
        win.add_controller(keys)
        win.connect("close-request", lambda *_: (finish(None, close=False), False)[1])
        win.present()
        entry.grab_focus()

    def dlg_entry(self, heading, body, done):
        d = Adw.AlertDialog(heading=heading, body=body)
        entry = Gtk.Entry(activates_default=True, placeholder_text="package name")
        d.set_extra_child(entry)
        d.add_response("cancel", "Cancel")
        d.add_response("ok", "Add")
        d.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
        d.set_default_response("ok")
        d.set_close_response("cancel")
        d.connect("response", lambda _d, r: done(entry.get_text().strip() if r == "ok" else None))
        d.present(self)
        entry.grab_focus()

    def dlg_summary(self, heading, body, detail, offer_publish, done):
        d = Adw.AlertDialog(heading=heading, body=body)
        if detail:
            d.set_extra_child(self._text_box(detail, 300))
        d.add_response("close", "Close")
        if offer_publish:
            d.add_response("publish", "Publish now")
            d.set_response_appearance("publish", Adw.ResponseAppearance.SUGGESTED)
        d.set_close_response("close")
        d.connect("response", lambda _d, r: done(r))
        d.present(self)

    def _text_box(self, text, height):
        buf = Gtk.TextBuffer(text=text)
        v = Gtk.TextView(buffer=buf, editable=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR,
                         left_margin=6, right_margin=6, top_margin=6, bottom_margin=6)
        sw = Gtk.ScrolledWindow(child=v, min_content_height=min(height, 40 + 18 * text.count("\n")),
                                max_content_height=height, propagate_natural_height=True,
                                min_content_width=520, css_classes=["card"])
        return sw

    def dlg_review(self, pkg, index, total, kind, text, commits, aur, done):
        """kind: 'diff' (pending git changes) or 'full' (whole recipe for a new/unbuilt package)."""
        win = Adw.Window(transient_for=self, modal=True, default_width=1100, default_height=780,
                         title=f"Review {pkg.name}")
        tv = Adw.ToolbarView()
        hb = Adw.HeaderBar(show_end_title_buttons=False, show_start_title_buttons=False)
        hb.set_title_widget(Adw.WindowTitle(title=f"Review: {pkg.name}",
                                            subtitle=f"package {index} of {total}"))
        tv.add_top_bar(hb)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                      margin_start=12, margin_end=12, margin_top=8, margin_bottom=8)
        what = ("Changes pulled from the AUR since your last build" if kind == "diff"
                else "Full recipe (new package, or no record of what was last reviewed)")
        info = [f"<b>{GLib.markup_escape_text(what)}</b>"]
        info.append(GLib.markup_escape_text(
            f"Built: {pkg.built_ver or '—'}    Local: {pkg.local_ver}    AUR: {pkg.aur_ver or '—'}"))
        if aur:
            mod = datetime.fromtimestamp(aur.get("LastModified", 0)).strftime("%Y-%m-%d")
            flag = "  ⚠ flagged out of date" if aur.get("OutOfDate") else ""
            info.append(GLib.markup_escape_text(
                f"Maintainer: {aur.get('Maintainer') or 'ORPHANED'}    Votes: {aur.get('NumVotes')}    "
                f"Last modified: {mod}{flag}"))
        risks = core.risky_lines(text, diff=(kind == "diff"))
        if risks:
            reasons = sorted({r for _, r in risks})
            info.append(f"<span foreground='#e66100'><b>⚠ {len(risks)} line(s) to check:</b> "
                        f"{GLib.markup_escape_text(', '.join(reasons))}</span>")
        lbl = Gtk.Label(xalign=0, wrap=True, use_markup=True, label="\n".join(info))
        box.append(lbl)
        if commits.strip():
            exp = Gtk.Expander(label=f"Commits ({commits.count(chr(10)) // 2})")
            exp.set_child(self._text_box(commits, 160))
            box.append(exp)

        buf = Gtk.TextBuffer()
        buf.create_tag("add", paragraph_background="rgba(46,194,126,0.20)")
        buf.create_tag("del", paragraph_background="rgba(224,27,36,0.20)")
        buf.create_tag("hdr", foreground="#3584e4", weight=Pango.Weight.BOLD)
        buf.create_tag("risk", paragraph_background="rgba(255,163,72,0.55)", weight=Pango.Weight.BOLD)
        risk_idx = {i for i, _ in risks}
        for i, line in enumerate(text.splitlines()):
            tag = None
            if i in risk_idx:
                tag = "risk"
            elif kind == "diff":
                if line.startswith(("+++", "---", "diff --git", "@@")):
                    tag = "hdr"
                elif line.startswith("+"):
                    tag = "add"
                elif line.startswith("-"):
                    tag = "del"
            elif line.startswith("===== "):
                tag = "hdr"
            if tag:
                buf.insert_with_tags_by_name(buf.get_end_iter(), line + "\n", tag)
            else:
                buf.insert(buf.get_end_iter(), line + "\n")
        view = Gtk.TextView(buffer=buf, editable=False, monospace=True, css_classes=["review-view"],
                            left_margin=8, right_margin=8, top_margin=6, bottom_margin=6)
        box.append(Gtk.ScrolledWindow(child=view, vexpand=True, css_classes=["card"]))

        btns = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        answered = {"v": False}

        def answer(v, close=True):
            if not answered["v"]:
                answered["v"] = True
                if close:
                    win.destroy()
                done(v)
        b_cancel = Gtk.Button(label="Stop run")
        b_cancel.connect("clicked", lambda *_: answer("cancel"))
        b_skip = Gtk.Button(label="Skip")
        b_skip.connect("clicked", lambda *_: answer("skip"))
        b_ok = Gtk.Button(label="Approve", css_classes=["suggested-action"])
        b_ok.connect("clicked", lambda *_: answer("approve"))
        for b in (b_cancel, b_skip, b_ok):
            btns.append(b)
        box.append(btns)
        tv.set_content(box)
        win.set_content(tv)
        win.connect("close-request", lambda *_: (answer("skip", close=False), False)[1])
        win.present()
        b_skip.grab_focus()   # safe default: Enter skips

    # ----- shared preflight ------------------------------------------------

    def ensure_sudo(self) -> bool:
        """Make sure the runner can answer sudo prompts. Returns False if the user cancelled."""
        if self.runner.sudo_password is not None or not core.sudo_needs_password():
            return True
        body = "Building in the chroot and running pacman need sudo. The password is kept in memory only while smanager is open."
        for attempt in range(2):           # only 2 tries: protects against faillock
            pw = self.call_main(self.dlg_password, "sudo password", body)
            if pw is None:
                return False
            if core.check_sudo_password(pw):
                self.runner.sudo_password = pw
                return True
            body = "That password was not accepted. Try again (last attempt)."
        self.log("sudo password rejected twice; giving up.", "err")
        return False

    # ----- actions ---------------------------------------------------------

    def on_check(self):
        def job():
            self.log("Reading package folders\u2026")
            pkgs = core.discover(self.state)
            aur_pkgs = [p for p in pkgs if p.repo.source == "aur"]
            git_pkgs = [p for p in pkgs if p.repo.source == "git"]
            aur = heads = None
            if aur_pkgs:
                self.log(f"Querying AUR for {len(aur_pkgs)} packages\u2026")
                try:
                    aur = core.query_aur(sorted({n for p in aur_pkgs for n in (p.name, *p.pkgnames)}))
                except RuntimeError as e:
                    self.log(str(e), "err")
            if git_pkgs:
                self.log(f"Checking GitHub for {len(git_pkgs)} DZN packages\u2026")
                heads = core.query_git_heads(git_pkgs)
            for p in pkgs:
                core.compute_status(p, aur, heads)
            self.aur, self.heads = aur, heads
            GLib.idle_add(lambda: (self._set_packages(pkgs, reset_selection=True), False)[1])
            for repo in core.REPOS:
                rp = [p for p in pkgs if p.repo is repo]
                if not rp:
                    continue
                counts = {}
                for p in rp:
                    counts[p.status] = counts.get(p.status, 0) + 1
                summary = ", ".join(f"{v} {k.lower()}" for k, v in
                                    sorted(counts.items(), key=lambda kv: STATUS_ORDER.get(kv[0], 9)))
                self.log(f"{repo.label}: {summary}.", "ok")
                for p in rp:
                    if p.status in core.NEEDS_UPDATE or p.status in (core.ST_NOT_IN_AUR, core.ST_CHECK_FAILED,
                                                                     core.ST_PKGBUILD_BEHIND):
                        self._on_output(f"  {p.status:<12} {p.name}  {p.built_ver or '-'} -> {p.aur_ver or '-'}"
                                        f"{'  (' + p.note + ')' if p.note else ''}\n")
        self.start_job("check", "Checking for updates", job)

    def on_update(self):
        pkgs = self.selected_packages()
        if not pkgs:
            self.toasts.add_toast(Adw.Toast(title="No packages selected", timeout=3))
            return
        self.start_job("update", f"Updating {len(pkgs)} package(s)", lambda: self._update_job(pkgs))

    def _update_job(self, pkgs):
        failures: list[tuple[str, str]] = []
        skipped: list[str] = []
        approved: list[core.Package] = []

        # --- Phase 1: pull & review (interactive) ---
        self.log(f"Phase 1/2: pull & review {len(pkgs)} package(s)")
        for i, p in enumerate(pkgs, 1):
            self.check_cancel()
            if p.repo.source == "git":
                what = (f"stable {p.local_ver} from its release tarball" if not p.git_url
                        else "its latest commit")
                self.log(f"[{i}/{len(pkgs)}] {p.name}: your own GitHub repo; builds {what} (no review)")
                approved.append(p)
                continue
            self.log(f"[{i}/{len(pkgs)}] {p.name}: fetching from AUR")
            try:
                ref = core.fetch(p.path)
                diff = core.pending_diff(p.path, ref)
                commits = core.pending_log(p.path, ref) if diff else ""
            except Exception as e:  # noqa: BLE001
                self.log(f"  pull failed, skipped: {e}", "err")
                failures.append((p.name, f"pull: {e}"))
                continue

            if diff:
                kind, text = "diff", diff
            elif not p.built:
                kind, text = "full", core.full_recipe(p.path)
            else:
                if core.behind(p.path, ref):
                    try:
                        core.merge(p.path, ref)     # only .SRCINFO changed upstream
                    except Exception as e:  # noqa: BLE001
                        self.log(f"  merge failed, skipped: {e}", "err")
                        failures.append((p.name, f"merge: {e}"))
                        continue
                self.log("  no recipe changes since last build; rebuilding (VCS update)")
                approved.append(p)
                continue

            choice = self.call_main(self.dlg_review, p, i, len(pkgs), kind, text, commits,
                                    (self.aur or {}).get(p.name))
            if choice == "cancel":
                raise core.Cancelled()
            if choice != "approve":
                self.log("  skipped by you")
                skipped.append(p.name)
                continue
            if core.behind(p.path, ref):
                try:
                    core.merge(p.path, ref)
                    self.log("  approved; changes merged")
                except Exception as e:  # noqa: BLE001
                    self.log(f"  merge failed, skipped: {e}", "err")
                    failures.append((p.name, f"merge: {e}"))
                    continue
            else:
                self.log("  approved")
            approved.append(p)

        built: list[tuple[str, str]] = []
        built_repos: list[core.Repo] = []
        if approved:
            # --- Phase 2: build (unattended once credentials are in) ---
            self.check_cancel()
            if not self.ensure_sudo():
                self.log("Build cancelled: no sudo password.", "err")
                failures += [(p.name, "not built: no sudo password") for p in approved]
                approved = []
            else:
                self.log("Unlocking GPG key (enter your passphrase if pinentry asks)…")
                if not core.unlock_gpg(self.runner):
                    self.log("GPG unlock failed; packages could not be signed.", "err")
                    failures += [(p.name, "not built: GPG unlock failed") for p in approved]
                    approved = []

            for i, p in enumerate(approved, 1):
                self.check_cancel()
                p = core.load_package(p.path, self.state, p.repo)   # versions after merge
                ver = p.local_ver if p.repo.source == "aur" else p.aur_ver
                self.log(f"Phase 2/2 [{i}/{len(approved)}] building {p.name} {ver or ''} ({p.repo.label})")
                try:
                    ok, msg = core.build(p, self.runner)
                except core.Cancelled:
                    raise
                except Exception as e:  # noqa: BLE001
                    ok, msg = False, str(e)
                if ok:
                    self.state.set_built(p.name)
                    built.append((p.name, msg))
                    if p.repo not in built_repos:
                        built_repos.append(p.repo)
                    self.log(f"  ✔ {p.name} built: {msg}", "ok")
                else:
                    failures.append((p.name, f"build: {msg}"))
                    self.log(f"  ✘ {p.name} build failed: {msg}", "err")

        # --- Summary ---
        lines = []
        if built:
            lines.append("Built:")
            lines += [f"  ✔ {n}  ({m})" for n, m in built]
        if skipped:
            lines.append("Skipped:")
            lines += [f"  – {n}" for n in skipped]
        if failures:
            lines.append("Failed:")
            lines += [f"  ✘ {n}: {m}" for n, m in failures]
        detail = "\n".join(lines)
        self.log("Summary:\n" + detail if detail else "Nothing to do.", "app")
        body = f"{len(built)} built, {len(skipped)} skipped, {len(failures)} failed."
        if built:
            names = " and ".join(r.label for r in built_repos)
            body += (f" The packages are in your local {names} repo folder; publish to update the "
                     "database and upload.")
        r = self.call_main(self.dlg_summary, "Update finished", body, detail, bool(built))
        if r == "publish":
            self.log("Continuing with publish\u2026")
            self._publish_job(built_repos)

    def on_publish(self):
        def chosen(repos):
            if repos:
                label = "Publishing " + " and ".join(r.label for r in repos)
                self.start_job("publish", label, lambda: self._publish_job(repos))
        self.dlg_choose_repos(chosen)

    def dlg_choose_repos(self, done):
        d = Adw.AlertDialog(heading="Publish which repos?",
                            body="Each selected repo's database is rebuilt, signed and uploaded. "
                                 "You'll see what changes on the server before anything is uploaded.")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        checks = []
        for repo in core.REPOS:
            has_script = repo.publish_script.is_file()
            cb = Gtk.CheckButton(active=has_script, sensitive=has_script,
                                 label=f"{repo.label}  \u2014  {repo.repo_dir.parent.name}")
            if not has_script:
                cb.set_tooltip_text(f"No {repo.publish_script.name} in {repo.repo_dir}")
            box.append(cb)
            checks.append((repo, cb))
        d.set_extra_child(box)
        d.add_response("cancel", "Cancel")
        d.add_response("ok", "Continue")
        d.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
        d.set_default_response("ok")
        d.set_close_response("cancel")
        d.connect("response", lambda _d, r: done([rp for rp, cb in checks if cb.get_active()]
                                                 if r == "ok" else None))
        d.present(self)

    def _publish_job(self, repos):
        previews = []                          # (repo, package uploads, deletions)
        for repo in repos:
            self.check_cancel()
            self.log(f"{repo.label}: comparing local repo with server (rsync dry run)\u2026")
            try:
                rc, out = core.publish_preview(repo, self.runner)
            except RuntimeError as e:
                self.log(f"{repo.label}: {e}; skipped.", "err")
                continue
            if rc != 0:
                self.log(f"{repo.label}: dry run failed (rsync exit {rc}); skipped.", "err")
                continue
            up, rm = core.summarize_preview(out)
            previews.append((repo, [f for f in up if f.endswith(".pkg.tar.zst")], rm))
        if not previews:
            self.log("Nothing to publish.", "err")
            return

        detail, parts, any_rm = [], [], False
        for repo, up_pkgs, rm in previews:
            any_rm = any_rm or bool(rm)
            parts.append(f"{repo.label}: {len(up_pkgs)} package file(s) to upload, {len(rm)} to delete")
            detail.append(f"== {repo.label} ({core.publish_target(repo).split(':', 1)[1]})")
            detail += [f"  + {f}" for f in up_pkgs] or ["  (no package uploads)"]
            if rm:
                detail += ["  DELETE from server:"] + [f"  - {f}" for f in rm]
        body = ("; ".join(parts) + ". Each repo's updaterepo_new.sh rebuilds and signs the database "
                "first; repo-add -R also removes superseded old versions locally, and those are then "
                "deleted from the server too.")
        ok = self.call_main(self.dlg_confirm, "Publish?", body,
                            "Publish and delete" if any_rm else "Publish", any_rm, "\n".join(detail))
        if not ok:
            self.log("Publish cancelled.")
            return
        for repo, _, _ in previews:
            self.check_cancel()
            self.log(f"Publishing {repo.label}\u2026")
            rc = core.publish(repo, self.runner)
            if rc == 0:
                self.log(f"\u2714 {repo.label} published.", "ok")
                self.toast(f"{repo.label} published")
            else:
                self.log(f"\u2718 {repo.label} publish failed (exit {rc}).", "err")

    def on_sysupdate(self):
        def job():
            if not self.ensure_sudo():
                self.log("Cancelled: no sudo password.", "err")
                return
            self.log("Running pacman -Syu. Answer its questions in the input box below.")
            GLib.idle_add(lambda: (self.input.grab_focus(), False)[1])
            rc = core.system_update(self.runner)
            self.log("✔ System updated." if rc == 0 else f"pacman exited with {rc}.",
                     "ok" if rc == 0 else "err")
        self.start_job("sysupdate", "System update", job)

    def on_add(self):
        def got_name(name):
            if not name:
                return
            if not re.fullmatch(r"[a-z0-9@._+-]+", name):
                self.toasts.add_toast(Adw.Toast(title=f"Invalid package name: {name}"))
                return
            self.start_job("add", f"Adding {name}", lambda: self._add_job(name))
        self.dlg_entry("Add AUR package", "Enter the AUR package name. It will be cloned into "
                       f"{core.PKG_DIR} and shown for review.", got_name)

    def _add_job(self, name):
        self.log(f"Looking up {name} on the AUR…")
        res = core.query_aur([name]).get(name)
        if not res:
            self.log(f"{name} was not found on the AUR.", "err")
            return
        base = res.get("PackageBase", name)
        if base != name:
            self.log(f"{name} is part of package base {base}; cloning {base}.")
        if (core.PKG_DIR / base).exists():
            self.log(f"{base} is already in {core.PKG_DIR}.", "err")
            return
        dest = core.clone(base)
        self.log(f"Cloned into {dest} and copied {core.BUILD_SCRIPT.name}.")
        if self.aur is not None:
            self.aur[res["Name"]] = res
            self.aur.setdefault(base, res)
        p = core.load_package(dest, self.state)
        core.compute_status(p, self.aur or {base: res})
        choice = self.call_main(self.dlg_review, p, 1, 1, "full", core.full_recipe(dest), "", res)
        if choice != "approve":
            shutil.rmtree(dest)
            self.log(f"Not approved; removed {dest}.")
            return
        self.log(f"✔ {base} added. It is selected in the list; use Update selected to build it.", "ok")


# GTK4 on Hyprland/Wayland often logs this harmless frame-timing warning; hide it
# and pass every other log message to GLib's normal writer unchanged.
_HIDDEN_LOGS = (("Gdk", "Duplicate call to gdk_frame_timings_presented()"),)


def _log_writer(level, fields, _n_fields, user_data):
    try:
        domain = message = ""
        for f in fields:
            if f.key in ("GLIB_DOMAIN", "MESSAGE") and f.value:
                text = (ctypes.string_at(f.value) if f.length < 0
                        else ctypes.string_at(f.value, f.length)).decode(errors="replace")
                if f.key == "GLIB_DOMAIN":
                    domain = text
                else:
                    message = text
        if any(domain == d and message.startswith(m) for d, m in _HIDDEN_LOGS):
            return GLib.LogWriterOutput.HANDLED
    except Exception:  # noqa: BLE001 - never lose a log message because of the filter
        pass
    return GLib.log_writer_default(level, fields, user_data)


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)

    def do_startup(self):
        Adw.Application.do_startup(self)
        # Icon works straight from the smanager folder, installed or not.
        Gtk.IconTheme.get_for_display(Gdk.Display.get_default()).add_search_path(
            str(Path(__file__).resolve().parent / "icons"))
        Gtk.Window.set_default_icon_name(APP_ID)

    def do_activate(self):
        win = self.props.active_window or MainWindow(self)
        win.present()


if __name__ == "__main__":
    GLib.log_set_writer_func(_log_writer, None)
    sys.exit(App().run(sys.argv))
