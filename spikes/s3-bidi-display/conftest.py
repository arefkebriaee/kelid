import json
import os
import pathlib
import sys

import pytest

HERE = pathlib.Path(__file__).parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / ".deps"))  # python-bidi (reference implementation, dev only)


def load_corpus():
    data = json.loads((HERE / "corpus.json").read_text())
    return data["entries"]


CORPUS = load_corpus()


def text_of(e):
    return "".join(map(chr, e["cps"]))


@pytest.fixture(scope="session")
def qapp():
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(sys.argv)
    yield app


@pytest.fixture()
def viewer(qapp):
    from bidi_display import ValueViewer
    v = ValueViewer()
    v.resize(700, 400)
    yield v
    v.deleteLater()


def pytest_report_header(config):
    return f"QT_QPA_PLATFORM={os.environ.get('QT_QPA_PLATFORM')}"
