import functools
from typing import Any, Callable, Dict, Tuple
from cachetools import TTLCache

# Global TTL cache for research tools (1024 entries, 1 hour TTL)
tool_cache = TTLCache(maxsize=1024, ttl=3600)


def _make_key(func_name: str, args: Tuple[Any, ...], kwargs: Dict[str, Any]) -> Tuple[Any, ...]:
    """Generates a hashable cache key from function name and arguments."""
    kw_items = tuple(sorted((k, str(v)) for k, v in kwargs.items()))
    arg_items = tuple(str(a) for a in args)
    return (func_name, arg_items, kw_items)


def cached_tool(cache: TTLCache = tool_cache) -> Callable:
    """Decorator to cache tool responses using TTLCache.
    Only caches successful responses (does not cache responses with 'error').
    """
    def decorator(func: Callable) -> Callable:
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            key = _make_key(func.__name__, args, kwargs)
            if key in cache:
                return cache[key]
            result = func(*args, **kwargs)
            # Only cache non-error responses
            if isinstance(result, dict) and "error" in result:
                return result
            cache[key] = result
            return result
        return wrapper
    return decorator


def clear_cache():
    """Clears all cached entries (useful for test isolation)."""
    tool_cache.clear()
