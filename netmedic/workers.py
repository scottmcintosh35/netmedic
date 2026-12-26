"""Threads for work in the background.

Python's own pool finishes everything that was handed to it before the program can end. With many devices that do not answer,
that took minutes, and Docker kills a container after ten seconds. Here, what has not begun is dropped at the end.
"""
import queue
import threading

from . import journal

IDLE = 120                                             # seconds after which a thread without work ends


class Workers:
    """At most `limit` threads, which come and go with the work."""

    def __init__(self, limit, name):
        self.limit, self.name, self.jobs, self.lock, self.ended = limit, name, queue.Queue(), threading.Lock(), False
        self.threads, self.load = 0, 0                     # how many there are; how many jobs are running or waiting

    def submit(self, job, *args):
        with self.lock:
            if self.ended:
                return
            self.load += 1
            self.jobs.put((job, args))
            if self.load > self.threads and self.threads < self.limit:
                self.threads += 1
                threading.Thread(target=self._work, name=self.name, daemon=True).start()

    def _work(self):
        while True:
            try:
                job = self.jobs.get(timeout=IDLE)
            except queue.Empty:
                with self.lock:
                    if self.jobs.empty():
                        self.threads -= 1
                        return
                continue
            if job is None:
                return
            try:
                job[0](*job[1])
            except Exception:
                journal.trouble(self.name)
            finally:
                with self.lock:
                    self.load -= 1

    def stop(self):
        """Nothing new begins. What is running goes on until it is finished or the program ends."""
        with self.lock:
            self.ended = True
            try:
                while True:
                    self.jobs.get_nowait()
            except queue.Empty:
                pass
            for _ in range(self.threads):
                self.jobs.put(None)
