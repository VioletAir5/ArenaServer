"""CACHE-ONLY unrun arithmetic/member tests; not a product acceptance run."""
import unittest
from cohort_mapper_candidate import before,bounds,CohortModel,PERIOD_NS
P=PERIOD_NS

class CohortMappingTest(unittest.TestCase):
    def test_half_open_due_boundaries(self):
        self.assertEqual(before(0,0),0)
        self.assertEqual(before(0,P),1)
        self.assertEqual(before(0,P+1),2)
        self.assertEqual(bounds(0,2*P,4*P),(3,4))
        c=CohortModel([((1,1),0)],2*P,4*P)
        c.record((1,1),0,3,2*P,2*P+1)
        c.record((1,1),0,4,3*P,3*P+1)
        c.record((1,1),0,5,4*P,4*P+1) # T1 excluded.
        self.assertTrue(c.final_valid())
        self.assertEqual(c.seen,2)

    def test_late_ack_still_required(self):
        c=CohortModel([((1,1),0)],2*P,4*P)
        c.record((1,1),0,3,2*P,2*P+1)
        self.assertFalse(c.final_valid()) # Attractive prefix is insufficient.
        c.record((1,1),0,4,3*P,10*P) # ACK after T1 remains in the cohort.
        self.assertTrue(c.final_valid())
        self.assertEqual(c.over10ms,1)

    def test_duplicate_cannot_cancel_a_missing_different_ordinal(self):
        c=CohortModel([((1,1),0)],2*P,4*P)
        for _ in range(2):c.record((1,1),0,3,2*P,2*P+1)
        self.assertEqual(c.seen,1)
        self.assertIn("duplicate",c.errors)
        self.assertFalse(c.final_valid())

    def test_unknown_identity_or_changed_first_due_fails(self):
        c=CohortModel([((1,1),0)],2*P,4*P)
        c.record((1,2),0,3,2*P,2*P+1)
        c.record((1,1),P,3,3*P,3*P+1)
        self.assertEqual(c.errors,{"unknown-room","generation"})
        self.assertFalse(c.final_valid())

    def test_bad_formula_and_invalid_lag_never_become_fast_samples(self):
        c=CohortModel([((1,1),0)],2*P,4*P)
        c.record((1,1),0,3,2*P+1,3*P)
        c.record((1,1),0,3,2*P,2*P-1)
        self.assertEqual(c.seen,0)
        self.assertEqual(sum(c.bins),0)
        self.assertFalse(c.final_valid())

    def test_all_1000_stable_rooms_have_1200_due_in_exact_60_seconds(self):
        for first in (0,13_000_000,49_000_000):
            low,high=bounds(first,100_000_000,60_100_000_000)
            self.assertEqual(high-low+1,1200)
        c=CohortModel([((i,1),13_000_000) for i in range(1,1001)],
                      100_000_000,60_100_000_000)
        self.assertEqual(c.total,1_200_000)
        self.assertEqual(len(c.bits),150_000)
        self.assertFalse(c.final_valid())

    def test_overflow_ack_remains_seen_but_forbids_valid_p99(self):
        c=CohortModel([((1,1),0)],0,P)
        c.record((1,1),0,1,0,655_360_000_001)
        self.assertEqual(c.seen,1)
        self.assertEqual(c.overflow,1)
        self.assertFalse(c.final_valid())

if __name__=="__main__":unittest.main()
