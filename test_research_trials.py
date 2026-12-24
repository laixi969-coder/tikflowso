"""Five-minute moderated tests count failed and assisted trials, separately from workspace events."""
import sqlite3
import unittest

import research_trials
import workspace as ws


class TrialOutcomes(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        research_trials.init(self.db)
        self.attempt = dict(date="2025-01-06",task="leader",group="A",participant=1,seconds=300,
                            outcome="finished",identified=True,explained=True,delivered=True,prompted=False)

    def record(self, **changes):
        with self.db:
            return research_trials.record(self.db,{**self.attempt,**changes})

    def test_separate_weekly_tasks_and_groups_count_each_participant_once(self):
        self.assertEqual(research_trials.weekly(self.db,"2025-01-06","2025-01-12"),[])
        self.assertTrue(self.record()["recorded"])
        self.assertFalse(self.record()["recorded"])
        with self.assertRaises(ws.RequestError) as conflict:
            self.record(date="2025-01-07",seconds=28)
        self.assertEqual(conflict.exception.status,409)
        self.record(participant=2,seconds=301)
        self.record(participant=3,outcome="timeout")
        self.record(participant=4,outcome="abandoned",seconds=100,delivered=False)
        self.record(participant=5,prompted=True)
        self.record(participant=6,identified=False)
        self.record(participant=7,explained=False)
        self.record(participant=8,delivered=False,date="2025-01-12")
        self.record(group="B")
        self.record(task="risk",explained=False)
        self.record(date="2025-01-13")
        monday = research_trials.weekly(self.db,"2025-01-06","2025-01-06")
        self.assertEqual(monday[0]["participants"],7)
        rows = research_trials.weekly(self.db,"2025-01-06","2025-01-12")
        self.assertEqual(rows[0],dict(task="leader",group="A",participants=8,passed=1,failed=4,
                                     timeouts=2,abandoned=1,prompted=1))
        self.assertEqual([(r["task"],r["group"],r["passed"]) for r in rows[1:]],
                         [("leader","B",1),("risk","A",0)])
        self.assertEqual(research_trials.weekly(self.db,"2025-01-13","2025-01-13")[0]["participants"],1)

    def test_rejects_identifying_fields_and_inconsistent_inputs(self):
        for changes in ({"owner":5},{"participant":"user@example.test"},{"participant":15000000000},
                        {"task":"customer"},{"group":"personal"},{"seconds":1.4},{"seconds":-1},
                        {"seconds":299,"outcome":"timeout"},{"prompted":"yes"},{"date":"2999-01-01"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.record(**changes)
        self.assertEqual(research_trials.weekly(self.db,"2025-01-06","2025-01-12"),[])
