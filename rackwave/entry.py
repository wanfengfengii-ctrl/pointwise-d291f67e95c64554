from dataclasses import dataclass, replace


@dataclass(frozen=True)
class Entry:
    key: str
    sequence: int
    pack: str
    start: int
    size: int
    peak: int

    def in_pack(self, pack, start):
        return replace(self, pack=pack, start=start)

    def encode(self):
        return [self.key, self.sequence, self.pack, self.start, self.size, self.peak]

    @classmethod
    def decode(cls, item):
        return cls(*item)
