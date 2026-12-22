from pathlib import Path
from unittest.mock import Mock

import pytest


@pytest.mark.parametrize(
    "stage,error",
    [
        ("protocol", OSError),
        ("protocol", ValueError),
        ("freeze", FileExistsError),
        ("verify", ValueError),
    ],
)
def test_freeze_errors_keep_window_open(monkeypatch, tmp_path, stage, error):
    pytest.importorskip("tkinter")
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import annotate as ui

    view = ui.Worksheet.__new__(ui.Worksheet)
    view.window = Mock()
    view.study = ui.Study(
        reports={key: ui.Case(status="no_section") for key in ui.PAGES}
    )
    view.pin = "pin"
    monkeypatch.setattr(ui, "FOLDER", tmp_path)
    for name in ("protocol", "freeze", "verify"):
        monkeypatch.setattr(
            ui,
            name,
            Mock(
                return_value="pin",
                side_effect=error("sensitive") if stage == name else None,
            ),
        )
    dialog = Mock()
    dialog.askyesno.return_value = True
    monkeypatch.setattr(ui, "messagebox", dialog)
    view.finish()
    dialog.showerror.assert_called_once()
    assert "sensitive" not in str(dialog.showerror.call_args)
    view.window.destroy.assert_not_called()
