import unittest
from collections import defaultdict

from scipy.spatial import cKDTree

from analysis import FARE, VOT, BUS_SPEED_UP, lane_time, route, xy, assign_deciles, job_weighted, local_income_deciles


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

    def test_deciles_are_neighborhood_counts_not_population_counts(self):
        ntas=[{'id':str(i),'income':i+1,'households':1000 if i else 1000000}
              for i in range(20)]
        assign_deciles(ntas)
        self.assertEqual([sum(n['decile']==d for n in ntas) for d in range(1,11)],
                         [2]*10)

    def test_od_weighting_uses_jobs_not_equal_destinations(self):
        pairs=[({'minutes':10},{'minutes':5},90),
               ({'minutes':20},{'minutes':10},10)]
        self.assertEqual(job_weighted(pairs,lambda a,b:a['minutes']-b['minutes']),5.5)

    def test_local_income_deciles_conserve_households_and_workers(self):
        counts=[10]*10
        rates=[.2,.2,.2,.4,.4,.6,.8,1,1,.7]
        groups=local_income_deciles(counts,100,40,rates,1.5,2,15)
        self.assertEqual(len(groups),10)
        self.assertEqual(sum(g['households'] for g in groups),100)
        self.assertAlmostEqual(sum(g['transit_workers'] for g in groups),40,places=1)
        self.assertEqual(groups[0]['income_low'],0)
        self.assertIsNone(groups[-1]['income_high'])
        self.assertGreater(groups[7]['cash_household'],groups[0]['cash_household'])
        for group in groups:
            self.assertEqual(group['tax_burden_household'],group['cash_household'])
            self.assertAlmostEqual(group['after_tax_household'],
                                   group['combined_household']-group['tax_burden_household']-15)
            self.assertEqual(group['construction_household'],15)

    def test_top_income_bin_does_not_invent_high_thresholds(self):
        groups=local_income_deciles([0]*9+[100],100,30,[.5]*10,1,2)
        self.assertEqual(groups[0]['income_low'],200000)
        self.assertTrue(all(g['income_low'] is None and g['income_high'] is None
                            for g in groups[1:]))


if __name__ == '__main__':
    unittest.main()
