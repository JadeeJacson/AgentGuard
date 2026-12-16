"""两条独立的 SQLite 连接争同一张批准单。只验证领取权，不执行外部工具。"""
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier


def take(path: Path, now: int, binding: str, gate: Barrier | None = None) -> int:
    # 演示使用固定的逻辑时钟和简短的绑定值。实际时间和摘要均由服务端取得。
    with closing(sqlite3.connect(path, timeout=5, isolation_level=None)) as db:
        if gate:
            gate.wait(timeout=5)
        db.execute("BEGIN IMMEDIATE")
        try:
            changed = db.execute(
                """UPDATE requests SET state='RUNNING'
                   WHERE id='r1' AND state='APPROVED'
                     AND expires_at > ? AND binding=?""",
                (now, binding),
            ).rowcount
            if changed == 1:
                db.execute("INSERT INTO events VALUES ('r1', 'claimed')")
            db.commit()
            return changed
        except BaseException:
            db.rollback()
            raise


def main() -> None:
    with TemporaryDirectory() as folder:
        path = Path(folder) / "practice.sqlite"
        with closing(sqlite3.connect(path, isolation_level=None)) as db:
            db.executescript("""
                CREATE TABLE requests(
                    id TEXT PRIMARY KEY, state TEXT, expires_at INTEGER, binding TEXT
                );
                CREATE TABLE events(request_id TEXT, event TEXT);
                INSERT INTO requests VALUES ('r1', 'APPROVED', 100, 'v1');
            """)
        # 两次独立的条件探针没有改变初态。时间为边界值 100 时已经失效。
        invalid = [take(path, 100, "v1"), take(path, 90, "v2")]
        gate = Barrier(2)
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(take, path, 90, "v1", gate) for _ in range(2)]
            won = sorted(f.result() for f in futures)
        with closing(sqlite3.connect(path)) as db:
            state = db.execute("SELECT state FROM requests").fetchone()[0]
            events = db.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        if (invalid, won, state, events) != ([0, 0], [0, 1], "RUNNING", 1):
            raise AssertionError((invalid, won, state, events))
        print(f"expired+changed={invalid}  contenders={won}  state={state}  claimed_events={events}")


if __name__ == "__main__":
    main()
