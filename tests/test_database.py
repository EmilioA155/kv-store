"""Unit and black-box tests for the key-value store."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from kvstore import Database  # noqa: E402


class FakeClock:
    """Controllable clock so TTL tests don't need to sleep."""

    def __init__(self) -> None:
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now


class DatabaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "data.db")
        self.clock = FakeClock()
        self.db = Database(self.path, clock=self.clock)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run_cmd(self, line: str) -> list[str]:
        return self.db.execute(line)

    def reopen(self) -> None:
        self.db = Database(self.path, clock=self.clock)

    def test_data_file_created(self) -> None:
        self.assertTrue(os.path.exists(self.path))

    def test_set_get_overwrite_missing(self) -> None:
        self.assertEqual(self.run_cmd("SET a 1"), ["OK"])
        self.assertEqual(self.run_cmd("GET a"), ["1"])
        self.run_cmd("SET a 2")
        self.assertEqual(self.run_cmd("GET a"), ["2"])
        self.assertEqual(self.run_cmd("GET nope"), [""])

    def test_value_with_spaces(self) -> None:
        self.run_cmd('SET greet "hello world"')
        self.reopen()
        self.assertEqual(self.run_cmd("GET greet"), ["hello world"])

    def test_persistence_after_restart(self) -> None:
        self.run_cmd("SET a 1")
        self.run_cmd("SET a 3")
        self.run_cmd("SET b 2")
        self.run_cmd("DEL b")
        self.reopen()
        self.assertEqual(self.run_cmd("GET a"), ["3"])
        self.assertEqual(self.run_cmd("GET b"), [""])

    def test_del_exists(self) -> None:
        self.run_cmd("SET a 1")
        self.assertEqual(self.run_cmd("EXISTS a"), ["1"])
        self.assertEqual(self.run_cmd("DEL a"), ["1"])
        self.assertEqual(self.run_cmd("DEL a"), ["0"])
        self.assertEqual(self.run_cmd("EXISTS a"), ["0"])

    def test_mset_mget(self) -> None:
        self.assertEqual(self.run_cmd("MSET a 1 b 2"), ["OK"])
        self.assertEqual(self.run_cmd("MGET a missing b"), ["1", "", "2"])

    def test_expire_ttl(self) -> None:
        self.assertEqual(self.run_cmd("TTL a"), ["-2"])
        self.run_cmd("SET a 1")
        self.assertEqual(self.run_cmd("TTL a"), ["-1"])
        self.assertEqual(self.run_cmd("EXPIRE a 10"), ["1"])
        self.assertEqual(self.run_cmd("TTL a"), ["10"])
        self.clock.now += 4
        self.assertEqual(self.run_cmd("TTL a"), ["6"])
        self.reopen()
        self.assertEqual(self.run_cmd("TTL a"), ["6"])
        self.clock.now += 6
        self.assertEqual(self.run_cmd("GET a"), [""])
        self.assertEqual(self.run_cmd("TTL a"), ["-2"])
        self.assertEqual(self.run_cmd("EXPIRE missing 5"), ["0"])

    def test_set_clears_ttl(self) -> None:
        self.run_cmd("SET a 1")
        self.run_cmd("EXPIRE a 10")
        self.run_cmd("SET a 2")
        self.assertEqual(self.run_cmd("TTL a"), ["-1"])

    def test_range(self) -> None:
        self.run_cmd("MSET a 1 b 2 c 3 d 4 e 5")
        self.assertEqual(self.run_cmd("RANGE b d"), ["b", "c", "d", "END"])
        self.assertEqual(self.run_cmd('RANGE d ""'), ["d", "e", "END"])
        self.assertEqual(self.run_cmd('RANGE "" b'), ["a", "b", "END"])
        self.assertEqual(self.run_cmd("RANGE x z"), ["END"])

    def test_transaction_commit(self) -> None:
        self.run_cmd("BEGIN")
        self.run_cmd("SET a 1")
        self.run_cmd("INCR a")
        self.assertEqual(self.run_cmd("GET a"), ["2"])  # read-your-writes
        self.assertEqual(self.run_cmd("COMMIT"), ["OK"])
        self.reopen()
        self.assertEqual(self.run_cmd("GET a"), ["2"])

    def test_transaction_abort(self) -> None:
        self.run_cmd("SET a 1")
        self.run_cmd("BEGIN")
        self.run_cmd("SET a 2")
        self.run_cmd("SET b 9")
        self.assertEqual(self.run_cmd("ABORT"), ["OK"])
        self.assertEqual(self.run_cmd("GET a"), ["1"])
        self.assertEqual(self.run_cmd("GET b"), [""])
        self.reopen()
        self.assertEqual(self.run_cmd("GET b"), [""])

    def test_uncommitted_lost_on_restart(self) -> None:
        self.run_cmd("BEGIN")
        self.run_cmd("SET a 1")
        self.reopen()
        self.assertEqual(self.run_cmd("GET a"), [""])

    def test_transaction_errors(self) -> None:
        self.assertEqual(self.run_cmd("COMMIT"), ["ERR"])
        self.assertEqual(self.run_cmd("ABORT"), ["ERR"])

    def test_hashes(self) -> None:
        self.assertEqual(self.run_cmd("HSET u name Ana"), ["1"])
        self.assertEqual(self.run_cmd("HSET u age 30"), ["1"])
        self.assertEqual(self.run_cmd("HSET u age 31"), ["0"])
        self.assertEqual(self.run_cmd("HGET u name"), ["Ana"])
        self.assertEqual(self.run_cmd("HGET u nope"), [""])
        self.reopen()
        self.assertEqual(self.run_cmd("HGETALL u"), ["age", "31", "name", "Ana"])
        self.assertEqual(self.run_cmd("HGETALL nope"), [])

    def test_lists(self) -> None:
        self.assertEqual(self.run_cmd("RPUSH q b"), ["1"])
        self.assertEqual(self.run_cmd("RPUSH q c"), ["2"])
        self.assertEqual(self.run_cmd("LPUSH q a"), ["3"])
        self.assertEqual(self.run_cmd("LRANGE q 0 -1"), ["a", "b", "c"])
        self.assertEqual(self.run_cmd("LRANGE q 1 1"), ["b"])
        self.assertEqual(self.run_cmd("LPOP q"), ["a"])
        self.reopen()
        self.assertEqual(self.run_cmd("LRANGE q 0 -1"), ["b", "c"])
        self.assertEqual(self.run_cmd("RPOP q"), ["c"])

    def test_incr_decr(self) -> None:
        self.assertEqual(self.run_cmd("INCR n"), ["1"])
        self.assertEqual(self.run_cmd("INCR n"), ["2"])
        self.assertEqual(self.run_cmd("DECR n"), ["1"])
        self.run_cmd("SET s abc")
        self.assertEqual(self.run_cmd("INCR s"), ["ERR"])
        self.reopen()
        self.assertEqual(self.run_cmd("GET n"), ["1"])

    def test_wrong_type(self) -> None:
        self.run_cmd("SET a 1")
        self.assertEqual(self.run_cmd("LPUSH a x"), ["ERR"])
        self.assertEqual(self.run_cmd("HGET a f"), ["ERR"])

    def test_flushdb(self) -> None:
        self.run_cmd("MSET a 1 b 2")
        self.assertEqual(self.run_cmd("FLUSHDB"), ["OK"])
        self.assertEqual(self.run_cmd("EXISTS a"), ["0"])
        self.reopen()
        self.assertEqual(self.run_cmd('RANGE "" ""'), ["END"])

    def test_unknown_command(self) -> None:
        self.assertEqual(self.run_cmd("BOGUS"), ["ERR"])


class CliTests(unittest.TestCase):
    """Black-box tests: pipe commands into main.py like Gradebot does."""

    def run_cli(self, workdir: str, commands: str) -> list[str]:
        result = subprocess.run(
            [sys.executable, os.path.join(ROOT, "main.py")],
            input=commands,
            capture_output=True,
            text=True,
            cwd=workdir,
            timeout=10,
            check=True,
        )
        return result.stdout.splitlines()

    def test_piped_session_and_restart(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = self.run_cli(tmp, "SET name Emilio\nGET name\nEXIT\n")
            self.assertEqual(out, ["OK", "Emilio"])
            self.assertTrue(os.path.exists(os.path.join(tmp, "data.db")))
            self.assertEqual(self.run_cli(tmp, "GET name\nEXIT\n"), ["Emilio"])


if __name__ == "__main__":
    unittest.main()
