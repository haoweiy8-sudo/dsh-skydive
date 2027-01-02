"""The rules, the names of moves and the player for Chinese chess."""
import own_home  # noqa: F401
import unittest

import xiangqi as x
from xiangqi import BLACK, RED


def count(board, side, depth):
    moves = x.legal(board, side)
    return len(moves) if depth == 1 else sum(count(x.after(board, m), x.other(side), depth - 1) for m in moves)


def spot(row, column): return row * 9 + column


class RuleTests(unittest.TestCase):
    def test_numbers_of_positions_are_the_known_ones(self):
        start = x.parse(x.START)
        self.assertEqual(x.write(start), x.START)
        self.assertEqual(count(start, RED, 1), 44)
        self.assertEqual(count(start, RED, 2), 1920)

    def test_other_positions_with_known_numbers(self):
        # published move counts for these two positions
        self.assertEqual(count(x.parse('r1ba1a3/4kn3/2n1b4/pNp1p1p1p/4c4/6P2/P1P2R2P/1CcC5/9/2BAKAB2'), RED, 1), 38)
        self.assertEqual(count(x.parse('1cbak4/9/n2a5/2p1p3p/5cp2/2n2N3/6PCP/3AB4/2C6/3A1K1N1'), RED, 1), 7)

    def test_generals_do_not_face_each_other(self):
        board = x.parse('4k4/9/9/9/9/4R4/9/9/9/4K4')
        self.assertTrue(all(b % 9 == 4 for a, b in x.legal(board, RED) if a == spot(5, 4)))

    def test_horse_and_elephant_are_blocked(self):
        board = x.parse('3k5/9/9/9/9/9/9/9/1P2P4/1N2K1B2')
        self.assertNotIn((spot(9, 1), spot(7, 0)), x.legal(board, RED))
        self.assertIn((spot(9, 6), spot(7, 8)), x.legal(board, RED))

    def test_without_a_move_one_has_lost(self):
        self.assertEqual(x.over(x.parse('3k5/9/3P5/9/9/9/9/9/9/4K4'), BLACK), RED)
        self.assertFalse(x.checked(x.parse('3k5/9/3P5/9/9/9/9/9/9/4K4'), BLACK))
        self.assertIsNone(x.over(x.parse(x.START), RED))

    def test_names(self):
        start = x.parse(x.START)
        for (a, b), name in (((spot(7, 7), spot(7, 4)), '炮二平五'), ((spot(0, 7), spot(2, 6)), '马8进7'), ((spot(9, 1), spot(7, 2)), '马八进七'),
                             ((spot(6, 2), spot(5, 2)), '兵七进一'), ((spot(3, 2), spot(4, 2)), '卒3进1'), ((spot(0, 2), spot(2, 4)), '象3进5')):
            self.assertEqual(x.name(start, (a, b)), name)
        two = x.parse('4k4/9/9/R8/9/9/R8/9/9/4K4')
        self.assertEqual(x.name(two, (spot(3, 0), spot(1, 0))), '前车进二')
        self.assertEqual(x.name(two, (spot(6, 0), spot(8, 0))), '后车退二')

    def test_the_move_between_two_positions(self):
        start = x.parse(x.START)
        move = spot(7, 7), spot(0, 7)
        self.assertEqual(x.between(start, x.after(start, move)), move)
        self.assertIsNone(x.between(start, start))
        self.assertIsNone(x.between(start, x.after(x.after(start, move), (spot(3, 0), spot(4, 0)))))


class PlayerTests(unittest.TestCase):
    def test_takes_what_is_free_and_mates(self):
        board = x.parse('3k5/9/9/9/4r4/9/4R4/9/9/4K4')
        self.assertEqual(x.Player(seconds=5).choose(board, RED), (spot(6, 4), spot(4, 4)))
        board = x.parse('3k5/R8/1R7/9/9/9/9/9/9/4K4')
        move = x.Player(seconds=5).choose(board, RED)
        self.assertEqual(x.over(x.after(board, move), BLACK), RED)

    def test_gets_out_of_check(self):
        board = x.parse('4k4/9/9/4R4/9/9/9/9/9/3K5')
        move = x.Player(seconds=5).choose(board, BLACK)
        self.assertFalse(x.checked(x.after(board, move), BLACK))

    def test_does_not_repeat_for_ever(self):
        board = x.parse('3k5/9/9/9/9/9/9/9/9/R3K4')
        player = x.Player('easy', seed=1)
        first = x.write(x.after(board, player.choose(board, RED)))
        again = {x.write(x.after(board, x.Player('easy', seed=s).choose(board, RED, seen=[first, first]))) for s in range(6)}
        self.assertNotIn(first, again)

    def test_keeps_its_time_and_can_be_stopped(self):
        import time
        board = x.parse('r1bakab1r/9/1cn2cn2/p1p1p1p1p/9/9/P1P1P1P1P/1C2C1N2/9/RNBAKAB1R')
        player, began = x.Player('hard', seconds=.5), time.monotonic()
        self.assertIn(player.choose(board, BLACK), x.legal(board, BLACK))
        self.assertLess(time.monotonic() - began, 1.5)
        began = time.monotonic()
        self.assertIn(x.Player('hard').choose(board, BLACK, stop=lambda: True), x.legal(board, BLACK))
        self.assertLess(time.monotonic() - began, 1)

    def test_no_move_without_a_general(self):
        self.assertIsNone(x.Player().choose(x.parse('9/9/9/9/9/9/9/9/9/4K4'), BLACK))


if __name__ == '__main__':
    unittest.main()
