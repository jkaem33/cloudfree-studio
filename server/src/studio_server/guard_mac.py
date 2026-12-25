"""Mac half of the Offline and Enterprise guard: does macOS still keep the rules of `scripts/enterprise_launcher.py`?

The profile names system services, and Apple renames or replaces those without a word. So the server tries at each
start, from inside the lock, whether the rules hold. Nothing here leaves the computer or starts a program.
"""

import ctypes
import os
import threading

NOT_PRIVILEGED = 1100  # BOOTSTRAP_NOT_PRIVILEGED, servers/bootstrap.h: the sandbox refused. An unknown name gives 1102
OPERATIONS = ("lsopen", "appleevent-send", "job-creation")  # start or command a program outside the lock
IPV4, LOCAL_ONLY = 1, 0xFFFFFFFF  # kDNSServiceProtocol_IPv4, kDNSServiceInterfaceIndexLocalOnly, dns_sd.h
GLOBAL_BLOCK = 1 << 28  # BLOCK_IS_GLOBAL, Block_private.h


class _Block(ctypes.Structure):
    """A block of C without captured variables. macOS takes its answers to the resolver only as a block."""

    _fields_ = [("isa", ctypes.c_void_p), ("flags", ctypes.c_int), ("reserved", ctypes.c_int),
                ("invoke", ctypes.c_void_p), ("descriptor", ctypes.c_void_p)]


def _lookup(name):
    system = ctypes.CDLL(None)
    port = ctypes.c_uint.in_dll(system, "bootstrap_port")
    return system.bootstrap_look_up(port, name.encode(), ctypes.byref(ctypes.c_uint()))


def _allowed(operation):
    """0 = allowed, 1 = denied, -1 = this macOS does not know the operation."""
    return ctypes.CDLL(None).sandbox_check(os.getpid(), operation.encode(), 0)


def _resolver_answers(seconds=5):
    """Ask the resolver for `localhost`, on this computer only, the way the libraries of macOS do.

    This finds the service under whatever name it has. None = neither an answer nor a refusal.
    """
    dns, pointer, number = ctypes.CDLL("/usr/lib/libdns_services.dylib"), ctypes.c_void_p, ctypes.c_uint32
    seen, done = [], threading.Event()

    def block(answered, *kinds):
        def call(*_):
            seen.append(answered)
            done.set()

        function = ctypes.CFUNCTYPE(None, pointer, *kinds)(call)
        size = (ctypes.c_ulong * 2)(0, ctypes.sizeof(_Block))
        kind = ctypes.addressof(pointer.in_dll(dns, "_NSConcreteGlobalBlock"))
        made = _Block(kind, GLOBAL_BLOCK, 0, ctypes.cast(function, pointer), ctypes.addressof(size))
        _kept.append((made, function, size))  # macOS may call it once more after the end
        return ctypes.byref(made)

    dns.dispatch_queue_create.restype = dns.dnssd_getaddrinfo_create.restype = pointer
    queue = pointer(dns.dispatch_queue_create(b"studio.lock", None))
    question = pointer(dns.dnssd_getaddrinfo_create())
    for name, value in (("flags", number(0)), ("hostname", ctypes.c_char_p(b"localhost")), ("protocols", number(IPV4)),
                        ("interface_index", number(LOCAL_ONLY)), ("queue", queue),
                        ("result_handler", block(True, pointer, ctypes.c_size_t)),
                        ("event_handler", block(False, ctypes.c_int, ctypes.c_int32))):
        getattr(dns, f"dnssd_getaddrinfo_set_{name}")(question, value)
    dns.dnssd_getaddrinfo_activate(question)
    done.wait(seconds)
    first = seen[0] if seen else None
    dns.dnssd_getaddrinfo_invalidate(question)
    return first


_kept = []


def check_sandbox(services):
    """Raise RuntimeError unless the lock refuses `services`, the resolver and the ways to start other programs."""
    try:
        reached = [name for name in services if _lookup(name) != NOT_PRIVILEGED]
        reached += [name for name in OPERATIONS if _allowed(name) != 1]
        if _resolver_answers() is not False:
            reached.append("name resolution")
    except (OSError, AttributeError, ValueError) as exc:  # a library or function is gone
        raise RuntimeError(f"The lock cannot be checked: {exc}") from exc
    if reached:
        raise RuntimeError(f"The lock does not hold: {', '.join(reached)}")
