from .compact import compact
from .geometry import check_key
from .journal import Journal


class Withdrawals:
    def __init__(self, path):
        self.journal = Journal(path)
        self.completed = set()
        self.fences = {}
        self.active = None
        for phase, key, through in self.journal.recover():
            if phase == 'complete':
                self._remember((key, through))

    def _remember(self, receipt):
        key, through = receipt
        self.completed.add(receipt)
        self.fences[key] = max(through, self.fences.get(key, 0))

    def hidden(self, entry):
        if entry.sequence <= self.fences.get(entry.key, 0):
            return True
        return (self.active is not None and entry.key == self.active[0]
                and entry.sequence <= self.active[1])

    def begin(self, receipt, short_write):
        self.journal.append(('request', *receipt), short_write)
        self.active = receipt

    def finish(self, receipt):
        self.journal.append(('complete', *receipt))
        self._remember(receipt)
        self.active = None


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
        store.flush()
        with store._state:
            records.begin(receipt, store._withdraw_short_write)
        if pause is not None:
            pause()
        compact(store, cleaned=store._withdraw_cleanup)
        with store._state:
            records.finish(receipt)
        return receipt
