# Persistent Key-Value Store — CSCE 4350 Project 1

**Student:** Emilio Arellano · **EUID:** era0109

A command-line key-value database in Python. Commands come in on STDIN and
results go to STDOUT. Every write is appended to `data.db` and fsync'd right
away, and on startup the log is replayed to rebuild the in-memory index.

## Run

```bash
python3 main.py
```

Pipe commands in for automated testing:

```bash
printf 'SET name Emilio\nGET name\nEXIT\n' | python3 main.py
```

## Design

| File | Purpose |
| --- | --- |
| `kvstore/index.py` | Custom linked-list index (no built-in dict/map), last write wins |
| `kvstore/storage.py` | Append-only log: one JSON array per line, flushed and fsync'd |
| `kvstore/database.py` | Command parsing, data types, TTLs, transactions |
| `main.py` | STDIN/STDOUT loop |
| `tests/` | Unit tests plus a piped black-box test |

* **Expiration** is stored as an absolute deadline (`EXPIREAT`) so TTLs survive
  restarts. Expired keys are removed lazily when they are read.
* **Transactions** apply writes in memory right away (read-your-writes) but
  buffer the log records. `COMMIT` writes them to disk in one append; `ABORT`
  discards them and replays the log from disk.

## Commands

| Command | Output |
| --- | --- |
| `SET k v` / `MSET k1 v1 k2 v2 ...` | `OK` |
| `GET k` / `MGET k1 k2 ...` | value, or an empty line if missing (one line per key) |
| `DEL k` / `EXISTS k` | `1` or `0` |
| `EXPIRE k seconds` | `1` if the key exists, else `0` |
| `TTL k` | seconds left, `-1` no expiry, `-2` missing |
| `RANGE start end` | matching keys in sorted order, then `END` (`""` = unbounded) |
| `BEGIN` / `COMMIT` / `ABORT` | `OK` (`ERR` if no transaction is open) |
| `HSET h f v` | `1` new field, `0` updated |
| `HGET h f` / `HGETALL h` | value / field and value lines sorted by field |
| `LPUSH k v` / `RPUSH k v` | new list length |
| `LPOP k` / `RPOP k` / `LRANGE k start stop` | element(s); negative indexes allowed |
| `INCR k` / `DECR k` | new value |
| `FLUSHDB` | `OK` |
| `EXIT` | exits |

Bad arguments, wrong types and unknown commands print `ERR`.

## Tests and linting

```bash
pip install ruff pytest
ruff check . && ruff format --check .
pytest -q
```

GitHub Actions runs both on every push (`.github/workflows/ci.yml`).

## Gradebot

```bash
./gradebot project-1 --dir="." --run="python3 main.py"
```

The rubric output is saved as ![Gradebot results](GradeBot_screenshot.png).
