"""Check polling cadence and deadlines with a simulated clock."""
import sys
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import draft_dir as platform_client


class PollingTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.delays = []
        clock = patch.object(platform_client.time, 'monotonic', side_effect=lambda: self.now)
        sleeper = patch.object(platform_client.time, 'sleep', side_effect=self.sleep)
        clock.start()
        sleeper.start()
        self.addCleanup(clock.stop)
        self.addCleanup(sleeper.stop)

    def sleep(self, seconds):
        self.delays.append(seconds)
        self.now += seconds

    def test_long_running_job_reduces_queries_and_reports_only_phase_changes(self):
        states = [{'status':'running', 'progress':i} for i in range(6)]
        states.append({'status':'completed'})
        fetch = Mock(side_effect=states)
        changes = []
        result = platform_client.wait_for(fetch, lambda s: s['status'] == 'running',
                                          on_change=lambda s: changes.append(s['status']))
        self.assertEqual(result, {'status':'completed'})
        self.assertEqual(self.delays, [5, 10, 20, 30, 30, 30])
        self.assertEqual(changes, ['running', 'completed'])

    def test_timeout_stops_at_deadline_without_an_extra_query(self):
        fetch = Mock(return_value={'state':'running'})
        with self.assertRaises(TimeoutError):
            platform_client.wait_for(fetch, lambda s: True, timeout=12)
        self.assertEqual(self.now, 12)
        self.assertEqual(self.delays, [5, 7])
        self.assertEqual(fetch.call_count, 2)

    def test_completed_initial_response_needs_no_polling(self):
        fetch = Mock(side_effect=AssertionError('unnecessary query'))
        state = {'state':'succeeded'}
        self.assertIs(platform_client.wait_for(fetch, lambda s: False, initial=state), state)
        self.assertEqual(self.delays, [])


if __name__ == '__main__':
    unittest.main()
