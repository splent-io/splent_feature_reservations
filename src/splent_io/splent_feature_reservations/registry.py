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
- ``register_start_estimator(func)``: ``func([(name, gb, cached), ...])``
  returns each model (lowercase) and ``(seconds, measured)``: what its start
  will take, download included when it is not cached, and whether that was
  measured or worked out (from its size, say).
- ``register_node_preference(func)``: ``func(user)`` returns the machines
  (numbers) where that person's bookings had better go (where their group's
  data is): a booking goes there when it fits, and elsewhere when it does not.
- ``register_memory_floor(func)``: ``func(reservation)`` returns ``(gb,
  None)``, the least memory a running booking can be given now without
  breaking what it runs, or ``(None, why not)`` when that cannot be known
  now. Without one, a running booking can be given any size.
- ``register_model_nodes(func)``: ``func(name)`` returns ``(machines, why)``:
  the machines (numbers) that can serve that model, and why the others
  cannot; ``(None, "")`` when it cannot be told now (any machine then). A
  model booking goes only where every one of them says it can be served.
"""

_suggestions = []
_resolvers = []
_cached = []
_normalizers = []
_start_times = []
_estimators = []
_preferences = []
_floors = []
_model_nodes = []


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


def register_start_estimator(func):
    _add(_estimators, func)


def register_node_preference(func):
    _add(_preferences, func)


def register_memory_floor(func):
    _add(_floors, func)


def register_model_nodes(func):
    _add(_model_nodes, func)


def model_nodes(name):
    """The machines that can serve model ``name``: ``(a set, why the
    rest cannot)``, or ``(None, "")`` when nothing says (any machine). One
    that fails says nothing: a booking is never refused because of it."""
    allowed, why = None, ""
    for func in _model_nodes:
        try:
            nodes, reason = func(name)
        except Exception:
            from flask import current_app

            current_app.logger.exception("a model's machines could not be told")
            continue
        if nodes is None:
            continue
        nodes = {int(n) for n in nodes}
        allowed = nodes if allowed is None else allowed & nodes
        why = why or str(reason or "")
    return allowed, why


def memory_floor(reservation):
    """The least memory ``reservation`` can be given now: ``(gb, None)``,
    the highest the floors ask for (0 without any), or ``(None, why not)``
    when one cannot tell. One that fails cannot tell either: shrinking
    blind could kill what runs."""
    least = 0
    for func in _floors:
        try:
            gb, why_not = func(reservation)
        except Exception:
            from flask import current_app

            current_app.logger.exception("a memory floor failed")
            return None, None
        if gb is None:
            return None, why_not
        least = max(least, int(gb))
    return least, None


def preferred_nodes(user) -> set:
    """The machines the preferences ask for ``user``: one that fails is left
    out, so a booking is never refused because of it."""
    out = set()
    if user is None:
        return out
    for func in _preferences:
        try:
            out |= {int(n) for n in (func(user) or ())}
        except Exception:
            from flask import current_app

            current_app.logger.exception("a node preference failed")
    return out


def _minutes(seconds) -> int:
    return max(1, round(seconds / 60))


def start_estimates(models) -> dict[str, dict]:
    """For each ``(name, gb, cached)``: ``{"minutes", "measured",
    "download"}`` by its lowercase name, when something knows. Without an
    estimator, the start times measured (from the disk)."""
    models = [(str(n), gb, bool(c)) for n, gb, c in models]
    cached = {n.lower(): c for n, _gb, c in models}
    out = {}
    for func in _estimators:
        for name, (seconds, measured) in (func(models) or {}).items():
            name = str(name).lower()
            out.setdefault(name, (seconds, bool(measured), not cached.get(name, True)))
    if not _estimators:
        known = start_times()
        out = {n: (known[n], True, False) for n in cached if n in known}
    return {
        name: {"minutes": _minutes(seconds), "measured": measured, "download": download}
        for name, (seconds, measured, download) in out.items()
        if seconds and seconds > 0
    }


def start_estimate(name: str, gb, cached: bool):
    """The same for one model, or None."""
    return start_estimates([(name, gb, cached)]).get(str(name).lower())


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
    return {name: _minutes(s) for name, s in start_times().items()}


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
