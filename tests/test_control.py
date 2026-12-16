import socket
import unittest

from bot import choose
from control import Game
from movement_test import direction


class MovementTests(unittest.TestCase):
    def test_commands(self):
        a, b = socket.socketpair()
        with a, b:
            game = Game(a)
            b.sendall(b'{"v":1,"seq":4,"players":[],"enemies":[],"control_ready":true}\n')
            states = game.states()
            next(states)
            for x in (2, float("inf"), float("nan")):
                with self.assertRaises(ValueError):
                    game.move(x, 0)
            game.move(1, 1)
            self.assertEqual(b.recv(100), b"4|REMOTE|0.70710678|0.70710678\n")
            with self.assertRaises(RuntimeError):
                game.stop()
            game.manual()
            self.assertEqual(b.recv(100), b"MANUAL\n")

    def test_route(self):
        self.assertEqual([direction(i) for i in range(4)], [(1, 0), (0, 1), (-1, 0), (0, -1)])
        self.assertAlmostEqual(direction(5)[1], 1)
        self.assertAlmostEqual(direction(6)[0], -1)

    def test_bot(self):
        frame = dict(players=[dict(x=0, y=0)], enemies=[], materials=[])
        self.assertEqual(choose(frame), (0, 0))
        frame["materials"] = [dict(x=150, y=0)]
        self.assertGreater(choose(frame)[0], 0.9)
        frame["enemies"] = [dict(x=30, y=0)]
        self.assertLess(choose(frame)[0], 0)
        frame["bounds"] = [-10, -400, 400, 400]
        self.assertGreaterEqual(choose(frame)[0], -0.01)
