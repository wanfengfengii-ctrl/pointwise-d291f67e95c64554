from .geometry import check_key
from .journal import Journal
from .pack import copy_pack
from .run import Run
from .visible import latest, sealed_entries


class Withdrawals:
    """Durable withdrawal fences.

    Journal documents are ('request'|'complete', key, through).  A request
    whose complete marker is absent stays a pending fence on reopen, so a
    crash between credential durability and physical cleanup is resumed.
    """

    def __init__(self, path):
        self.journal = Journal(path)
        self.completed = set()
        self.fences = {}
        self.pending = {}
        self._order = []
        for phase, key, through in self.journal.recover():
            receipt = (key, through)
            if phase == 'complete':
                self._remember(receipt)
                if self.pending.get(key) == through:
                    del self.pending[key]
                    self._order.remove(receipt)
            elif receipt not in self.completed and self.pending.get(key) != through:
                self.pending[key] = max(through, self.pending.get(key, 0))
                self._order.append(receipt)

    def _remember(self, receipt):
        key, through = receipt
        self.completed.add(receipt)
        self.fences[key] = max(through, self.fences.get(key, 0))

    def hidden(self, entry):
        bound = max(self.fences.get(entry.key, 0), self.pending.get(entry.key, 0))
        return entry.sequence <= bound

    def has_pending(self, receipt):
        key, through = receipt
        return self.pending.get(key) == through

    def begin(self, receipt, short_write):
        key, through = receipt
        self.journal.append(('request', *receipt), short_write)
        self.pending[key] = max(through, self.pending.get(key, 0))
        self._order.append(receipt)

    def finish(self, receipt):
        key, through = receipt
        self.journal.append(('complete', *receipt))
        self._remember(receipt)
        if self.pending.get(key) == through:
            del self.pending[key]
        if receipt in self._order:
            self._order.remove(receipt)

    def pending_receipts(self):
        return tuple(self._order)


def _cleanup_plan(store):
    """Pick sealed packs that still hold entries hidden by the active fence."""
    records = store._withdrawals
    entries_by_pack = {}
    for item in sealed_entries(store._runs):
        entries_by_pack.setdefault(item.pack, []).append(item)
    victims = []
    for pack, items in entries_by_pack.items():
        if any(records.hidden(item) for item in items):
            victims.append(pack)
    return entries_by_pack, victims


def _cleanup_once(store, progress):
    """Rewrite one contaminated pack at a time; return True if a pack was cleared."""
    with store._state:
        store._ensure_open()
        entries_by_pack, victims = _cleanup_plan(store)
        if not victims:
            return False
        victim = victims[0]
        victim_items = entries_by_pack[victim]
        head_sequences = {item.sequence for item in latest(store._runs, store._log.pending).values()}
        keep_sequences = set(head_sequences)
        for point in store._points.values():
            keep_sequences.update(item.sequence for item in point)
        selected = [item for item in victim_items
                    if not store._withdrawals.hidden(item) and item.sequence in keep_sequences]
        touched_runs = [run for run in store._runs
                        if any(item.pack == victim for item in run.entries)]
        catalog_names = tuple(run.name for run in store._runs)

    replacement_pack = None
    replacement_run = None
    rewritten = {}
    try:
        if selected:
            replacement_pack, rows = copy_pack(store._volume, selected)
            replacement_run = Run.write(store._layout.runs, rows)
        for run in touched_runs:
            remaining = tuple(item for item in run.entries if item.pack != victim)
            if remaining:
                rewritten[run.name] = Run.write(store._layout.runs, remaining)
    except Exception:
        if replacement_run is not None:
            replacement_run.remove(store._layout.runs)
        for run in rewritten.values():
            run.remove(store._layout.runs)
        if replacement_pack is not None:
            store._volume.remove(replacement_pack)
        raise

    with store._state:
        new_runs = []
        for run in store._runs:
            if run in touched_runs:
                if run.name in rewritten:
                    new_runs.append(rewritten[run.name])
            else:
                new_runs.append(run)
        if replacement_run is not None:
            new_runs.append(replacement_run)
        store._runs = tuple(new_runs)
        names = tuple(run.name for run in store._runs)
        if names != catalog_names:
            store._catalog.publish(names, store._catalog.head.through)
        for item in victim_items:
            store._locations.pop(item.sequence, None)
        if replacement_run is not None:
            store._locations.update((item.sequence, item) for item in replacement_run.entries)

    store._volume.remove(victim)
    for run in touched_runs:
        run.remove(store._layout.runs)
    if progress is not None:
        progress()
    return True


def cleanup_withdrawn(store, progress=None):
    """Physically erase the active withdrawal's payload, one pack per round."""
    with store._maintenance:
        while _cleanup_once(store, progress):
            pass


def withdraw(store, key, through, pause=None):
    check_key(key)
    receipt = (key, through)
    records = store._withdrawals
    with store._maintenance:
        with store._state:
            store._ensure_open()
            if type(through) is not int or not 1 <= through <= store._log.sequence:
                raise ValueError('invalid withdrawal confirmation bound')
            if receipt in records.completed:
                return receipt
            starting = not records.has_pending(receipt)
        if starting:
            store.flush()
            with store._state:
                records.begin(receipt, store._withdraw_short_write)
            if pause is not None:
                pause()
        cleanup_withdrawn(store, store._withdraw_cleanup)
        with store._state:
            records.finish(receipt)
        return receipt


def resume_pending(store):
    """Reopen path: honour durable request credentials that never completed."""
    records = store._withdrawals
    if not records.pending:
        return
    cleanup_withdrawn(store)
    with store._state:
        for receipt in records.pending_receipts():
            if records.has_pending(receipt):
                records.finish(receipt)
