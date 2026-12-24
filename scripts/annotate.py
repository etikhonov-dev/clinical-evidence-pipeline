"""One local reviewer. Poppler renders a single page in memory. No OCR or network."""

import argparse
import os
import subprocess
import sys
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from typing import get_args

from pydantic import ValidationError

from clinical_evidence.evaluation.annotation import (
    PAGES,
    PARTS,
    Case,
    Fact,
    Region,
    Study,
    freeze,
    load_draft,
    normalized_box,
    protocol,
    save_draft,
    sources,
    verify,
)

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / ".local/annotation-v1"


def create_window():
    # uv's relocatable macOS Python can search the build host for its Tcl scripts.
    for family, version in (("tcl", tk.TclVersion), ("tk", tk.TkVersion)):
        library = Path(sys.base_prefix) / "lib" / f"{family}{version}"
        if library.is_dir():
            os.environ.setdefault(f"{family.upper()}_LIBRARY", str(library))
    return tk.Tk()


def render(path, page, height):
    result = subprocess.run(
        [
            "pdftoppm",
            "-f",
            str(page),
            "-l",
            str(page),
            "-singlefile",
            "-scale-to-y",
            str(height),
            "-scale-to-x",
            "-1",
            "-png",
            str(path),
        ],
        capture_output=True,
        timeout=30,
        check=True,
    )
    return tk.PhotoImage(data=result.stdout), bool(result.stderr)


def choices(parent, title, values, width):
    """Keep the choices on the page, avoiding a popup and its modal input grab."""
    column = ttk.Frame(parent)
    column.pack(side="left", fill="both", expand=True, padx=1)
    ttk.Label(column, text=title, font=("Helvetica", 13, "bold")).pack(anchor="w")
    box = tk.Listbox(
        column,
        height=6,
        width=width,
        exportselection=False,
        activestyle="none",
        font=("Helvetica", 13),
        selectmode="browse",
    )
    box.insert("end", *values)
    if len(values) > 6:
        bar = ttk.Scrollbar(column, command=box.yview)
        bar.pack(side="right", fill="y")
        box.configure(yscrollcommand=bar.set)
    box.pack(fill="both", expand=True)
    return box


class Worksheet:
    def __init__(self, window, study, pin):
        self.window, self.study, self.pin = window, study, pin
        self.key = None
        self.anchor = None
        window.title("Pathology review   •   Inline choices   •   Private draft")
        window.geometry("1140x720")
        window.minsize(920, 660)
        side = ttk.Frame(window, padding=12)
        side.pack(side="right", fill="y")
        self.title = ttk.Label(side, font=("Helvetica", 17, "bold"))
        self.title.pack(anchor="w")
        self.summary = ttk.Label(side)
        self.summary.pack(anchor="w")
        nav = ttk.Frame(side)
        nav.pack(fill="x")
        for key in PAGES:
            ttk.Button(
                nav, text=key, width=5, command=lambda k=key: self.show(k, 1)
            ).pack(side="left")
        pages = ttk.Frame(side)
        pages.pack(fill="x")
        for name, action in [
            ("Previous", lambda: self.show(self.key, self.page - 1)),
            ("Next", lambda: self.show(self.key, self.page + 1)),
            ("Fit / Zoom", self.zoom),
        ]:
            ttk.Button(pages, text=name, command=action).pack(side="left")
        ttk.Label(
            side,
            text="1   Box the final diagnosis section once per page",
            font=("Helvetica", 14, "bold"),
        ).pack(anchor="w", pady=(8, 0))
        self.info = ttk.Label(side)
        self.info.pack(anchor="w")
        ttk.Button(
            side, text="Clear this page’s region", command=lambda: self.region(None)
        ).pack(anchor="w")
        ttk.Label(
            side, text="2   Add a fact from this page", font=("Helvetica", 14, "bold")
        ).pack(anchor="w", pady=(8, 0))
        ttk.Label(
            side,
            text="Use A only for a specimen labeled A. Otherwise use its label or unmarked.",
        ).pack(anchor="w")
        fields = ttk.Frame(side)
        fields.pack(fill="x")
        self.fields = {"part": choices(fields, "Part", PARTS, 10)}
        for name, title, width in [
            ("specimen", "Specimen", 12),
            ("finding", "Finding", 19),
            ("assertion", "Assertion", 16),
        ]:
            values = get_args(Fact.model_fields[name].annotation)
            self.fields[name] = choices(fields, title, values, width)
        actions = ttk.Frame(side)
        actions.pack(fill="x")
        ttk.Button(actions, text="Add fact", command=self.add).pack(side="left")
        ttk.Button(actions, text="Remove selected", command=self.remove).pack(
            side="left"
        )
        results = ttk.Frame(side)
        results.pack(fill="both", expand=True)
        self.rows = tk.Listbox(results, height=5, width=52, exportselection=False)
        scroll = ttk.Scrollbar(results, command=self.rows.yview)
        scroll.pack(side="right", fill="y")
        self.rows.config(yscrollcommand=scroll.set)
        self.rows.pack(fill="both", expand=True)
        ttk.Label(
            side, text="3   Finish this report", font=("Helvetica", 14, "bold")
        ).pack(anchor="w", pady=(8, 0))
        self.status = tk.StringVar(master=window)
        self.status_buttons = {}
        options = ttk.Frame(side)
        options.pack(fill="x")
        for i, status in enumerate(get_args(Case.model_fields["status"].annotation)):
            button = ttk.Radiobutton(
                options,
                text=status,
                value=status,
                variable=self.status,
                command=lambda s=status: self.update(status=s),
            )
            button.grid(row=i // 3, column=i % 3, sticky="w", padx=(0, 12))
            self.status_buttons[status] = button
        ttk.Label(side, text="Changes save locally. Edits reopen the report.").pack(
            anchor="w"
        )
        ttk.Button(side, text="Review and freeze all four", command=self.finish).pack(
            fill="x", pady=6
        )
        self.canvas = c = tk.Canvas(
            window, bg="#354451", highlightthickness=0, cursor="crosshair"
        )
        for orient, edge, fill in [
            ("vertical", "right", "y"),
            ("horizontal", "bottom", "x"),
        ]:
            axis = "y" if orient == "vertical" else "x"
            bar = ttk.Scrollbar(
                window, orient=orient, command=getattr(c, axis + "view")
            )
            bar.pack(side=edge, fill=fill)
            c.configure(**{axis + "scrollcommand": bar.set})
        c.pack(fill="both", expand=True)
        c.bind("<ButtonPress-1>", self.start)
        c.bind("<B1-Motion>", self.drag)
        c.bind("<ButtonRelease-1>", self.end)
        c.bind("<MouseWheel>", lambda e: c.yview_scroll(-e.delta, "units"))
        self.large = False
        key = next((k for k, v in study.reports.items() if v.status == "draft"), "DEV")
        self.show(key, 1)

    def zoom(self):
        self.large = not self.large
        self.show(self.key, self.page)

    def show(self, key, page):
        self.anchor = None
        self.canvas.delete("drag")
        if not 1 <= page <= PAGES[key]:
            return
        try:
            image, warning = render(
                sources(ROOT)[key][0], page, 1500 if self.large else 625
            )
        except (OSError, tk.TclError, subprocess.SubprocessError):
            messagebox.showerror(
                "Rendering failed",
                "Check Poppler and the source. Stop review if the page is incomplete.",
            )
            if self.key is None:
                self.window.destroy()
            return
        self.key, self.page, self.image, self.warning = key, page, image, warning
        self.size = image.width(), image.height()
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, image=image, anchor="nw")
        self.canvas.configure(scrollregion=(0, 0, *self.size))
        self.canvas.yview_moveto(0)
        self.canvas.xview_moveto(0)
        self.refresh()

    def refresh(self):
        self.case = self.study.reports[self.key]
        self.title.config(
            text=f"{self.key}    ·    Page {self.page} of {PAGES[self.key]}"
        )
        done = [k for k, c in self.study.reports.items() if c.status != "draft"]
        self.summary.config(text="Reviewed   " + (", ".join(done) or "0 of 4"))
        self.status.set(self.case.status)
        self.canvas.delete("roi")
        region = next((r for r in self.case.regions if r.page == self.page), None)
        if region:
            coords = [
                n * s / 1000 for n, s in zip(region.box, self.size * 2, strict=True)
            ]
            self.canvas.create_rectangle(
                *coords, outline="#008d79", width=3, tags="roi"
            )
        self.info.config(
            text=("Marked" if region else "No region")
            + ("   •   Render warning, check visually" if self.warning else "")
        )
        self.rows.delete(0, "end")
        for fact in self.case.facts:
            self.rows.insert("end", f"p{fact.page}   " + " / ".join(fact.key()))
        for box in self.fields.values():
            box.selection_clear(0, "end")
            box.yview_moveto(0)

    def point(self, e):
        return self.canvas.canvasx(e.x), self.canvas.canvasy(e.y)

    def start(self, e):
        self.anchor = self.point(e)

    def drag(self, e):
        if self.anchor is None:
            return
        self.canvas.delete("drag")
        self.canvas.create_rectangle(
            *self.anchor, *self.point(e), outline="#d86c16", width=2, tags="drag"
        )

    def end(self, e):
        self.canvas.delete("drag")
        if self.anchor is None:
            return
        anchor, self.anchor = self.anchor, None
        box = normalized_box(anchor, self.point(e), self.size)
        if box[2] - box[0] > 4 and box[3] - box[1] > 4:
            self.region(Region(page=self.page, box=box))

    def region(self, region):
        others = [r for r in self.case.regions if r.page != self.page]
        self.update(regions=others + ([region] if region else []))

    def add(self):
        if not all(b.curselection() for b in self.fields.values()):
            return messagebox.showinfo("Incomplete", "Select all four fields.")
        fact = Fact(
            page=self.page,
            **{k: b.get(b.curselection()[0]) for k, b in self.fields.items()},
        )
        self.update(facts=[*self.case.facts, fact])

    def remove(self):
        if selected := self.rows.curselection():
            self.update(
                facts=[v for i, v in enumerate(self.case.facts) if i != selected[0]]
            )

    def update(self, **changes):
        try:
            case = Case.model_validate(
                {**self.case.model_dump(), "status": "draft", **changes}
            )
            updated = Study(reports={**self.study.reports, self.key: case})
            save_draft(FOLDER, updated, self.pin)
            self.study = updated
        except ValidationError as error:
            messagebox.showinfo(
                "Check this report", error.errors(include_input=False)[0]["msg"]
            )
        except OSError:
            messagebox.showerror(
                "Draft unchanged",
                "Cannot save. Check permissions or a previous freeze.",
            )
        self.refresh()

    def finish(self):
        try:
            self.study.complete()
        except ValueError as error:
            return messagebox.showinfo("Review incomplete", str(error))
        counts = "\n".join(
            f"{k}    {c.status}    {len(c.facts)} facts"
            for k, c in self.study.reports.items()
        )
        if messagebox.askyesno(
            "Freeze reference?",
            counts
            + "\n\nI reviewed all pages against the originals before seeing holdout predictions. Lock this version?",
        ):
            try:
                if protocol(ROOT) != self.pin:
                    raise ValueError("protocol changed")
                freeze(FOLDER, self.study, self.pin)
                verify(FOLDER, self.pin)
            except (OSError, ValueError, KeyError):
                return messagebox.showerror(
                    "Reference unverified",
                    "Check inputs, permissions and any existing freeze. Preserve the draft and run verification before retrying.",
                )
            messagebox.showinfo(
                "Verified", "Reference frozen locally. Only share completion status."
            )
            self.window.destroy()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["check", "review", "verify"])
    args = parser.parse_args()
    os.umask(0o077)
    pin = protocol(ROOT)
    if args.action == "verify" or (FOLDER / "frozen.json").exists():
        if not (FOLDER / "frozen.json").exists():
            raise SystemExit("No frozen reference. Complete review first.")
        verify(FOLDER, pin)
        print("Verified frozen reference for DEV and H1–H3.")
        return
    print("Four input hashes verified. No frozen labels yet.")
    if args.action == "review":
        FOLDER.mkdir(mode=0o700, exist_ok=True)
        study = load_draft(FOLDER, pin)
        window = create_window()
        Worksheet(window, study, pin)
        window.mainloop()


if __name__ == "__main__":
    main()
