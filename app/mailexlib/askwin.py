"""The "Find by question" window: describe a message, get it back.

Only ever opened while the optional AI is switched on. The work is in
askmail.py; this is the box to type in, the list of what was found and a
reading pane. Nothing is sent until Find is pressed, and the window says
first where the question and the excerpts go and how much there is.
"""
from __future__ import annotations

import queue
import re
import threading
from typing import Callable, List, Optional

from . import aiassist, askmail
from .indexer import Hit, human_size

EXAMPLES = ("For example: the email giving me a pay rise  /  extract all the PDF attachments from any email mentioning "
            "payslips  /  all emails from sam@example.org last year  /  summarise the thread about the office move")


class FindWindow:
    """parent: a Tk widget. ix: the Indexer. on_open(hits, first, question)
    shows messages in the main window. stale: names of open mailboxes that
    are not (fully) in the index; on_index() starts indexing them."""

    def __init__(self, parent, app_name: str, ai_path: str, palette: dict, ix, on_open: Callable,
                 ui_font: Optional[str] = None, stale: Optional[List[str]] = None, on_index: Optional[Callable] = None,
                 ask: Optional[Callable] = None, on_save: Optional[Callable] = None,
                 on_export: Optional[Callable] = None):
        import tkinter as tk
        from tkinter import ttk
        self.tk, self.ttk = tk, ttk
        self.app_name, self.c, self.ix, self.on_open = app_name, palette, ix, on_open
        self.on_save, self.on_export = on_save, on_export     # (hits, types, question) and (hits, question)
        self._skip_select = False
        self.cfg = aiassist.load(ai_path)
        self.finder = askmail.Finder(self.cfg, ix, ask=ask)
        self.out: Optional[askmail.Outcome] = None
        self.items: dict = {}                 # tree iid -> Found
        self.busy = False
        self.closed = False
        self.showing_sent = False
        self.cancel = threading.Event()
        self.inbox: "queue.Queue" = queue.Queue()

        win = self.win = aiassist._toplevel(parent, f"{app_name} - find by question", "1120x720", palette)
        win.minsize(1000, 520)
        top = ttk.Frame(win, padding=(14, 12, 14, 4))
        top.pack(fill="x")
        where, leaves = aiassist.destination(self.cfg)
        ttk.Label(top, text=where, style="Warn.TLabel" if leaves else "Good.TLabel", wraplength=940,
                  justify="left").pack(anchor="w")
        try:
            st = ix.stats()
            size = (f"Looks through the {st['messages']:,} messages in the index ({st['sources']} "
                    f"mailbox{'es' if st['sources'] != 1 else ''}). ")
        except Exception:  # noqa: BLE001
            size = ""
        ttk.Label(top, text=size + askmail.cost_line(self.cfg), style="Dim.TLabel", wraplength=940,
                  justify="left").pack(anchor="w", pady=(4, 0))
        if stale:
            row = ttk.Frame(top)
            row.pack(anchor="w", fill="x", pady=(6, 0))
            names = ", ".join(stale[:3]) + ("…" if len(stale) > 3 else "")
            ttk.Label(row, text=f"Not fully indexed, so not fully searched: {names}.", style="Warn.TLabel").pack(side="left")
            if on_index:
                ttk.Button(row, text="Index now", command=lambda: (self.close(), on_index())).pack(side="left", padx=(8, 0))

        ask_row = ttk.Frame(win, padding=(14, 8, 14, 0))
        ask_row.pack(fill="x")
        ttk.Label(ask_row, text="Describe a message to find, or say what to do with the ones that match",
                  style="Field.TLabel").pack(anchor="w")
        line = ttk.Frame(ask_row)
        line.pack(fill="x", pady=(2, 0))
        self.q_var = tk.StringVar()
        self.q = ttk.Entry(line, textvariable=self.q_var)
        self.q.pack(side="left", fill="x", expand=True)
        self.q.bind("<Return>", lambda _e: self.find())
        self.btn_find = ttk.Button(line, text="Find", style="Accent.TButton", command=self.find)
        self.btn_find.pack(side="left", padx=(8, 0))
        self.btn_stop = ttk.Button(line, text="Stop", command=self.cancel.set)
        self.btn_stop.pack(side="left", padx=(6, 0))
        self.plan_lbl = ttk.Label(ask_row, text=EXAMPLES, style="Dim.TLabel", wraplength=940, justify="left")
        self.plan_lbl.pack(anchor="w", pady=(4, 0))

        foot = ttk.Frame(win, padding=(14, 4, 14, 12))
        foot.pack(side="bottom", fill="x")
        says = ttk.Frame(win, padding=(14, 6, 14, 0))
        says.pack(side="bottom", fill="x")
        self.status = ttk.Label(says, text="Nothing has been sent.", style="Dim.TLabel", wraplength=1060, justify="left")
        self.status.pack(anchor="w")
        ttk.Button(foot, text="Close", command=self.close).pack(side="right")
        self.btn_sent = ttk.Button(foot, text="What was sent", command=self.toggle_sent)
        self.btn_sent.pack(side="right", padx=(0, 6))
        self.btn_more = ttk.Button(foot, text="Look further", command=self.further)
        self.btn_more.pack(side="right", padx=(0, 6))
        self.btn_open = ttk.Button(foot, text="Open in the main window", command=self.open_selected)
        self.btn_open.pack(side="right", padx=(0, 6))
        self.btn_sum = ttk.Button(foot, text="Summarise", command=self.summarise)
        self.btn_sum.pack(side="right", padx=(0, 6))
        self.btn_export = ttk.Button(foot, text="Export messages…", command=self.export_messages)
        self.btn_export.pack(side="right", padx=(0, 6))
        self.btn_save = ttk.Button(foot, text="Save attachments…", command=self.save_attachments)
        self.btn_save.pack(side="right", padx=(0, 6))

        pane = ttk.Panedwindow(win, orient="vertical")
        pane.pack(fill="both", expand=True, padx=14, pady=(8, 0))
        upper = ttk.Frame(pane)
        cols = ("pick", "date", "from", "subject", "why")
        self.list = ttk.Treeview(upper, columns=cols, show="headings", selectmode="extended", height=9)
        for c, (text, width, stretch) in {"pick": ("Pick", 44, False), "date": ("Date", 96, False), "from": ("From", 170, False),
                                          "subject": ("Subject", 250, True), "why": ("Why / matching text", 380, True)}.items():
            self.list.heading(c, text=text)
            self.list.column(c, width=width, minwidth=30, stretch=stretch, anchor="center" if c == "pick" else "w")
        sb = ttk.Scrollbar(upper, orient="vertical", command=self.list.yview)
        self.list.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.list.pack(side="left", fill="both", expand=True)
        self.list.tag_configure("pick", foreground=palette.get("accent", "#5050c0"))
        self.list.bind("<<TreeviewSelect>>", self._on_select)
        self.list.bind("<Double-1>", lambda _e: self.open_selected())
        for ev in ("<Button-1>", "<Key>"):
            self.list.bind(ev, lambda _e: setattr(self, "_skip_select", False), add="+")
        pane.add(upper, weight=2)
        lower = ttk.Frame(pane)
        self.view = tk.Text(lower, wrap="word", relief="flat", padx=12, pady=10, state="disabled", height=10)
        if ui_font:
            self.view.configure(font=(ui_font, 11))
        aiassist._style_text(self.view, palette)
        vsb = ttk.Scrollbar(lower, orient="vertical", command=self.view.yview)
        self.view.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        self.view.pack(side="left", fill="both", expand=True)
        self.view.tag_configure("k", foreground=palette.get("dim", "#808080"))
        self.view.tag_configure("h", foreground=palette.get("accent", "#5050c0"), spacing1=8, spacing3=4)
        self.view.tag_configure("hit", foreground=palette.get("accent", "#5050c0"), underline=True)
        self.view.tag_configure("bad", foreground=palette.get("bad", "#c02020"))
        pane.add(lower, weight=3)

        ok, why = aiassist.ready(self.cfg)
        self.ready = ok
        if not ok:
            self._show_text([(why + " (File > Optional AI…)\n", "bad")])
        self._buttons()
        win.protocol("WM_DELETE_WINDOW", self.close)
        win.bind("<Escape>", lambda _e: self.close())
        win.after(60, self._pump)
        self.q.focus_set()

    # ------------------------------------------------------------- plumbing
    def _buttons(self):
        idle = self.ready and not self.busy
        self.btn_find.configure(state="normal" if idle else "disabled")
        self.btn_stop.configure(state="normal" if self.busy else "disabled")
        more = self.out.more if self.out else 0
        self.btn_more.configure(state="normal" if (idle and more) else "disabled",
                                text=f"Look further ({more:,} more)" if more else "Look further")
        self.btn_open.configure(state="normal" if (self.items and not self.busy) else "disabled")
        act = "normal" if (self.items and not self.busy) else "disabled"
        types = self.out.plan.types if self.out else []
        kind = ("/".join(t.upper() for t in types[:2]) + " ") if types else ""
        self.btn_save.configure(state=act if self.on_save else "disabled", text=f"Save {kind}attachments…")
        self.btn_export.configure(state=act if self.on_export else "disabled")
        self.btn_sum.configure(state=act if self.ready else "disabled")
        self.btn_sent.configure(state="normal" if (self.out and self.out.sent and not self.busy) else "disabled",
                                text="Back to the message" if self.showing_sent else "What was sent")

    def _show_text(self, pieces):
        self.view.configure(state="normal")
        self.view.delete("1.0", "end")
        for text, tag in pieces:
            self.view.insert("end", text, (tag,) if tag else ())
        self.view.configure(state="disabled")
        self.view.see("1.0")

    def _run(self, job):
        self.busy = True
        self.cancel.clear()
        self.showing_sent = False
        self._buttons()
        cancel = self.cancel

        def work():
            try:
                self.inbox.put(("done", job(lambda t: self.inbox.put(("stage", t)), cancel)))
            except Exception as e:  # noqa: BLE001
                self.inbox.put(("error", str(e)))
        threading.Thread(target=work, daemon=True).start()

    def _pump(self):
        if self.closed:
            return
        try:
            while True:
                kind, val = self.inbox.get_nowait()
                if kind == "stage":
                    self.status.configure(text=val, style="Dim.TLabel")
                elif kind == "done":
                    self.busy = False
                    self._render(val)
                elif kind == "error":
                    self.busy = False
                    self._show_text([(val + "\n", "bad")])
                    self.status.configure(text="That did not work.", style="Bad.TLabel")
                    self._buttons()
        except queue.Empty:
            pass
        self.win.after(60, self._pump)

    # -------------------------------------------------------------- actions
    def find(self):
        text = self.q_var.get().strip()
        if not text or self.busy or not self.ready:
            return
        self.list.delete(*self.list.get_children(""))
        self.items.clear()
        self.out = None
        self._show_text([])
        self.plan_lbl.configure(text="")
        self._run(lambda stage, cancel: self.finder.find(text, stage=stage, cancel=cancel))

    def further(self):
        if self.busy or not self.out or not self.out.more:
            return
        self._run(lambda stage, cancel: self.finder.further(stage=stage, cancel=cancel))

    def _render(self, out: askmail.Outcome):
        self.out = out
        self._skip_select = False
        self.list.delete(*self.list.get_children(""))
        self.items.clear()
        if out.plan.terms:
            self.plan_lbl.configure(text=out.plan.describe())
        first = None
        for i, f in enumerate(out.items):
            h = f.hit
            iid = f"r{i}"
            self.list.insert("", "end", iid=iid, tags=("pick",) if f.picked else (), values=(
                "yes" if f.picked else "", askmail.when(h.ts), h.sender or h.sender_email, h.subject or "(no subject)",
                self._why(out, f)))
            self.items[iid] = f
            first = first or iid
        picks = len(out.picks)
        seen = sum(1 for f in out.items if f.shown)
        if out.every:
            n = len(out.items)
            head = f"{n:,} message{'s' if n != 1 else ''} listed." if n else "Nothing found."
        elif picks:
            head = f"{picks} message{'s' if picks != 1 else ''} picked out of {seen} the model was shown."
        elif out.items:
            head = f"Nothing picked out of the {seen} the model was shown."
        else:
            head = "Nothing found."
        bits = [head] + out.notes + [out.spent()]
        self.status.configure(text=" ".join(b for b in bits if b),
                              style="Good.TLabel" if picks else "Warn.TLabel")
        if out.summary:
            self._show_text([("Summary of " + out.summary_of + "\n", "h"), (out.summary + "\n", "")])
            if first and not out.every:
                self._skip_select = True          # keep the summary on screen when the row is selected
                self.list.selection_set(first)
                self.list.see(first)
        elif first and not out.every:
            self.list.selection_set(first)
            self.list.see(first)
        elif first:
            self._show_text([(head + "\n", "h"), ("Select a message to read it. The buttons below act on every message "
                                                  "listed, or on the ones you select when you select two or more.\n", "")])
        else:
            self._show_text([(" ".join(out.notes) + "\n", "")])
        self._buttons()

    def _why(self, out: askmail.Outcome, f) -> str:
        if f.picked and f.why:
            return f.why
        if out.every and out.plan.save == "attachments":
            return f.hit.att_names
        return f.text[:200] or f.hit.att_names

    def _chosen(self) -> list:
        """The messages a button acts on: the selected rows. When every match
        is listed that means all of them unless two or more are selected;
        otherwise, with nothing selected, the model's picks."""
        chosen = [self.items[i] for i in self.list.selection() if i in self.items]
        if self.out is not None and self.out.every and len(chosen) < 2:
            chosen = list(self.items.values())
        elif not chosen:
            chosen = [f for f in self.items.values() if f.picked]
        return chosen

    def save_attachments(self):
        if self.busy or not self.items or not self.on_save:
            return
        chosen = self._chosen()
        if chosen:
            self.on_save([f.hit for f in chosen], list(self.out.plan.types) if self.out else [],
                         self.out.question if self.out else "")

    def export_messages(self):
        if self.busy or not self.items or not self.on_export:
            return
        chosen = self._chosen()
        if chosen:
            self.on_export([f.hit for f in chosen], self.out.question if self.out else "")

    def summarise(self):
        """One selected message: the conversation it belongs to. Several: those messages."""
        if self.busy or not self.items or not self.ready:
            return
        sel = [self.items[i] for i in self.list.selection() if i in self.items]
        if not sel and not (self.out and self.out.every):
            sel = [f for f in self.items.values() if f.picked][:1]
        if not sel:
            self.status.configure(text="Select the message, or the messages, to summarise first.", style="Warn.TLabel")
            return
        hits = [f.hit for f in sel]
        self._run(lambda stage, cancel: self.finder.summarise(hits, len(hits) == 1, stage=stage, cancel=cancel))

    def _on_select(self, _e=None):
        if self.busy:
            return
        if self._skip_select:             # a summary is on screen: it stays until the list is clicked
            return
        sel = self.list.selection()
        if len(sel) != 1 or sel[0] not in self.items:
            return
        self.showing_sent = False
        self._buttons()
        f = self.items[sel[0]]
        h: Hit = f.hit
        pieces = [((h.subject or "(no subject)") + "\n", "h")]
        sender = h.sender + (f" <{h.sender_email}>" if h.sender_email and h.sender_email.lower() not in h.sender.lower() else "")
        for key, val in (("From", sender), ("To", h.recipients), ("Date", askmail.when(h.ts, long=True)),
                         ("In", f"{h.source_name} / {h.folder}"),
                         ("Attachments", h.att_names if h.att_count else ""), ("Size", human_size(h.size))):
            if val:
                pieces += [(f"{key}  ", "k"), (val + "\n", "")]
        if f.picked and f.why:
            pieces += [("Why  ", "k"), (f.why + "\n", "")]
        try:
            row = self.ix.message_text(h.id)
            body = (row["body"] if row is not None else "") or ""
        except Exception as exc:  # noqa: BLE001
            body = f"(the text could not be read from the index: {exc})"
        pieces.append(("\n", ""))
        words = askmail.plan_words(self.out.plan) if self.out else []
        body = body[:60_000]
        if words:
            pat = re.compile(r"(?<![^\W_])(" + "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True)) + r")\w*",
                             re.I | re.U)
            pos = 0
            for m in pat.finditer(body):
                pieces.append((body[pos:m.start()], ""))
                pieces.append((m.group(0), "hit"))
                pos = m.end()
            pieces.append((body[pos:], ""))
        else:
            pieces.append((body, ""))
        self._show_text(pieces)
        if words:
            rng = self.view.tag_nextrange("hit", "1.0")
            if rng:
                self.view.see(rng[0])

    def open_selected(self):
        if self.busy or not self.items:
            return
        chosen = [self.items[i] for i in self.list.selection() if i in self.items]
        if not chosen:
            chosen = [f for f in self.items.values() if f.picked]
        if not chosen:
            return
        self.on_open([f.hit for f in chosen], chosen[0].hit, self.out.question if self.out else "")

    def toggle_sent(self):
        if self.busy or not self.out:
            return
        self.showing_sent = not self.showing_sent
        if self.showing_sent:
            pieces = []
            for title, text in self.out.sent:
                pieces += [(title.upper() + "\n", "h"), (text + "\n\n", "")]
            self._show_text(pieces)
        elif self._skip_select and self.out.summary:
            self._show_text([("Summary of " + self.out.summary_of + "\n", "h"), (self.out.summary + "\n", "")])
        else:
            self._show_text([])
            self._on_select()
        self._buttons()

    def close(self):
        self.cancel.set()
        self.closed = True
        try:
            self.win.destroy()
        except Exception:  # noqa: BLE001
            pass
