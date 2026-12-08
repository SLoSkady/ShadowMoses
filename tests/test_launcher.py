import unittest

from shadowmoses import app
from shadowmoses.launcher import (
    BACKOFF, EXIT_ALREADY_RUNNING, EXIT_RESTART, EXIT_SSD_LOST, RESTART_DELAY, WARN_AFTER_FAILURES, next_step,
)

LONG = 3600.0  # программа проработала час
SHORT = 2.0    # программа вышла сразу после запуска


class NextStepTests(unittest.TestCase):
    def test_stop_event_wins_over_everything(self):
        for code in (0, 1, EXIT_SSD_LOST, EXIT_RESTART, None):
            self.assertEqual(next_step(code, SHORT, True, 2).action, "exit")

    def test_crash_after_long_run_restarts_quickly_with_resume(self):
        step = next_step(1, LONG, False, 0)
        self.assertEqual((step.action, step.delay, step.failures, step.resume), ("restart", RESTART_DELAY, 0, True))

    def test_accidental_normal_exit_also_restarts(self):
        step = next_step(0, LONG, False, 0)
        self.assertEqual((step.action, step.resume), ("restart", True))

    def test_long_run_resets_failure_counter(self):
        self.assertEqual(next_step(1, LONG, False, 3).failures, 0)

    def test_quick_failures_back_off_and_warn_once(self):
        failures, delays, warnings = 0, [], []
        for _ in range(6):
            step = next_step(1, SHORT, False, failures)
            failures = step.failures
            delays.append(step.delay)
            warnings.append(step.warn)
        self.assertEqual(delays, [*BACKOFF, BACKOFF[-1], BACKOFF[-1]])
        self.assertEqual(warnings.count(True), 1)
        self.assertTrue(warnings[WARN_AFTER_FAILURES - 1])

    def test_config_error_counts_as_failure_even_after_long_run(self):
        self.assertEqual(next_step(3, LONG, False, 0).failures, 1)  # окно с ошибкой висело долго

    def test_ssd_lost_waits_for_ssd_without_resume(self):
        step = next_step(EXIT_SSD_LOST, LONG, False, 2)
        self.assertEqual((step.action, step.resume, step.failures), ("wait_ssd", False, 0))

    def test_menu_restart_does_not_launch_disc(self):
        step = next_step(EXIT_RESTART, SHORT, False, 0)
        self.assertEqual((step.action, step.resume, step.failures), ("restart", False, 0))

    def test_other_copy_running_is_waited_for(self):
        self.assertEqual(next_step(EXIT_ALREADY_RUNNING, SHORT, False, 0).action, "wait_app")

    def test_exit_codes_match_the_program(self):
        self.assertEqual(
            (app.EXIT_SSD_LOST, app.EXIT_ALREADY_RUNNING, app.EXIT_RESTART),
            (EXIT_SSD_LOST, EXIT_ALREADY_RUNNING, EXIT_RESTART),
        )


if __name__ == "__main__":
    unittest.main()
