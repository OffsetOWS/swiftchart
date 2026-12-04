"""Immutable JSON provenance shared safely across pandas slices and copies.

Pandas deep-copies attrs on ordinary indexing. Raw provider candles must remain
available for auditing, without copying thousands of raw records per operation.
"""


def _immutable(*_args, **_kwargs):
    raise TypeError("Candle provenance is immutable")


class FrozenDict(dict):
    __slots__ = ()
    __setitem__ = __delitem__ = clear = pop = popitem = setdefault = update = __ior__ = _immutable

    def __deepcopy__(self, memo):
        return self


class FrozenList(list):
    __slots__ = ()
    __setitem__ = __delitem__ = append = clear = extend = insert = pop = remove = reverse = sort = __iadd__ = __imul__ = _immutable

    def __deepcopy__(self, memo):
        return self


def freeze_provenance(value):
    if isinstance(value, (FrozenDict, FrozenList)):
        return value
    if isinstance(value, dict):
        return FrozenDict((key, freeze_provenance(item)) for key, item in value.items())
    if isinstance(value, list):
        return FrozenList(freeze_provenance(item) for item in value)
    if isinstance(value, tuple):
        return tuple(freeze_provenance(item) for item in value)
    return value


def prepare_candle_provenance(frame):
    if "source_snapshot" in frame.attrs:
        frame.attrs["source_snapshot"] = freeze_provenance(frame.attrs["source_snapshot"])
    return frame
