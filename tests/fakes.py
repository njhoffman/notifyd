"""Stand-ins for a Manager's scheduler and renderer. The GTK tests' child processes import them from here:
conftest.py would bring in all of pytest, half of what such a child takes to start."""


class FakeScheduler:
    """Timers on a clock the test moves with advance(ms)."""

    def __init__(self):
        self.time = 0
        self.timers = {}
        self.next = 1

    def now(self):
        return self.time

    def call_later(self, ms, fn):
        handle = self.next
        self.next += 1
        self.timers[handle] = (self.time + ms, fn)
        return handle

    def cancel(self, handle):
        self.timers.pop(handle, None)

    def advance(self, ms):
        end = self.time + ms
        while True:
            due = [(when, handle) for handle, (when, _fn) in self.timers.items() if when <= end]
            if not due:
                break
            when, handle = min(due)
            self.time = when
            _when, fn = self.timers.pop(handle)
            fn()
        self.time = end


class RecordingRenderer:
    def __init__(self):
        self.calls = []

    def show(self, n):
        self.calls.append(('show', n.id))

    def update(self, n):
        self.calls.append(('update', n.id))

    def close(self, nid):
        self.calls.append(('close', nid))
