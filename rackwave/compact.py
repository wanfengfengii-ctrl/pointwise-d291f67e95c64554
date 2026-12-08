from .pack import copy_pack
from .run import Run
from .visible import latest, sealed_entries


def compact(store, pause=None, *, cleaned=None):
    with store._maintenance:
        with store._state:
            store._ensure_open()
            inputs = store._runs
            if not inputs:
                return None
            sealed = tuple(sealed_entries(inputs))
            old_packs = tuple(dict.fromkeys(item.pack for item in sealed))
            head = latest(inputs, store._log.pending)
            keep = {item.sequence for item in head.values() if not store._withdrawals.hidden(item)}
            for point in store._points.values():
                keep.update(item.sequence for item in point)
            selected = [item for item in sealed if item.sequence in keep]

        output = None
        output_pack = None
        rows = ()
        try:
            if selected:
                output_pack, rows = copy_pack(store._volume, selected)
                output = Run.write(store._layout.runs, rows)
            if pause is not None:
                pause()
        except Exception:
            if output is not None:
                output.remove(store._layout.runs)
            if output_pack is not None:
                store._volume.remove(output_pack)
            raise

        with store._state:
            names = (output.name,) if output is not None else ()
            store._catalog.publish(names, store._catalog.head.through, store._compact_short_write)
            store._runs = (output,) if output is not None else ()
            for item in sealed:
                store._locations.pop(item.sequence, None)
            store._locations.update((item.sequence, item) for item in rows)

        for name in old_packs:
            store._volume.remove(name)
            if cleaned is not None:
                cleaned()
        for run in inputs:
            run.remove(store._layout.runs)
        return output.name if output is not None else None
