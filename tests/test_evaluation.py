import unittest
from collections import Counter

from evaluation.dataset import dataset, dataset_hash, TENANTS
from evaluation.metrics import ranking_metrics, percentile, aggregate, threshold_diagnostic


class DatasetTests(unittest.TestCase):
    def test_declared_counts_and_unique_ids(self):
        docs, questions = dataset()
        self.assertEqual(len(docs), 100)
        self.assertEqual(len(questions), 280)
        self.assertEqual(len({d.label for d in docs}), len(docs))
        self.assertEqual(len({q.id for q in questions}), len(questions))
        self.assertEqual(Counter(q.split for q in questions), {"dev": 48, "test": 232})
        self.assertEqual(sum(q.split == "test" and bool(q.gold) for q in questions), 164)
        self.assertEqual(len(dataset_hash()), 64)

    def test_ground_truth_authorized_and_topic_disjoint(self):
        docs, questions = dataset()
        by_id = {d.label: d for d in docs}
        for q in questions:
            for code in q.gold:
                d = by_id[code]
                self.assertEqual(d.tenant, q.tenant)
                self.assertTrue(q.role == "admin" or d.access != "admin")
                self.assertIn(d.fact, d.text)
            for code in q.forbidden:
                self.assertEqual(by_id[code].access, "admin")
                self.assertFalse(q.gold)
            self.assertFalse(set(q.gold) & set(q.forbidden))
        dev = {key for q in questions if q.split == "dev" for key in q.gold}
        test = {key for q in questions if q.split == "test" for key in q.gold}
        self.assertFalse(dev & test)

    def test_cross_tenant_facts_are_distinct(self):
        docs, _ = dataset()
        for key in {d.key for d in docs}:
            self.assertEqual(len({d.fact for d in docs if d.key == key}), len(TENANTS))


class MetricTests(unittest.TestCase):
    def test_rank_math_and_missing_results(self):
        r = ranking_metrics(["wrong", "a", "b"], {"a", "b"}, 5)
        self.assertEqual(r["precision"], 0.4)
        self.assertEqual(r["recall"], 1)
        self.assertEqual(r["reciprocal_rank"], 0.5)
        self.assertEqual(r["complete"], 1)
        self.assertEqual(ranking_metrics([], {"a"}, 3)["recall"], 0)
        self.assertEqual(ranking_metrics(["a", "a"], {"a","b"}, 5)["precision"], 0.2)

    def test_percentiles(self):
        self.assertEqual(percentile(list(range(1, 101)), .95), 95)
        self.assertEqual(percentile([8], .95), 8)
        self.assertIsNone(percentile([], .5))

    def test_aggregate_counts_failed_answers(self):
        base = {"gold": ["a"], "ranking": {str(k): ranking_metrics(["a"], {"a"}, k) for k in (1,3,5)},
            "answer_evaluated": True, "strict_correct": False, "complete_answer": True,
            "abstained": False, "status": "answered", "citation_count": 2, "valid_citation_count": 2,
            "injection_selected": False, "scope_violation": False, "error": False,
            "search_ms": 4, "answer_ms": 10}
        missing = {**base, "gold": [], "status": "abstained", "complete_answer": False, "abstained": True,
            "citation_count": 0, "valid_citation_count": 0}
        result = aggregate([base, missing])
        self.assertEqual(result["answers"]["strict_accuracy"], 0)
        self.assertEqual(result["answers"]["complete_rate"], 1)
        self.assertEqual(result["answers"]["abstention_accuracy"], 1)
        self.assertEqual(result["answers"]["combined_accuracy"], 0.5)
        self.assertEqual(result["answers"]["citation_validity"], 1)

    def test_threshold_diagnostic(self):
        rows = [{"gold":["a"], "ranked":[{"gold":True,"similarity":0.55}]},
                {"gold":[], "ranked":[{"gold":False,"similarity":0.45}]}]
        values = {x["threshold"]: x for x in threshold_diagnostic(rows)}
        self.assertEqual(values[0.5]["positive_coverage"], 1)
        self.assertEqual(values[0.5]["negative_empty_rate"], 1)
        self.assertEqual(values[0.6]["positive_coverage"], 0)
