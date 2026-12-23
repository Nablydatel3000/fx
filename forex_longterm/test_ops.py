"""Offline regression tests. No broker or outbound mail access."""

from pathlib import Path
import tempfile, unittest, os, json, ssl, sqlite3, time, subprocess, sys, signal, logging, select
from unittest.mock import patch
import runner, mailer, research, benchmark


def worker(home, mode):
    from market import Series

    signal.signal(signal.SIGTERM, runner.stop)
    db, handle = runner.connect(home, "recovery")
    rows = Series()
    for i in range(3000):
        rows.a.extend((i, i, 100000, 100100, 99900, 100010, 15))
    b = runner.CheckedSeries(rows, home)
    period = lambda i, j: ([(0, len(b))], ["1970-01"])

    def tick():
        b.progress()
        if (
            mode != "finish"
            and db.execute("select count(*) from results").fetchone()[0] == 1
        ):
            db.execute("insert into meta values('uncommitted','bad')")
            print("waiting", flush=True)
            signal.pause()
            b.progress()

    try:
        runner.pipeline(db, b, period, 10, tick, benchmark.queue()[:3], benchmark=True)
    except InterruptedError:
        if not runner.STOP:
            raise
        db.rollback()
    finally:
        db.close()
        handle.close()


class Ops(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)

    def test_sigterm_and_crash(self):
        def start(home, mode):
            return subprocess.Popen(
                [sys.executable, "-B", __file__, str(home), mode],
                stdout=subprocess.PIPE,
                text=True,
            )

        def finish(home):
            with start(home, "finish") as child:
                self.assertEqual(child.wait(timeout=20), 0)
            with sqlite3.connect(home / "state.sqlite") as db:
                self.assertEqual(
                    db.execute("pragma integrity_check").fetchone()[0], "ok"
                )
                self.assertEqual(
                    db.execute("select count(*) from results").fetchone()[0], 3
                )
                self.assertNotIn("uncommitted", dict(db.execute("select * from meta")))
                data = db.execute("select id,body from results order by id").fetchall()
            db.close()
            return data

        baseline = finish(self.home)
        for sig in (signal.SIGTERM, signal.SIGKILL):
            home = self.home / str(sig)
            home.mkdir()
            with start(home, "block") as child:
                try:
                    self.assertTrue(select.select([child.stdout], [], [], 15)[0])
                    self.assertEqual(child.stdout.readline().strip(), "waiting")
                    with self.assertRaises(BlockingIOError):
                        runner.connect(home, "recovery")
                    child.send_signal(sig)
                    self.assertEqual(
                        child.wait(timeout=10), 0 if sig == signal.SIGTERM else -9
                    )
                finally:
                    if child.poll() is None:
                        child.kill()
            with sqlite3.connect(home / "state.sqlite") as db:
                self.assertEqual(
                    dict(db.execute("select * from meta"))["checkpoint"], "train:1"
                )
                db.execute(
                    "create trigger protect before update on results begin select raise(abort,'repeat'); end"
                )
            db.close()
            self.assertEqual(finish(home), baseline)
            self.assertEqual(finish(home), baseline)

    def test_limits(self):
        with patch("runner.shutil.disk_usage") as disk:
            disk.return_value.free = 399 * 1024**2
            with self.assertRaisesRegex(RuntimeError, "disk"):
                runner.guard(self.home)
        with patch.dict(os.environ, FX_SERVICE="1"), patch(
            "runner.memory", return_value={"current": 316 * 1024**2}
        ):
            with self.assertRaisesRegex(RuntimeError, "memory"):
                runner.guard(self.home)
        with patch("runner.resource.getrusage") as usage:
            usage.return_value.ru_maxrss = 301 * 1024**2
            with self.assertRaisesRegex(RuntimeError, "RSS"):
                runner.guard(self.home)
        db, handle = runner.connect(self.home, "limits")
        self.addCleanup(handle.close)
        self.addCleanup(db.close)
        self.assertEqual(db.execute("pragma max_page_count").fetchone()[0], 98304)
        db.execute("pragma max_page_count=10")
        with self.assertRaises(sqlite3.OperationalError):
            runner.save(db, 0, dict(id="x", score=None, stage=2, data="x" * 100000))
        self.assertNotIn("checkpoint", dict(db.execute("select * from meta")))
        handler = runner.log_handler(self.home)
        for i in range(550):
            handler.emit(logging.makeLogRecord({"msg": "x" * 1024}))
        handler.close()
        files = list(self.home.glob("errors.log*"))
        self.assertEqual(len(files), 3)
        self.assertLessEqual(max(x.stat().st_size for x in files), 131072)

    def test_plan(self):
        from collections import defaultdict

        choices = defaultdict(set)
        windows = defaultdict(set)
        for p in research.configs():
            for k, v in vars(p).items():
                choices[k].add(v)
            windows[p.family, p.tf].add((p.start, p.width))
        self.assertEqual(len(windows), 77)
        self.assertTrue(all(x == set(research.WINDOWS) for x in windows.values()))
        self.assertEqual(choices["days"], set(range(1, 128)))
        for k, options in research.FIELDS.items():
            self.assertEqual(choices[k], set(options), k)
        self.assertEqual(len(set(benchmark.queue())), 28)

    def test_daily_and_tls(self):
        with patch.dict(
            os.environ,
            FX_SMTP_HOST="test.invalid",
            FX_SMTP_USER="user@example.invalid",
            FX_SMTP_PASSWORD="fixture-only",
            FX_MAIL_TO="recipient@example.invalid",
        ), patch("mailer.smtplib.SMTP_SSL") as smtp:
            client = smtp.return_value.__enter__.return_value
            client.send_message.return_value = {}
            db, handle = runner.connect(self.home, "daily")
            runner.daily(db, self.home, time.monotonic())
            db.close()
            handle.close()
            db, handle = runner.connect(self.home, "daily")
            self.addCleanup(handle.close)
            self.addCleanup(db.close)
            runner.daily(db, self.home, time.monotonic())
            smtp.assert_called_once()
            self.assertEqual(smtp.call_args.args[1], 465)
            ctx = smtp.call_args.kwargs["context"]
            self.assertTrue(ctx.check_hostname)
            self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)
            client.login.assert_called_once()
            msg = client.send_message.call_args.args[0]
            self.assertEqual(json.loads(msg.get_content())["unique"], 0)
            self.assertNotIn("fixture-only", msg.as_string())
            db.execute("delete from meta where key='reported'")
            runner.daily(db, self.home, time.monotonic())
            smtp.assert_called_once()
            smtp.side_effect = ssl.SSLError("fixture-only")
            with self.assertLogs(level="ERROR") as logs:
                self.assertFalse(mailer.deliver("test", "body"))
            self.assertNotIn("fixture-only", str(logs.output))

    def test_delivery_interrupted(self):
        db, lock = runner.connect(self.home, "mail")
        self.addCleanup(lock.close)
        self.addCleanup(db.close)
        with patch("runner.deliver", side_effect=InterruptedError) as send:
            with self.assertRaises(InterruptedError):
                runner.daily(db, self.home, time.monotonic())
            runner.daily(db, self.home, time.monotonic())
            send.assert_called_once()


if __name__ == "__main__":
    worker(Path(sys.argv[1]), sys.argv[2])
