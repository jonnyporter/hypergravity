"""Run the original smoke test suite from the engine directory."""
import unittest


def load_tests(loader, tests, pattern):
    from bench import test_perigee_smoke
    return loader.loadTestsFromModule(test_perigee_smoke)


if __name__ == "__main__":
    unittest.main()
