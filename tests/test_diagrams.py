import importlib.util
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_generator():
    spec = importlib.util.spec_from_file_location("make_diagrams", ROOT / "tools" / "make_diagrams.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_committed_diagrams_match_generator():
    rendered = load_generator().render_all()
    assert set(rendered) == {p.name for p in (ROOT / "docs" / "wiring").glob("*.svg")}
    for name, content in rendered.items():
        committed = (ROOT / "docs" / "wiring" / name).read_text(encoding="utf-8")
        assert committed.replace("\r\n", "\n") == content, (
            f"docs/wiring/{name} is stale; run python tools/make_diagrams.py"
        )
        root = ET.fromstring(content)
        assert root.tag == "{http://www.w3.org/2000/svg}svg"
