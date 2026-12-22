"""Opt-in desktop integration test. Uses only synthetic pixels and a temporary draft."""

import os
import time
from pathlib import Path
from unittest.mock import Mock

import pytest

pytestmark = pytest.mark.skipif(
    os.environ.get("TEST_WORKSHEET_UI") != "1", reason="requires a desktop with Tk"
)


def test_selecting_inline_preserves_other_choices_without_io(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import annotate as ui

    root = ui.create_window()
    root.attributes("-alpha", 0.0)
    try:
        render = Mock(return_value=(ui.tk.PhotoImage(width=300, height=400), False))
        monkeypatch.setattr(ui, "render", render)
        monkeypatch.setattr(ui, "FOLDER", tmp_path)
        monkeypatch.setattr(
            ui.messagebox, "showinfo", lambda *args: pytest.fail(str(args))
        )
        view = ui.Worksheet(root, ui.Study.empty(), "test")
        root.update()
        assert all(isinstance(widget, ui.tk.Listbox) for widget in view.fields.values())
        assert view.rows.master.master.winfo_reqheight() <= 660
        assert view.rows.master.master.winfo_reqwidth() <= 630
        view.region(ui.Region(page=1, box=[0, 0, 800, 800]))
        draft = tmp_path / "draft.json"
        saved = draft.read_bytes()
        choices = ("A", "bowel", "carcinoma", "present")
        start = time.perf_counter()
        for _ in range(25):
            for widget, value in zip(view.fields.values(), choices, strict=True):
                index = widget.get(0, "end").index(value)
                x, y, width, height = widget.bbox(index)
                for event in ("<ButtonPress-1>", "<ButtonRelease-1>"):
                    widget.event_generate(event, x=x + width // 2, y=y + height // 2)
                assert widget.curselection() == (index,)
                root.update()
        print(
            f"100 inline selections and event-loop flushes: {time.perf_counter() - start:.3f}s"
        )
        assert saved == draft.read_bytes()
        assert all(widget.winfo_ismapped() for widget in view.status_buttons.values())
        render.assert_called_once()
        view.add()
        assert view.case.facts[0].key() == choices
        assert all(not field.curselection() for field in view.fields.values())
        view.status_buttons["labeled"].invoke()
        assert ui.load_draft(tmp_path, "test").reports["DEV"].status == "labeled"
        assert view.status.get() == "labeled"
        view.rows.selection_set(0)
        view.remove()
        assert not view.case.facts
        assert view.status.get() == "draft"
        render.assert_called_once()
    finally:
        root.destroy()


def test_drag_cannot_cross_pages_or_be_replayed(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import annotate as ui

    root = ui.create_window()
    root.attributes("-alpha", 0.0)
    try:
        monkeypatch.setattr(ui, "FOLDER", tmp_path)
        monkeypatch.setattr(
            ui,
            "render",
            Mock(return_value=(ui.tk.PhotoImage(width=300, height=400), False)),
        )
        view = ui.Worksheet(root, ui.Study.empty(), "pin")
        event = Mock(x=10, y=20)
        view.drag(event)
        view.end(event)
        view.start(event)
        view.show("H1", 2)
        view.end(Mock(x=200, y=250))
        assert not view.case.regions
        view.start(event)
        view.end(Mock(x=100, y=120))
        saved = view.case.regions.copy()
        view.end(Mock(x=210, y=250))
        assert saved and view.case.regions == saved
    finally:
        root.destroy()
