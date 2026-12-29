"""A step that runs out of time must not go on beside the next one."""
import threading
import time
import unittest

import com


class WorkerTests(unittest.TestCase):
    def left_behind(self, step):
        worker, wrote, let_go, ended = com.WORKER, [], threading.Event(), threading.Event()

        def slow():
            try:
                let_go.wait(5)  # the program does not answer
                step(wrote)
            finally:
                ended.set()
        with self.assertRaisesRegex(com.OfficeError, 'No answer'):
            worker.run(slow, .2)
        self.assertEqual(worker.run(lambda: 'next', 5), 'next')
        let_go.set()
        self.assertTrue(ended.wait(5))
        self.assertEqual(worker.run(lambda: 'after', 5), 'after')
        return wrote

    def test_it_writes_nothing_more(self):
        self.assertEqual(self.left_behind(lambda wrote: wrote.append('late')), [])

    def test_also_when_it_catches_every_error(self):
        def step(wrote):
            for _ in range(3):
                try:
                    time.sleep(.01)
                except BaseException:
                    pass
            com.check()
            wrote.append('late')
        self.assertEqual(self.left_behind(step), [])

    def test_a_step_in_time_is_not_touched(self):
        self.assertEqual(com.WORKER.run(lambda: (time.sleep(.1), com.check(), 'done')[2], 5), 'done')


if __name__ == '__main__':
    unittest.main()
