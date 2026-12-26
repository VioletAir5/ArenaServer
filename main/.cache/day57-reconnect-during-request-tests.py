from unittest import TestCase, main
from unittest.mock import Mock, patch
import V09Soak as soak


class InFlightRealtimeStep(TestCase):
    def run_case(self, before, response, expected_retry):
        journey = object.__new__(soak.Journey)
        journey.wall_step_retries = 0
        journey.wait = Mock()
        first = Mock()
        first.login.side_effect = soak.ReplyRejected(1, 10, 11, 1003)
        second = Mock()
        second.login.return_value = "resumed"
        journey.bot = Mock(side_effect=[first, second])
        with patch.object(soak.time, "time", side_effect=[before, response]), \
                patch.object(soak.time, "monotonic", return_value=10), \
                patch.object(soak, "token_active_at", return_value=1002):
            if expected_retry:
                self.assertEqual(journey.reconnect("same-fixture-token"), (second, "resumed"))
                journey.wait.assert_called_once()
                second.login.assert_called_once_with(token="same-fixture-token")
            else:
                with self.assertRaises(soak.ReplyRejected):
                    journey.reconnect("same-fixture-token")
                journey.wait.assert_not_called()
                second.login.assert_not_called()
        first.close.assert_called_once()
        self.assertEqual(journey.wall_step_retries, int(expected_retry))

    def test_step_during_the_request(self):
        self.run_case(before=1002.2, response=999.8, expected_retry=True)

    def test_step_before_the_request(self):
        self.run_case(before=999.8, response=1000.0, expected_retry=True)

    def test_already_active_token_is_never_retried(self):
        self.run_case(before=1002.2, response=1002.3, expected_retry=False)

    def test_step_outside_budget_is_never_retried(self):
        self.run_case(before=1002.2, response=997.0, expected_retry=False)


if __name__ == "__main__":
    main(verbosity=2)
