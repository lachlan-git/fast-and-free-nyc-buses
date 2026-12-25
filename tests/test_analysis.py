import unittest
from collections import defaultdict

from scipy.spatial import cKDTree

from analysis import FARE, VOT, BUS_SPEED_UP, lane_time, route, xy


class ScenarioAssumptions(unittest.TestCase):
    def test_lane_speed_never_reduces_existing_fast_service(self):
        self.assertEqual(lane_time(600, 15), 600)

    def test_slow_segment_keeps_dwell_share(self):
        after_minutes = lane_time(600, 6) / 60
        self.assertGreater(after_minutes, 10 / BUS_SPEED_UP)
        self.assertLess(after_minutes, 10)

    def test_one_fare_in_time_units(self):
        self.assertEqual(FARE / VOT * 60, 9)

    def test_rerouting_uses_segment_times_and_bus_fare(self):
        points={'a':(-73.99,40.72),'b':(-73.97,40.72)}
        graph=defaultdict(list,{'a':[('b','b:B1',600,510,120)]})
        ids=list(points);tree=cKDTree([xy(points[i]) for i in ids])
        network=(points,graph,defaultdict(list),tree,ids)
        before=route(points['a'],points['b'],network,False)
        after=route(points['a'],points['b'],network,True)
        self.assertEqual(before['fare'],3)
        self.assertEqual(after['fare'],0)
        self.assertAlmostEqual(before['minutes']-after['minutes'],1.5)


if __name__ == '__main__':
    unittest.main()
