"""The real Pub/Sub window: states at normal and minimum size, and a flood (FR-PUB-005) against the throwaway Redis."""
import os
import socket
import subprocess
import sys
import time
import uuid

import pytest
from PySide6.QtCore import QEventLoop, Qt, QTimer
from PySide6.QtWidgets import QApplication

from kelid.services.command_log import CommandLog
from kelid.domain.profile import ConnectionProfile
from kelid.domain.pubsub import CHANNEL, Inbox, message
from kelid.services.pubsub_session import Event, PubSubSession
from kelid.ui import theme
from kelid.ui.pubsub_presenter import PubSubPresenter
from kelid.ui.pubsub_view import PubSubView
from test_pubsub import Fake

SHOTS = os.environ.get("KELID_SHOTS", "")
PORT = 6391
LONG = os.environ.get("KELID_PUBSUB_LONG") == "1"


@pytest.fixture(scope="module")
def app():
    a = QApplication.instance() or QApplication([])
    a.setStyleSheet(theme.QSS)
    return a


def pump(app, seconds=0.1):
    loop = QEventLoop()
    QTimer.singleShot(int(seconds * 1000), loop.quit)
    loop.exec()


def window(session, size=(960, 640)):
    v = PubSubView()
    p = PubSubPresenter(v, session, ConnectionProfile(name="stage-cache", host="127.0.0.1", port=PORT, env="stage"))
    v.set_presenter(p)
    p.on_opened()
    v.resize(*size)
    v.show()
    return v, p


def shot(view, name):
    if SHOTS:
        view.grab().save(os.path.join(SHOTS, f"pubsub-{name}.png"))


@pytest.mark.parametrize("size", [(960, 640), theme.MIN_PUBSUB_WINDOW], ids=["normal", "minimum"])
def test_states(app, size):
    tag = f"{size[0]}"
    s = Fake()
    s.inbox = Inbox()
    v, p = window(s, size)
    pump(app)
    shot(v, f"empty-{tag}")
    v.name.setText("orders")
    v.name.returnPressed.emit()
    v.kind.setCurrentIndex(1)
    v.name.setText("user:*")
    v.subscribe_btn.click()
    s.queue = [Event("subscribed", CHANNEL, b"orders"), Event("subscribed", "pattern", b"user:*")]
    for i in range(40):
        s.inbox.put(message(b"orders", b'{"id": %d, "total": 12.5}' % i) if i % 2 else
                    message(f"user:{i}".encode(), "سلام".encode(), b"user:*"))
    pump(app)
    assert v.model.rowCount() == 40 and v.subs.count() == 2
    v.presenter.on_row_selected(39)
    v.table.selectRow(39)
    v.modes["json"].click()
    pump(app)
    assert '"total"' in v.text.toPlainText()
    shot(v, f"messages-{tag}")
    assert v.width() == size[0] and v.height() == size[1], "the window must fit its minimum size"
    assert v.table.height() >= theme.HEADER_H + 3 * theme.ROW
    v.channel_filter.setText("nothing")
    pump(app)
    assert v.model.rowCount() == 0 and v.overlay_btn.isVisible()
    v.overlay_btn.click()
    assert v.model.rowCount() == 40
    v.pause_btn.click()
    s.inbox.put(message(b"orders", b"later"))
    pump(app)
    assert v.model.rowCount() == 40 and v.pause_btn.text() == "Resume"
    v.pause_btn.click()
    s.inbox.mark("Connection lost here: an unknown number of messages were not received.")
    s.queue = [Event("lost", text="closed")]
    pump(app)
    assert v.banner.isVisible()
    shot(v, f"lost-{tag}")
    assert v.height() == size[1]
    v.close()
    assert s.stopped and not v.timer.isActive()


def _reachable() -> bool:
    try:
        with socket.create_connection(("127.0.0.1", PORT), timeout=1.0):
            return True
    except OSError:
        return False


PUBLISHER = """
import sys, time, redis
channel, size, rate, seconds = sys.argv[1].encode(), int(sys.argv[2]), int(sys.argv[3]), float(sys.argv[4])
c = redis.Redis(host="127.0.0.1", port=%d)
payload, sent, t0 = b"x" * size, 0, time.monotonic()
while sent < rate * seconds:
    due = min(int((time.monotonic() - t0) * rate) + 1, int(rate * seconds)) - sent
    if due > 0:
        p = c.pipeline(transaction=False)
        for _ in range(min(due, 500)):
            p.publish(channel, payload)
        p.execute()
        sent += min(due, 500)
    time.sleep(0.005)
print(sent)
""" % PORT


@pytest.mark.skipif(not _reachable(), reason="throwaway Redis on 6391 is not reachable")
@pytest.mark.parametrize("payload", [100, 10_000] if LONG else [100])
def test_flood_keeps_the_window_alive(app, payload):
    seconds, rate = (60 if LONG else 10), 10_000
    channel = f"kelid:ps:{uuid.uuid4().hex}"
    session = PubSubSession(ConnectionProfile(name="flood", host="127.0.0.1", port=PORT), lambda: None, CommandLog(),
                            Inbox(), protocol_provider=lambda: 3)
    v, p = window(session)
    p.on_subscribe(0, channel)
    end = time.monotonic() + 5
    while v.subs.count() == 0 or "subscribing" in v.subs.item(0).text():
        assert time.monotonic() < end
        pump(app, 0.05)
    gaps, last = [], [time.monotonic()]
    beat = QTimer(v, interval=5, timerType=Qt.TimerType.PreciseTimer)

    def tick():
        now = time.monotonic()
        gaps.append(now - last[0])
        last[0] = now

    beat.timeout.connect(tick)
    pub = subprocess.Popen([sys.executable, "-c", PUBLISHER, channel, str(payload), str(rate), str(seconds)],
                           stdout=subprocess.PIPE, text=True)
    last[0] = time.monotonic()
    beat.start()
    while pub.poll() is None:
        pump(app, 0.2)
    pump(app, 1.0)
    beat.stop()
    published = int(pub.stdout.read())
    c = session.inbox.counts()
    v.text_filter.setText("zzz")                    # a filter change over a full log
    v.text_filter.setText("")
    print(f"\nflood {payload} B: published {published}, {c}, worst stall {max(gaps) * 1000:.0f} ms, rows {v.model.rowCount()}")
    v.close()
    assert session.join()
    assert c.received == published and c.shown + c.dropped + c.waiting == c.received
    assert not v.banner.isVisible()
    assert max(gaps) < 0.1
