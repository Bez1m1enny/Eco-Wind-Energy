"""Wygładzanie zachowuje pomiary i nie tworzy sztucznych ekstremów."""
import unittest

from api_charts import smooth_line, step_line


class SmoothLineTests(unittest.TestCase):
    def test_interpolation_passes_through_points_without_overshoot(self):
        points = [(0, 2), (1, 8), (2.5, 3), (4, 3), (9, 7)]
        result = smooth_line(points)
        self.assertEqual(result[::6], points)
        self.assertTrue(all(a[0] < b[0] for a, b in zip(result, result[1:])))
        for i, ((_, y0), (_, y1)) in enumerate(zip(points, points[1:])):
            for _, y in result[i * 6:(i + 1) * 6 + 1]:
                self.assertGreaterEqual(y, min(y0, y1) - 1e-10)
                self.assertLessEqual(y, max(y0, y1) + 1e-10)

    def test_same_timestamp_and_small_number_of_points(self):
        self.assertEqual(smooth_line([]), [])
        self.assertEqual(smooth_line([(0, 1)]), [(0, 1)])
        self.assertEqual(smooth_line([(0, 1), (0, 2), (1, 3)]), [(0, 2), (1, 3)])

    def test_state_values_do_not_interpolate_between_categories(self):
        self.assertEqual(step_line([(0, 1), (3, 0), (5, 1)]),
                         [(0, 1), (3, 1), (3, 0), (5, 0), (5, 1)])


if __name__ == '__main__':
    unittest.main()
