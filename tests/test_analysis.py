import unittest

from analysis import FARE, VOT, BUS_SPEED_UP, lane_time


class ScenarioAssumptions(unittest.TestCase):
    def test_lane_speed_never_reduces_existing_fast_service(self):
        self.assertEqual(lane_time(600, 15), 600)

    def test_slow_segment_keeps_dwell_share(self):
        after_minutes = lane_time(600, 6) / 60
        self.assertGreater(after_minutes, 10 / BUS_SPEED_UP)
        self.assertLess(after_minutes, 10)

    def test_one_fare_in_time_units(self):
        self.assertEqual(FARE / VOT * 60, 9)


if __name__ == '__main__':
    unittest.main()
