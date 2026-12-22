"""Challenges for chapter 34. Run with:  python challenges.py

These tests fail until you build the features they describe. Edit saga.py.
Hints are in the README's "Challenges" section.

Challenge 1 - Retry before giving up.
    Give saga() a `retries` argument, 0 by default. A step that raises ConnectionError (a
    network blip, not a business refusal) is run again, up to `retries` more times. If it
    still fails, treat it like StepFailed: undo the finished steps and return False. With
    retries=0, a ConnectionError still goes up to the caller, as it does today.

Challenge 2 - Recover after the coordinator crashes.
    Give saga() a `log` argument, None by default. When it's a list, append each step's name
    as soon as that step has finished, the way a coordinator records progress in its own
    database. Then write recover(steps, log): a generator that compensates the logged steps,
    newest first, yielding "undo <name>" for each. After a crash, the log is all that's left.
"""

from __future__ import annotations

import unittest

import saga as saga_module  # recover() is read from it when a test runs
from saga import Crash, Step, saga


def finish(run) -> tuple[list[str], bool]:
    steps = []
    while True:
        try:
            steps.append(next(run))
        except StopIteration as stop:
            return steps, stop.value


def flaky(failures: int, log: list[str]):
    """An action that hits a network error `failures` times, then works."""
    calls = []

    def run() -> None:
        calls.append(1)
        if len(calls) <= failures:
            raise ConnectionError("the payment service timed out")
        log.append("charged")
    return run


class Challenge1Retries(unittest.TestCase):
    def test_a_blip_is_retried_until_it_works(self) -> None:
        log: list[str] = []
        steps = [Step("charge", flaky(2, log), lambda: log.append("refund"))]
        self.assertEqual(finish(saga(steps, retries=2)), (["charge"], True))
        self.assertEqual(log, ["charged"])

    def test_too_many_blips_undo_the_saga(self) -> None:
        log: list[str] = []
        steps = [Step("reserve", lambda: log.append("reserved"), lambda: log.append("release")),
                 Step("charge", flaky(5, log), lambda: log.append("refund"))]
        self.assertEqual(finish(saga(steps, retries=2)), (["reserve", "undo reserve"], False))
        self.assertEqual(log, ["reserved", "release"])

    def test_with_no_retries_the_error_goes_up(self) -> None:
        steps = [Step("charge", flaky(1, []), lambda: None)]
        with self.assertRaises(ConnectionError):
            finish(saga(steps))


class Challenge2Recovery(unittest.TestCase):
    def test_the_log_records_finished_steps_and_recover_undoes_them(self) -> None:
        undone: list[str] = []

        def crash() -> None:
            raise Crash("the coordinator died")

        steps = [Step("a", lambda: None, lambda: undone.append("a")),
                 Step("b", lambda: None, lambda: undone.append("b")),
                 Step("c", crash, lambda: undone.append("c"))]
        log: list[str] = []
        with self.assertRaises(Crash):
            finish(saga(steps, log=log))
        self.assertEqual(log, ["a", "b"])
        self.assertEqual(list(saga_module.recover(steps, log)), ["undo b", "undo a"])
        self.assertEqual(undone, ["b", "a"])

    def test_an_empty_log_undoes_nothing(self) -> None:
        self.assertEqual(list(saga_module.recover([Step("a", lambda: None, lambda: None)], [])), [])


if __name__ == "__main__":
    unittest.main()
