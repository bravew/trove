"""Local render status. Only the coordinator publishes snapshots."""
import json
import os
import re
import sys
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from uuid import uuid4

from .common import RoughCutError, ensure_within, job_from_args, read_json, write_json

_current = ContextVar("render", default=None)


def update(stage, **counts):
    run = _current.get()
    if run:
        run.update(stage, counts)


class Run:
    def __init__(self, folder, args):
        now = time.time()
        ident = uuid4().hex[:12]
        self.path = folder / f"{ident}.json"
        self.data = dict(run=ident, command=args.command, scene=getattr(args, "scene", None),
                         pid=os.getpid(), started=now, advanced=now, state="running", stage="preparing")
        self.lock = threading.Lock()
        self.stop = threading.Event()

    def publish(self):
        self.data["heartbeat"] = time.time()
        write_json(self.path, self.data)

    def update(self, stage, counts):
        with self.lock:
            changed = stage != self.data["stage"]
            self.data.update(stage=stage, advanced=time.time(), **counts)
            if changed or time.time() - self.data["heartbeat"] >= 2:
                self.publish()

    def beat(self):
        while not self.stop.wait(5):
            with self.lock:
                self.publish()


@contextmanager
def tracking(args):
    if args.command != "preview" and not (args.command == "export" and args.to == "mp4" and not args.estimate):
        yield
        return
    import fcntl

    job = job_from_args(args)
    if not job.job_file.is_file():
        job.load()
    folder = ensure_within(job.directory, job.directory / "progress")
    folder.mkdir(exist_ok=True)
    # Preview and delivery share generated galleries and cleanup paths.
    with ensure_within(folder, folder / "render.lock").open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RoughCutError("a render is already running for this job. Use autocut progress") from None
        run = Run(folder, args)
        run.publish()
        write_json(folder / "latest.json", {"run": run.data["run"]})
        print(f"autocut {args.command} · run {run.data['run']}", file=sys.stderr, flush=True)
        thread = threading.Thread(target=run.beat, daemon=True)
        thread.start()
        token = _current.set(run)
        state = "failed"
        try:
            yield
            state = "done"
        except KeyboardInterrupt:
            state = "cancelled"
            raise
        finally:
            _current.reset(token)
            run.stop.set()
            thread.join()
            run.data.update(state=state, finished=time.time())
            run.publish()


def snapshot(folder, ident):
    if not re.fullmatch("[a-f0-9]{12}", ident):
        raise RoughCutError("invalid render ID")
    data = read_json(ensure_within(folder, folder / f"{ident}.json"))
    now = time.time()
    data["elapsed_s"] = max(0, int(data.get("finished", now) - data["started"]))
    data["idle_s"] = max(0, int(data.get("finished", now) - data["advanced"]))
    if data["state"] == "running":
        try:
            os.kill(data["pid"], 0)
        except ProcessLookupError:
            data["state"] = "interrupted"
        except PermissionError:
            pass
        if data["state"] == "running" and now - data["heartbeat"] > 20:
            data["state"] = "stale"
    return data


def line(data):
    stage = data["stage"]
    if data["state"] == "done":
        stage = f"{data['segments_done']} segments · {data['reused']} cached" if "segments_done" in data else "finished"
    elif stage == "picture":
        pct = 100 * data["frames_done"] // data["frames_total"]
        stage += f" {pct}% · {data['segments_done']}/{data['segments_total']} segments · {data['reused']} cached"
    elif stage == "galleries":
        stage += f" {data['galleries_done']}/{data['galleries_total']}"
    minutes, seconds = divmod(data["elapsed_s"], 60)
    mode = "Preview" if data["command"] == "preview" else "Final MP4"
    if data["scene"]:
        mode += " " + data["scene"]
    return f"{mode} · {data['state']} · {stage} · {minutes:02}:{seconds:02} elapsed · {data['run']}"


def show(args):
    job = job_from_args(args)
    folder = ensure_within(job.directory, job.directory / "progress")
    tty = args.follow and sys.stdout.isatty() and not args.json
    try:
        ident = args.run or read_json(ensure_within(folder, folder / "latest.json"))["run"]
        while True:
            data = snapshot(folder, ident)
            more = args.follow and data["state"] == "running"
            print(json.dumps(data) if args.json else ("\033[2K" if tty else "") + line(data),
                  end="\r" if tty and more else "\n", flush=True)
            if not more:
                return 0 if data["state"] in ("running", "done") else 1
            time.sleep(2)
    except FileNotFoundError:
        raise RoughCutError("no matching render recorded for this job") from None
    except (KeyError, TypeError, ValueError, ZeroDivisionError, OverflowError) as exc:
        raise RoughCutError("invalid render progress file") from exc
    except KeyboardInterrupt:
        return 130
