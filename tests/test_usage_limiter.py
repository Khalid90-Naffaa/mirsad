"""Offline tests for the public-demo usage limiter (no Gemini requests)."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.app import UsageLimiter


def request(ip='1.1.1.1', forwarded=None):
    headers = {'x-forwarded-for': forwarded} if forwarded else {}
    return SimpleNamespace(headers=headers, client=SimpleNamespace(host=ip))


class UsageLimiterTests(unittest.TestCase):
    def test_disabled_by_default(self):
        limiter = UsageLimiter(0, 0, False)
        self.assertTrue(all(limiter.check(request(), now=1000 + i) is None for i in range(500)))

    def test_per_client_hour_limit_and_reset(self):
        limiter = UsageLimiter(3, 0, False)
        self.assertEqual([limiter.check(request(), now=t) for t in (0, 1, 2, 3)], [None, None, None, 'rate_limited'])
        self.assertIsNone(limiter.check(request('2.2.2.2'), now=4))
        self.assertIsNone(limiter.check(request(), now=3600))

    def test_daily_limit_resets_next_day(self):
        limiter = UsageLimiter(0, 2, False)
        self.assertEqual([limiter.check(request(str(i)), now=i) for i in range(3)], [None, None, 'daily_limit'])
        self.assertIsNone(limiter.check(request(), now=86400 + 5))

    def test_forwarded_header_only_when_trusted(self):
        self.assertEqual(UsageLimiter(1, 0, True).client_id(request(forwarded='9.9.9.9, 10.0.0.1')), '9.9.9.9')
        self.assertEqual(UsageLimiter(1, 0, False).client_id(request(forwarded='9.9.9.9')), '1.1.1.1')


if __name__ == '__main__':
    unittest.main()
