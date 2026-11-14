"""What other features plug into the booking form.

- ``register_model_suggestions(func)``: ``func()`` returns ``[(name, gb), ...]``,
  the models offered in the list.
- ``register_model_resolver(func)``: ``func(name)`` returns ``(gb, None)`` or
  ``(None, why not)``. With one registered, nobody types the RAM: it comes
  from the model, and a model it does not know cannot be booked.
- ``register_cached_models(func)``: ``func()`` returns the names already in
  the machines' shared cache, which start without downloading anything: a
  list, or a dict of each name and the machines (numbers) that have it.
- ``register_model_normalizer(func)``: ``func(text)`` returns ``(name, None)``
  or ``(None, why not)``: turns what was typed (a link, say) into the name a
  booking keeps.
- ``register_start_times(func)``: ``func()`` returns each model (lowercase)
  and the seconds it takes to start, for the list to say.
"""

_suggestions = []
_resolvers = []
_cached = []
_normalizers = []
_start_times = []


def _add(registry, func):
    if func not in registry:
        registry.append(func)


def register_model_suggestions(func):
    _add(_suggestions, func)


def register_model_resolver(func):
    _add(_resolvers, func)


def register_cached_models(func):
    _add(_cached, func)


def register_model_normalizer(func):
    _add(_normalizers, func)


def register_start_times(func):
    _add(_start_times, func)


def start_times() -> dict[str, int]:
    """Each model (lowercase) and the seconds it takes to start."""
    out = {}
    for func in _start_times:
        for name, seconds in (func() or {}).items():
            out.setdefault(str(name).lower(), seconds)
    return out


def start_minutes() -> dict[str, int]:
    """The same, in whole minutes (at least one), which is all a person
    choosing needs."""
    return {name: max(1, round(s / 60)) for name, s in start_times().items()}


def normalize_model(text: str):
    """(name, None) from the first normaliser, or the text as it came."""
    for func in _normalizers:
        return func(text)
    return text, None


def model_suggestions() -> list[tuple[str, int]]:
    seen, out = set(), []
    for func in _suggestions:
        for name, gb in func() or []:
            if name not in seen:
                seen.add(name)
                out.append((name, gb))
    return out


def resolves_models() -> bool:
    return bool(_resolvers)


def resolve_model(name: str):
    """(gb, None) from the first resolver, or (None, why not)."""
    for func in _resolvers:
        return func(name)
    return None, None


def cached_where() -> dict[str, list[int]]:
    """Each cached model (lowercase) and the machines that have it, when the
    feature that knows says so (an empty list when it does not)."""
    out = {}
    for func in _cached:
        found = func() or []
        pairs = found.items() if isinstance(found, dict) else ((n, []) for n in found)
        for name, nodes in pairs:
            where = out.setdefault(str(name).lower(), [])
            where.extend(n for n in nodes or [] if n not in where)
    for where in out.values():
        where.sort()
    return out


def cached_models() -> set[str]:
    return set(cached_where())


def cached_spelling() -> dict[str, str]:
    """Each cached model (lowercase) and the name as the machines spell it,
    which is the one to book (the cache folder keeps the case)."""
    out = {}
    for func in _cached:
        found = func() or []
        for name in found.keys() if isinstance(found, dict) else found:
            out.setdefault(str(name).lower(), str(name))
    return out
