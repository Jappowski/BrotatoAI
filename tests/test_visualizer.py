import json
import socket
import unittest
from unittest.mock import patch

from visualizer import Feed, key, phase, projection


def wave():
    return dict(v=1, seq=1, arena_id=1, wave=2, control_ready=True,
                players=[dict(x=0, y=0, id=22)], state="wave", enemies=[])


class MonitorTests(unittest.TestCase):
    def test_scale_and_center(self):
        point = projection([-100, -50, 100, 50], 600, 400)
        self.assertEqual(point(0, 0), (300, 200))
        self.assertEqual(point(-100, -50), (0, 50))
        self.assertEqual(point(100, 50), (600, 350))

    def test_phase(self):
        self.assertEqual(phase(dict(state="menu", run_lost=True)), "Menu")
        self.assertEqual(phase(dict(wave_ended=True, run_lost=True)), "Defeat")
        self.assertEqual(phase(dict(wave_ended=True)), "Wave over")
        self.assertEqual(phase(dict(deaths=1, players=[])), "Player down")
        self.assertEqual(phase(dict(paused=True)), "Paused")

    def test_feed_releases_bot_on_wave_change(self):
        feed = Feed.__new__(Feed)
        frame = wave()
        feed.request = key(frame)
        a, b = socket.socketpair()
        with a, b:
            b.settimeout(1)
            for data in [frame, dict(frame, arena_id=2, seq=2)]:
                b.sendall((json.dumps(data)+"\n").encode())
            b.shutdown(socket.SHUT_WR)
            feed.consume(a)
            with b.makefile("rb") as stream:
                self.assertTrue(stream.readline().startswith(b"1|BOT|"))
                self.assertEqual(stream.readline(), b"MANUAL\n")
            self.assertIsNone(feed.request)

    def test_view_only(self):
        feed = Feed.__new__(Feed)
        feed.request = None
        with patch("visualizer.frames", return_value=[wave()]), patch("visualizer.Game") as game:
            feed.consume(None)
            game.return_value.move.assert_not_called()
            self.assertEqual(feed.latest[1], wave())
