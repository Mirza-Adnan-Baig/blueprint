"""Message times always visible: the custom.css rule (0.4.3)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import apply_branding  # noqa: E402


def _package(tmp_path: Path) -> Path:
    for folder in ("frontend/static", "static"):
        (tmp_path / folder).mkdir(parents=True)
        (tmp_path / folder / "custom.css").write_text("", encoding="utf-8")
    return tmp_path


def test_rule_is_written_once_and_kept_on_rerun(tmp_path):
    package = _package(tmp_path)
    assert apply_branding.apply_css(package) == 2
    assert apply_branding.apply_css(package) == 0
    css = (package / "static" / "custom.css").read_text(encoding="utf-8")
    assert css.count("time.hover-reveal") == 1 and "opacity: 1 !important" in css


def test_own_css_stays_and_restore_removes_only_ours(tmp_path):
    package = _package(tmp_path)
    (package / "static" / "custom.css").write_text("body { color: red; }\n", encoding="utf-8")
    apply_branding.apply_css(package)
    assert "color: red" in (package / "static" / "custom.css").read_text(encoding="utf-8")
    apply_branding.remove_css(package)
    assert (package / "static" / "custom.css").read_text(encoding="utf-8") == "body { color: red; }\n"
    assert (package / "frontend" / "static" / "custom.css").read_text(encoding="utf-8") == ""
