"""`wait_state` must tolerate a late-published state and must still fail when the state never arrives."""
import unittest
from unittest import mock

import test_gateway


class Fake:
    """Stands in for GatewayTest: only what wait_state touches."""
    def __init__(self, states):
        self.states = list(states)
        self.reads = 0

    def health(self):
        self.reads += 1
        return {"state": self.states.pop(0) if len(self.states) > 1 else self.states[0]}

    assertEqual = unittest.TestCase().assertEqual


class WaitStateTest(unittest.TestCase):
    def wait(self, fake, **kwargs):
        with mock.patch.object(test_gateway.time, "sleep"):
            return test_gateway.GatewayTest.wait_state(fake, "Listening", **kwargs)

    def test_a_state_published_late_is_accepted(self):
        fake = Fake(["Connected", "Connected", "Listening"])
        self.wait(fake)
        self.assertEqual(fake.reads, 3)

    def test_already_listening_needs_one_read(self):
        fake = Fake(["Listening"])
        self.wait(fake)
        self.assertEqual(fake.reads, 1)

    def test_a_gateway_that_stays_connected_still_fails_with_its_state(self):
        fake = Fake(["Connected"])
        with self.assertRaises(AssertionError) as caught:
            self.wait(fake)
        self.assertIn("'Connected'", str(caught.exception))
        self.assertEqual(fake.reads, 100)  # bounded: 100 x 0.1 s

    def test_an_error_state_is_not_mistaken_for_listening(self):
        with self.assertRaises(AssertionError):
            self.wait(Fake(["Error"]), attempts=5)


if __name__ == "__main__":
    unittest.main()
