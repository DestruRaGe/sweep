"""GTK4 user interface for Sweep."""

from __future__ import annotations

import sys
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, GLib, GObject, Gtk, Pango

from . import apps, history, junk, leftovers, startup
from .junk import human_bytes


def esc(text: str) -> str:
    return GLib.markup_escape_text(text)


CSS = """
window {
    background: #1e2026;
    color: #e8eaf0;
}
notebook > header {
    background: #17181d;
    border-bottom: 1px solid #2e3138;
}
notebook > header > tabs > tab {
    padding: 10px 18px;
    color: #98a0ae;
    font-weight: 600;
    background: transparent;
}
notebook > header > tabs > tab:checked {
    color: #ffffff;
    background: #23262e;
    box-shadow: inset 0 -3px 0 #4f8cff;
}
notebook > header > tabs > tab:hover {
    color: #dfe3ea;
}
button {
    border-radius: 8px;
    padding: 6px 14px;
    background: #2a2d35;
    border: 1px solid #3a3e48;
    color: #e8eaf0;
}
button:hover { background: #343845; }
button.suggested-action {
    background: #3567e4;
    border-color: #4f8cff;
    color: #ffffff;
}
button.destructive-action {
    background: #b83a2e;
    border-color: #d05548;
    color: #ffffff;
}
entry {
    border-radius: 8px;
    background: #262931;
    border: 1px solid #3a3e48;
    color: #e8eaf0;
    padding: 6px 10px;
}
entry:focus-within { border-color: #4f8cff; }
.card {
    background: #262931;
    border: 1px solid #333742;
    border-radius: 10px;
    padding: 10px 12px;
}
.statusbar {
    background: #17181d;
    border-top: 1px solid #2e3138;
    padding: 6px 12px;
    color: #aeb6c2;
}
.logview text {
    background: #14151a;
    font-family: monospace;
}
listview row:hover { background: rgba(255, 255, 255, 0.05); }
switch:checked { background: #3567e4; }
"""


def load_css(widget: Gtk.Widget) -> None:
    provider = Gtk.CssProvider()
    provider.load_from_data(CSS.encode("utf-8"))
    display = widget.get_display()
    if display is not None:
        Gtk.StyleContext.add_provider_for_display(
            display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)


def run_async(fn, on_done, on_error=None):
    """Run fn() in a background thread; deliver the result on the main thread."""
    def worker():
        try:
            result = fn()
        except Exception as exc:  # noqa: BLE001
            def emit():
                if on_error is not None:
                    on_error(exc)
                return False
            GLib.idle_add(emit)
            return
        GLib.idle_add(on_done, result)
    threading.Thread(target=worker, daemon=True).start()


class AppRow(GObject.Object):
    """GObject wrapper so AppRecords can live in a Gio.ListStore."""

    def __init__(self, rec: apps.AppRecord):
        super().__init__()
        self.rec = rec


class ResultsList:
    """Scrollable list of checkbox rows (leftover / hunter results)."""

    def __init__(self):
        self.rows: list[tuple[Gtk.CheckButton, leftovers.Leftover]] = []
        self._suppress = False
        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.header_check = Gtk.CheckButton(label="Select all")
        self.header_check.connect("toggled", self._on_select_all)
        self.total_label = Gtk.Label()
        self.total_label.set_xalign(1.0)
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        header.append(self.header_check)
        header.append(self.total_label)
        self.header = header
        self.scroll = Gtk.ScrolledWindow()
        self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scroll.set_child(self.box)
        self.scroll.set_min_content_height(150)
        self._refresh_total()

    def widget(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.append(self.header)
        box.append(self.scroll)
        return box

    def set_items(self, items: list[leftovers.Leftover]) -> None:
        self._suppress = True
        self.header_check.set_active(False)
        self._suppress = False
        child = self.box.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self.box.remove(child)
            child = nxt
        self.rows = []
        for item in sorted(items, key=lambda i: i.size, reverse=True):
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            check = Gtk.CheckButton()
            check.connect("toggled", lambda *_: self._refresh_total())
            path_lbl = Gtk.Label(label=item.path)
            path_lbl.set_xalign(0.0)
            path_lbl.set_ellipsize(Pango.EllipsizeMode.END)
            path_lbl.set_hexpand(True)
            path_lbl.set_tooltip_text(item.path)
            size_lbl = Gtk.Label(label=human_bytes(item.size) if item.size else "-")
            size_lbl.set_xalign(1.0)
            reason = item.reason if item.reason != "name" else ("system" if item.is_system else "user")
            badge = Gtk.Label(label=reason)
            badge.add_css_class("caption")
            row.append(check)
            row.append(path_lbl)
            row.append(size_lbl)
            row.append(badge)
            self.box.append(row)
            self.rows.append((check, item))
        self._refresh_total()

    def remove_paths(self, paths: set[str]) -> None:
        keep = []
        for check, item in self.rows:
            if item.path in paths:
                child = check.get_parent()
                if child is not None:
                    self.box.remove(child)
            else:
                keep.append((check, item))
        self.rows = keep
        self._refresh_total()

    def checked_items(self) -> list[leftovers.Leftover]:
        return [item for check, item in self.rows if check.get_active()]

    def _on_select_all(self, check: Gtk.CheckButton) -> None:
        if self._suppress:
            return
        active = check.get_active()
        for cb, _item in self.rows:
            cb.set_active(active)
        self._refresh_total()

    def _refresh_total(self) -> None:
        checked = self.checked_items()
        total = sum(i.size for i in checked)
        self.total_label.set_label(
            f"{len(checked)} selected — {human_bytes(total)}" if checked else "")


class MainWindow(Gtk.ApplicationWindow):

    def __init__(self, application: Gtk.Application | None = None,
                 initial_tab: int = 0):
        super().__init__(application=application)
        self.set_title("Sweep — Revo-style uninstaller & cleaner for Linux")
        self.set_default_size(1180, 800)
        load_css(self)

        # shared state
        self.app_records: list[apps.AppRecord] = []
        self.current_rec: apps.AppRecord | None = None
        self.junk_rows: list[dict] = []
        self.startup_rows: list[dict] = []
        self._set_busy(False)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)

        notebook = Gtk.Notebook()
        notebook.set_vexpand(True)
        self.notebook = notebook
        notebook.append_page(self._build_uninstall_tab(),
                             self._tab_label("edit-delete-symbolic", "Uninstall"))
        notebook.append_page(self._build_hunter_tab(),
                             self._tab_label("edit-find-symbolic", "Hunter"))
        notebook.append_page(self._build_junk_tab(),
                             self._tab_label("user-trash-symbolic", "Junk Cleaner"))
        notebook.append_page(self._build_startup_tab(),
                             self._tab_label("preferences-system-symbolic", "Startup"))
        notebook.append_page(self._build_history_tab(),
                             self._tab_label("document-open-recent-symbolic", "History"))
        root.append(notebook)

        # global log + status bar
        self.log_buffer = Gtk.TextBuffer()
        log_view = Gtk.TextView(buffer=self.log_buffer)
        log_view.set_editable(False)
        log_view.set_cursor_visible(False)
        log_view.set_monospace(True)
        log_view.set_top_margin(6)
        log_view.add_css_class("logview")
        log_scroll = Gtk.ScrolledWindow()
        log_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        log_scroll.set_child(log_view)
        log_scroll.set_min_content_height(120)
        root.append(log_scroll)
        self._log_view = log_view

        status_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        status_row.add_css_class("statusbar")
        self.spinner = Gtk.Spinner()
        self.status_label = Gtk.Label(label="Loading installed programs...")
        self.status_label.set_xalign(0.0)
        self.status_label.set_hexpand(True)
        status_row.append(self.spinner)
        status_row.append(self.status_label)
        root.append(status_row)

        self.set_child(root)
        if 0 <= initial_tab < notebook.get_n_pages():
            notebook.set_current_page(initial_tab)
        key_ctrl = Gtk.EventControllerKey()
        key_ctrl.connect("key-pressed", self._on_key_pressed)
        self.add_controller(key_ctrl)
        self.reload_apps()

    def _on_key_pressed(self, controller, keyval, keycode, state):
        # Alt+1..5 switches tabs (and Alt+Left/Right cycles them)
        alt = bool(state & Gdk.ModifierType.MOD1_MASK)
        if not alt:
            return False
        if Gdk.KEY_1 <= keyval <= Gdk.KEY_5:
            self.notebook.set_current_page(keyval - Gdk.KEY_1)
            return True
        if keyval == Gdk.KEY_Left:
            self.notebook.set_previous_page()
            return True
        if keyval == Gdk.KEY_Right:
            self.notebook.set_next_page()
            return True
        return False

    def _tab_label(self, icon_name: str, text: str) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=7)
        img = Gtk.Image.new_from_icon_name(icon_name)
        lbl = Gtk.Label(label=text)
        box.append(img)
        box.append(lbl)
        return box

    def _set_busy(self, on: bool) -> None:
        self._busy = on
        spinner = getattr(self, "spinner", None)
        if spinner is not None:
            if on:
                spinner.start()
            else:
                spinner.stop()

    # --- helpers -----------------------------------------------------------

    def log(self, line: str) -> None:
        def insert():
            self.log_buffer.insert_at_cursor(line + "\n")
            return False
        GLib.idle_add(insert)

        def scroll():
            adj = self._log_view.get_vadjustment()
            if adj is not None:
                adj.set_value(adj.get_upper())
            return False
        GLib.idle_add(scroll)

    def set_status(self, text: str) -> None:
        self.status_label.set_label(text)

    def confirm(self, title: str, text: str, on_yes, yes_label: str = "Delete") -> None:
        dlg = Gtk.Dialog()
        dlg.set_title(title)
        dlg.set_transient_for(self)
        dlg.set_modal(True)
        content = dlg.get_content_area()
        content.set_margin_top(18)
        content.set_margin_bottom(18)
        content.set_margin_start(24)
        content.set_margin_end(24)
        lbl = Gtk.Label(label=text)
        lbl.set_xalign(0.0)
        lbl.set_wrap(True)
        content.append(lbl)
        dlg.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dlg.add_button(yes_label, Gtk.ResponseType.OK)
        dlg.set_default_response(Gtk.ResponseType.CANCEL)

        def resp(dialog, response_id):
            dialog.destroy()
            if response_id == Gtk.ResponseType.OK:
                on_yes()
        dlg.connect("response", resp)
        dlg.present()

    def _merge_items(self, base: list[leftovers.Leftover],
                     extra: list[leftovers.Leftover]) -> list[leftovers.Leftover]:
        seen: list[str] = []
        out: list[leftovers.Leftover] = []
        for item in base:
            seen.append(item.path)
            out.append(item)
        for item in extra:
            if any(item.path == s or item.path.startswith(s + "/") for s in seen):
                continue
            seen.append(item.path)
            out.append(item)
        return out

    # --- Uninstall tab -----------------------------------------------------

    def _build_uninstall_tab(self) -> Gtk.Widget:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        page.set_margin_top(10)
        page.set_margin_start(10)
        page.set_margin_end(10)
        page.set_margin_bottom(10)

        toolbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.search_entry = Gtk.Entry()
        self.search_entry.set_placeholder_text("Search programs...")
        self.search_entry.set_hexpand(True)
        self.search_entry.connect("changed", lambda *_: self._rebuild_app_store())
        toolbar.append(self.search_entry)

        self.source_dd = Gtk.DropDown(
            model=Gtk.StringList.new(["All sources", "RPM packages", "Flatpak apps"]))
        self.source_dd.set_sensitive(True)
        self.source_dd.connect("notify::selected", lambda *_: self._rebuild_app_store())
        toolbar.append(self.source_dd)

        refresh = Gtk.Button(label="Refresh")
        refresh.connect("clicked", lambda *_: self.reload_apps())
        toolbar.append(refresh)
        page.append(toolbar)

        paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        paned.set_vexpand(True)

        # left: app list
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.app_store = Gio.ListStore(item_type=AppRow)
        self.app_selection = Gtk.SingleSelection(model=self.app_store)
        self.app_selection.connect("notify::selected-item", self._on_app_selected)
        factory = Gtk.SignalListItemFactory()

        def setup(factory_, item):
            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            box.set_margin_start(8)
            box.set_margin_end(8)
            box.set_margin_top(5)
            box.set_margin_bottom(5)
            vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
            name_lbl = Gtk.Label()
            name_lbl.set_xalign(0.0)
            ver_lbl = Gtk.Label()
            ver_lbl.set_xalign(0.0)
            vbox.append(name_lbl)
            vbox.append(ver_lbl)
            right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
            src_lbl = Gtk.Label()
            src_lbl.set_xalign(1.0)
            size_lbl = Gtk.Label()
            size_lbl.set_xalign(1.0)
            right.append(src_lbl)
            right.append(size_lbl)
            box.append(vbox)
            box.append(right)
            item.set_child(box)
            item._name_lbl = name_lbl
            item._ver_lbl = ver_lbl
            item._src_lbl = src_lbl
            item._size_lbl = size_lbl

        def bind(factory_, item):
            row = item.get_item()
            if row is None:
                return
            rec = row.rec
            item._name_lbl.set_markup(f"<b>{esc(rec.name)}</b>")
            item._ver_lbl.set_markup(
                f"<span size='small' foreground='grey'>{esc(rec.version)}</span>")
            item._src_lbl.set_markup(
                f"<span foreground='grey'>{'RPM' if rec.source == 'rpm' else 'Flatpak'}</span>")
            item._size_lbl.set_label(
                human_bytes(rec.size) if rec.size else "-")

        factory.connect("setup", setup)
        factory.connect("bind", bind)
        self.app_list = Gtk.ListView(model=self.app_selection, factory=factory)
        app_scroll = Gtk.ScrolledWindow()
        app_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        app_scroll.set_child(self.app_list)
        left.append(app_scroll)
        self.app_count_label = Gtk.Label(label="")
        self.app_count_label.set_xalign(0.0)
        left.append(self.app_count_label)
        paned.set_start_child(left)

        # right: details + leftover results
        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        right.set_margin_start(10)
        self.det_title = Gtk.Label(label="No program selected")
        self.det_title.set_xalign(0.0)
        self.det_title.set_markup("<b>No program selected</b>")
        right.append(self.det_title)
        self.det_info = Gtk.Label(label="")
        self.det_info.set_xalign(0.0)
        right.append(self.det_info)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.btn_uninstall = Gtk.Button(label="Uninstall")
        self.btn_uninstall.add_css_class("destructive-action")
        self.btn_uninstall.connect("clicked", lambda *_: self._ask_uninstall(False))
        self.btn_scan = Gtk.Button(label="Scan leftovers")
        self.btn_scan.connect("clicked", lambda *_: self._ask_scan(False))
        self.btn_scan_deep = Gtk.Button(label="Deep scan + monitor")
        self.btn_scan_deep.connect("clicked", lambda *_: self._ask_scan(True))
        for b in (self.btn_uninstall, self.btn_scan, self.btn_scan_deep):
            b.set_sensitive(False)
            btn_row.append(b)
        right.append(btn_row)

        self.results = ResultsList()
        right.append(self.results.widget())

        del_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.btn_delete = Gtk.Button(label="Delete checked")
        self.btn_delete.add_css_class("destructive-action")
        self.btn_delete.connect("clicked", lambda *_: self._ask_delete_results())
        del_row.append(self.btn_delete)
        right.append(del_row)

        paned.set_end_child(right)
        paned.set_position(460)
        page.append(paned)
        return page

    def reload_apps(self) -> None:
        self.set_status("Loading installed programs...")
        run_async(apps.list_apps, self._apps_loaded, self._on_bg_error)

    def _apps_loaded(self, records: list[apps.AppRecord]) -> None:
        self.app_records = records
        self._rebuild_app_store()
        self.set_status(f"{len(records)} programs installed "
                        f"({sum(1 for r in records if r.source == 'rpm')} RPM, "
                        f"{sum(1 for r in records if r.source == 'flatpak')} Flatpak)")

    def _on_bg_error(self, exc: Exception) -> None:
        self.set_status(f"Error: {exc}")
        self.log(f"ERROR: {exc}")

    def _filtered_records(self) -> list[apps.AppRecord]:
        query = self.search_entry.get_text().strip().lower()
        src = self.source_dd.get_selected()
        out = []
        for rec in self.app_records:
            if src == 1 and rec.source != "rpm":
                continue
            if src == 2 and rec.source != "flatpak":
                continue
            if query and query not in rec.name.lower() and query not in rec.ref.lower():
                continue
            out.append(rec)
        return out

    def _rebuild_app_store(self) -> None:
        filtered = self._filtered_records()
        self.app_store.remove_all()
        for rec in filtered:
            self.app_store.append(AppRow(rec))
        self.app_count_label.set_label(f"{len(filtered)} shown")
        self.current_rec = None
        self.det_title.set_markup("<b>No program selected</b>")
        self.det_info.set_label("")
        for b in (self.btn_uninstall, self.btn_scan, self.btn_scan_deep):
            b.set_sensitive(False)

    def _on_app_selected(self, selection, _param) -> None:
        row = selection.get_selected_item()
        if row is None:
            return
        rec = row.rec
        self.current_rec = rec
        self.det_title.set_markup(f"<b>{esc(rec.name)}</b>")
        kind = "RPM package" if rec.source == "rpm" else "Flatpak app"
        if rec.source == "flatpak" and rec.installation:
            kind += f" ({rec.installation} install)"
        self.det_info.set_label(
            f"{kind}  •  {rec.version}  •  {human_bytes(rec.size) if rec.size else 'size unknown'}"
            f"  •  ref: {rec.ref}")
        for b in (self.btn_uninstall, self.btn_scan, self.btn_scan_deep):
            b.set_sensitive(True)

    def _ask_uninstall(self, advanced_monitor: bool) -> None:
        rec = self.current_rec
        if rec is None or self._busy:
            return
        monitor = " with change monitoring" if advanced_monitor else ""
        self.confirm(
            "Uninstall program",
            f"Uninstall “{rec.name}” ({rec.ref})?\n"
            f"Afterwards Sweep scans for leftover files{monitor} and lets you "
            "delete them.",
            lambda: self._do_uninstall(rec, advanced_monitor),
            yes_label="Uninstall",
        )

    def _ask_scan(self, deep: bool) -> None:
        rec = self.current_rec
        if rec is None or self._busy:
            return
        self.confirm(
            "Scan for leftovers",
            f"Search the system for leftover files of “{rec.name}”"
            + (" (deep scan of user directories + recent changes)" if deep else ""),
            lambda: self._do_scan(rec, deep),
            yes_label="Scan",
        )

    def _do_uninstall(self, rec: apps.AppRecord, advanced_monitor: bool) -> None:
        self._set_busy(True)
        self.set_status(f"Uninstalling {rec.name}...")
        self.log(f"=== Uninstall {rec.source}:{rec.ref} ===")

        def stage():
            before = leftovers.snapshot() if advanced_monitor else {}
            ok, _out = apps.uninstall_app(rec, self.log)
            tokens = leftovers.tokens_for(
                rec.name, rec.ref if rec.source == "flatpak" else "")
            scan = leftovers.scan_by_name(tokens,
                                          leftovers.USER_ROOTS + leftovers.SYSTEM_ROOTS)
            items = list(scan.items)
            if advanced_monitor and ok:
                after = leftovers.snapshot()
                items = self._merge_items(
                    items, leftovers.diff_snapshots(before, after)
                    + leftovers.recent_files(leftovers.USER_ROOTS, 180))
            return ok, items

        def done(res):
            ok, items = res
            self._set_busy(False)
            if ok:
                history.add("uninstall", rec.ref,
                            f"{rec.source} {rec.name} {rec.version}")
                self.set_status(f"Uninstalled {rec.name}. "
                                f"{len(items)} leftover item(s) found.")
                self.results.set_items(items)
            else:
                self.set_status(f"Uninstall of {rec.name} failed — see log.")
            self.reload_apps()

        run_async(stage, done, self._on_bg_error)

    def _do_scan(self, rec: apps.AppRecord, deep: bool) -> None:
        self._set_busy(True)
        self.set_status(f"Scanning leftovers of {rec.name}...")

        def stage():
            tokens = leftovers.tokens_for(
                rec.name, rec.ref if rec.source == "flatpak" else "")
            roots = leftovers.USER_ROOTS + leftovers.SYSTEM_ROOTS
            scan = leftovers.scan_by_name(tokens, roots, deep=deep)
            items = list(scan.items)
            if deep:
                items = self._merge_items(items, leftovers.recent_files())
            return items

        def done(items):
            self._set_busy(False)
            self.set_status(f"{len(items)} leftover item(s) for {rec.name}.")
            self.results.set_items(items)

        run_async(stage, done, self._on_bg_error)

    def _ask_delete_results(self) -> None:
        items = self.results.checked_items()
        if not items:
            self.set_status("Nothing checked to delete.")
            return
        system_count = sum(1 for i in items if i.is_system)
        extra = (f"\n{system_count} item(s) are outside your home directory and "
                 "will be removed with admin rights (you will be asked for your "
                 "password)." if system_count else "")
        self.confirm(
            "Delete leftover files",
            f"Permanently delete {len(items)} item(s), "
            f"{human_bytes(sum(i.size for i in items))} total?{extra}",
            lambda: self._do_delete_results(items),
        )

    def _do_delete_results(self, items: list[leftovers.Leftover]) -> None:
        self._set_busy(True)
        self.set_status("Deleting...")
        paths = [i.path for i in items]

        def stage():
            return leftovers.delete_paths(paths, self.log)

        def done(res):
            deleted, freed, errors = res
            self._set_busy(False)
            history.add("leftovers",
                        self.current_rec.ref if self.current_rec else "manual",
                        f"{deleted} item(s) deleted", freed)
            self.results.remove_paths(set(paths))
            self.set_status(f"Deleted {deleted} item(s), freed {human_bytes(freed)}"
                            + (f", {errors} error(s)" if errors else ""))

        run_async(stage, done, self._on_bg_error)

    # --- Hunter tab --------------------------------------------------------

    HUNTER_ROOTS = [
        ("~/.config", True),
        ("~/.local", True),
        ("~/.cache", True),
        ("~/.var/app", True),
        ("/etc", True),
        ("/var", True),
        ("/opt", True),
        ("/usr", False),
    ]

    def _build_hunter_tab(self) -> Gtk.Widget:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        page.set_margin_top(10)
        page.set_margin_start(10)
        page.set_margin_end(10)
        page.set_margin_bottom(10)

        intro = Gtk.Label(label="Hunter mode — find every trace of any program "
                                "(even ones that are no longer installed).")
        intro.set_xalign(0.0)
        page.append(intro)

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.hunter_query = Gtk.Entry()
        self.hunter_query.set_placeholder_text("Program name, e.g. discord or com.discordapp.Discord")
        self.hunter_query.set_hexpand(True)
        row.append(self.hunter_query)
        self.hunter_find = Gtk.Button(label="Find")
        self.hunter_find.add_css_class("suggested-action")
        self.hunter_find.connect("clicked", lambda *_: self._do_hunter())
        row.append(self.hunter_find)
        page.append(row)

        opts = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
        self.hunter_deep = Gtk.Switch()
        self.hunter_deep.set_active(True)
        opts.append(Gtk.Label(label="Deep scan"))
        opts.append(self.hunter_deep)
        self.hunter_loose = Gtk.Switch()
        self.hunter_loose.set_active(False)
        opts.append(Gtk.Label(label="Include loose matches"))
        opts.append(self.hunter_loose)
        page.append(opts)

        roots_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        roots_box.set_margin_top(4)
        self.hunter_roots: list[tuple[Gtk.CheckButton, str]] = []
        for label, active in self.HUNTER_ROOTS:
            cb = Gtk.CheckButton(label=label)
            cb.set_active(active)
            self.hunter_roots.append((cb, label))
            roots_box.append(cb)
        page.append(roots_box)

        self.hunter_results = ResultsList()
        page.append(self.hunter_results.widget())

        del_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.hunter_delete = Gtk.Button(label="Delete checked")
        self.hunter_delete.add_css_class("destructive-action")
        self.hunter_delete.connect("clicked", lambda *_: self._do_hunter_delete())
        del_row.append(self.hunter_delete)
        page.append(del_row)
        return page

    def _do_hunter(self) -> None:
        query = self.hunter_query.get_text().strip()
        if not query or self._busy:
            self.set_status("Enter a program name to search for.")
            return
        self._set_busy(True)
        self.set_status(f"Hunting “{query}”...")
        roots = [path for cb, path in self.hunter_roots if cb.get_active()]
        deep = self.hunter_deep.get_active()
        min_score = 1 if self.hunter_loose.get_active() else 2

        def stage():
            tokens = leftovers.tokens_for(query)
            return leftovers.scan_by_name(tokens, roots, deep=deep,
                                          min_score=min_score)

        def done(result: leftovers.ScanResult):
            self._set_busy(False)
            self.hunter_results.set_items(result.items)
            msg = (f"Hunt found {len(result.items)} item(s), "
                   f"{human_bytes(result.total_size)}"
                   + (" (scan truncated)" if result.truncated else ""))
            self.set_status(msg)
            for err in result.errors[:5]:
                self.log(f"note: {err}")

        run_async(stage, done, self._on_bg_error)

    def _do_hunter_delete(self) -> None:
        items = self.hunter_results.checked_items()
        if not items:
            self.set_status("Nothing checked to delete.")
            return
        system_count = sum(1 for i in items if i.is_system)
        extra = (f"\n{system_count} item(s) are outside your home directory and "
                 "need admin rights." if system_count else "")
        self.confirm(
            "Delete hunted files",
            f"Permanently delete {len(items)} item(s), "
            f"{human_bytes(sum(i.size for i in items))} total?{extra}",
            lambda: self._run_hunter_delete(items),
        )

    def _run_hunter_delete(self, items: list[leftovers.Leftover]) -> None:
        self._set_busy(True)
        paths = [i.path for i in items]

        def stage():
            return leftovers.delete_paths(paths, self.log)

        def done(res):
            deleted, freed, errors = res
            self._set_busy(False)
            history.add("leftovers", "hunter",
                        f"{deleted} item(s) deleted", freed)
            self.hunter_results.remove_paths(set(paths))
            self.set_status(f"Deleted {deleted} item(s), freed {human_bytes(freed)}"
                            + (f", {errors} error(s)" if errors else ""))

        run_async(stage, done, self._on_bg_error)

    # --- Junk Cleaner tab ---------------------------------------------------

    def _build_junk_tab(self) -> Gtk.Widget:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        page.set_margin_top(10)
        page.set_margin_start(10)
        page.set_margin_end(10)
        page.set_margin_bottom(10)

        intro = Gtk.Label(label="Clean caches, temp files, trash and old system logs. "
                                "Items marked [admin] need your password.")
        intro.set_xalign(0.0)
        page.append(intro)

        toolbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.junk_scan_btn = Gtk.Button(label="Scan")
        self.junk_scan_btn.connect("clicked", lambda *_: self._scan_junk())
        toolbar.append(self.junk_scan_btn)
        self.junk_clean_btn = Gtk.Button(label="Clean checked")
        self.junk_clean_btn.add_css_class("destructive-action")
        self.junk_clean_btn.connect("clicked", lambda *_: self._ask_clean_junk())
        toolbar.append(self.junk_clean_btn)
        self.junk_total_label = Gtk.Label(label="Press Scan to measure reclaimable space.")
        self.junk_total_label.set_xalign(1.0)
        toolbar.append(self.junk_total_label)
        page.append(toolbar)

        self.junk_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        junk_scroll = Gtk.ScrolledWindow()
        junk_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        junk_scroll.set_child(self.junk_box)
        junk_scroll.set_vexpand(True)
        page.append(junk_scroll)
        return page

    def _scan_junk(self) -> None:
        if self._busy:
            return
        self._set_busy(True)
        self.set_status("Scanning junk categories...")

        def stage():
            return [(cat, *cat.scan_safe()) for cat in junk.CATEGORIES]

        def done(results):
            self._set_busy(False)
            self._rebuild_junk_rows(results)
            total = sum(size for _cat, size, _count in results)
            self.junk_total_label.set_label(
                f"Total reclaimable: {human_bytes(total)}")
            self.set_status("Scan complete.")

        run_async(stage, done, self._on_bg_error)

    def _rebuild_junk_rows(self, results) -> None:
        child = self.junk_box.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self.junk_box.remove(child)
            child = nxt
        self.junk_rows = []
        for cat, size, count in results:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            row.set_margin_top(4)
            row.add_css_class("card")
            check = Gtk.CheckButton()
            vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
            title = f"{cat.label}" + ("  [admin]" if cat.admin else "")
            title_lbl = Gtk.Label(label=title)
            title_lbl.set_xalign(0.0)
            title_lbl.set_markup(f"<b>{esc(title)}</b>")
            detail_lbl = Gtk.Label(label=cat.detail)
            detail_lbl.set_xalign(0.0)
            detail_lbl.set_markup(
                f"<span foreground='grey'>{esc(cat.detail)}</span>")
            vbox.append(title_lbl)
            vbox.append(detail_lbl)
            size_lbl = Gtk.Label(label=human_bytes(size))
            size_lbl.set_xalign(1.0)
            count_lbl = Gtk.Label(label=f"{count} files")
            count_lbl.set_xalign(1.0)
            count_lbl.set_markup(
                f"<span foreground='grey'>{count} files</span>")
            right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
            right.append(size_lbl)
            right.append(count_lbl)
            row.append(check)
            row.append(vbox)
            row.append(right)
            self.junk_box.append(row)
            self.junk_rows.append({"cat": cat, "check": check})

    def _ask_clean_junk(self) -> None:
        if self._busy:
            return
        cats = [r["cat"] for r in self.junk_rows if r["check"].get_active()]
        if not cats:
            self.set_status("Nothing checked. Press Scan first, then tick categories.")
            return
        admin = any(c.admin for c in cats)
        extra = ("\nAdmin categories will ask for your password (pkexec)."
                 if admin else "")
        self.confirm(
            "Clean junk",
            f"Permanently delete the contents of {len(cats)} category(ies): "
            + ", ".join(c.id for c in cats) + "?" + extra,
            lambda: self._clean_junk(cats),
            yes_label="Clean",
        )

    def _clean_junk(self, cats) -> None:
        self._set_busy(True)
        self.set_status("Cleaning...")

        def stage():
            freed_total = 0
            for cat in cats:
                self.log(f"--- Cleaning {cat.id}: {cat.label}")
                freed = cat.clean(self.log)
                freed_total += freed
                history.add("junk", cat.id, cat.label, freed)
                self.log(f"--- {cat.id}: freed {human_bytes(freed)}")
            results = [(cat, *cat.scan_safe()) for cat in junk.CATEGORIES]
            return freed_total, results

        def done(res):
            freed_total, results = res
            self._set_busy(False)
            self._rebuild_junk_rows(results)
            total = sum(size for _c, size, _n in results)
            self.junk_total_label.set_label(f"Total reclaimable: {human_bytes(total)}")
            self.set_status(f"Cleaned {len(cats)} category(ies), "
                            f"freed {human_bytes(freed_total)}.")

        run_async(stage, done, self._on_bg_error)

    # --- Startup tab --------------------------------------------------------

    def _build_startup_tab(self) -> Gtk.Widget:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        page.set_margin_top(10)
        page.set_margin_start(10)
        page.set_margin_end(10)
        page.set_margin_bottom(10)

        intro = Gtk.Label(label="Programs that start automatically when you log in. "
                                "Toggle to enable/disable; system entries need admin rights.")
        intro.set_xalign(0.0)
        page.append(intro)

        toolbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        refresh = Gtk.Button(label="Refresh")
        refresh.connect("clicked", lambda *_: self._load_startup())
        toolbar.append(refresh)
        page.append(toolbar)

        self.startup_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_child(self.startup_box)
        scroll.set_vexpand(True)
        page.append(scroll)
        self._load_startup()
        return page

    def _load_startup(self) -> None:
        run_async(startup.list_items, self._startup_loaded, self._on_bg_error)

    def _startup_loaded(self, items: list[startup.StartupItem]) -> None:
        child = self.startup_box.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self.startup_box.remove(child)
            child = nxt
        self.startup_rows = []
        if not items:
            lbl = Gtk.Label(label="No startup items found.")
            lbl.set_xalign(0.0)
            self.startup_box.append(lbl)
            return
        for item in items:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            row.set_margin_top(4)
            row.add_css_class("card")
            sw = Gtk.Switch()
            sw.set_active(item.enabled)
            vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
            name_lbl = Gtk.Label(label=item.name)
            name_lbl.set_xalign(0.0)
            name_lbl.set_markup(f"<b>{esc(item.name)}</b>")
            vbox.append(name_lbl)
            if item.exec_cmd:
                exec_lbl = Gtk.Label(label=item.exec_cmd)
                exec_lbl.set_xalign(0.0)
                exec_lbl.set_ellipsize(Pango.EllipsizeMode.END)
                exec_lbl.set_markup(
                    f"<span foreground='grey' size='small'>{esc(item.exec_cmd)}</span>")
                vbox.append(exec_lbl)
            src_lbl = Gtk.Label(label=item.kind)
            src_lbl.set_xalign(1.0)
            src_lbl.set_markup(
                f"<span foreground='grey'>{esc(item.source)}</span>")
            row.append(sw)
            row.append(vbox)
            row.append(src_lbl)
            self.startup_box.append(row)
            self.startup_rows.append({"item": item, "switch": sw})
            self._connect_startup_switch(sw, item)
        self.set_status(f"{len(items)} startup item(s).")

    def _connect_startup_switch(self, sw: Gtk.Switch, item: startup.StartupItem) -> None:
        hid = [0]

        def on_state_set(widget, state):
            if getattr(widget, "_busy", False):
                return False
            widget._busy = True
            ok = startup.set_enabled(item, state, self.log)
            widget._busy = False
            if not ok:
                widget.handler_block(hid[0])
                widget.set_active(not state)
                widget.handler_unblock(hid[0])
                self.set_status(f"Could not change '{item.name}' — see log.")
            else:
                history.add("startup", item.name,
                            "enabled" if state else "disabled")
                self.set_status(f"{'Enabled' if state else 'Disabled'} {item.name}.")
            return False

        hid[0] = sw.connect("state-set", on_state_set)

    # --- History tab -------------------------------------------------------

    def _build_history_tab(self) -> Gtk.Widget:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        page.set_margin_top(10)
        page.set_margin_start(10)
        page.set_margin_end(10)
        page.set_margin_bottom(10)

        toolbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        refresh = Gtk.Button(label="Refresh")
        refresh.connect("clicked", lambda *_: self._rebuild_history())
        toolbar.append(refresh)
        self.history_clear = Gtk.Button(label="Clear history")
        self.history_clear.connect("clicked", lambda *_: self._ask_clear_history())
        toolbar.append(self.history_clear)
        self.history_total = Gtk.Label(label="")
        self.history_total.set_xalign(1.0)
        toolbar.append(self.history_total)
        page.append(toolbar)

        self.history_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_child(self.history_box)
        scroll.set_vexpand(True)
        page.append(scroll)
        self._rebuild_history()
        return page

    def _rebuild_history(self) -> None:
        child = self.history_box.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self.history_box.remove(child)
            child = nxt
        entries = history.load()
        self.history_total.set_label(
            f"{len(entries)} entries — total freed {human_bytes(history.total_freed())}")
        if not entries:
            lbl = Gtk.Label(label="No history yet. Uninstalls and cleanups are logged here.")
            lbl.set_xalign(0.0)
            self.history_box.append(lbl)
            return
        for e in entries:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            row.set_margin_top(3)
            row.add_css_class("card")
            vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
            top = Gtk.Label(label="")
            top.set_xalign(0.0)
            top.set_markup(
                f"<span foreground='grey'>{esc(e.when)}</span>  "
                f"<b>[{esc(e.kind)}]</b> {esc(e.target)}")
            vbox.append(top)
            if e.detail:
                det = Gtk.Label(label=e.detail)
                det.set_xalign(0.0)
                det.set_markup(
                    f"<span foreground='grey' size='small'>{esc(e.detail)}</span>")
                vbox.append(det)
            freed_lbl = Gtk.Label(label=human_bytes(e.bytes_freed) if e.bytes_freed else "")
            freed_lbl.set_xalign(1.0)
            row.append(vbox)
            row.append(freed_lbl)
            self.history_box.append(row)

    def _ask_clear_history(self) -> None:
        self.confirm("Clear history",
                     "Delete the whole action history? (Files already removed stay removed.)",
                     lambda: (history.clear(), self._rebuild_history(),
                              self.set_status("History cleared.")),
                     yes_label="Clear")


class SweepApp(Gtk.Application):

    def __init__(self, initial_tab: int = 0):
        super().__init__(application_id="local.sweep.app",
                         flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.window: MainWindow | None = None
        self.initial_tab = initial_tab

    def do_activate(self):
        if self.window is not None:
            self.window.present()
            return
        self.window = MainWindow(application=self, initial_tab=self.initial_tab)
        self.window.present()


def main() -> int:
    initial_tab = 0
    argv = list(sys.argv[1:])
    for i, arg in enumerate(argv):
        if arg == "--tab" and i + 1 < len(argv):
            try:
                initial_tab = max(0, min(4, int(argv[i + 1])))
            except ValueError:
                pass
            argv.pop(i + 1)
            argv.pop(i)
            break
    app = SweepApp(initial_tab=initial_tab)
    try:
        return app.run(argv)
    except Exception as exc:  # noqa: BLE001
        print(f"Sweep GUI failed to start: {exc}", file=sys.stderr)
        print("Hint: the CLI works without a display: python3 -m sweep.cli --help",
              file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())