"""Read the DL04 relay directory for one device already selected on the owner account."""
from socket import AF_INET, SOCK_DGRAM, socket
from time import monotonic

from . import p4p_relay
from .dl04_metrics import Meter
from .p4p_relay import (
    DIRECTORY_PORT as _PORT,
)
from .p4p_relay import (
    DIRECTORY_QUORUM as _QUORUM,
)
from .p4p_relay import (
    DIRECTORY_REPLY_SIZE as _REPLY_SIZE,
)
from .p4p_relay import (
    MASTER_PINS as _MASTER_PINS,
)
from .p4p_relay import (
    DirectoryEvidence,
    RelayEndpoint,
    normalize_endpoint,
    relay_address,
)
from .p4p_relay import (
    resolve_master as _resolve,
)

__all__ = [
    'AF_INET',
    'SOCK_DGRAM',
    'DirectoryEvidence',
    'RelayEndpoint',
    '_MASTER_PINS',
    '_PORT',
    '_QUORUM',
    '_REPLY_SIZE',
    '_query',
    '_resolve',
    'agree',
    'agree_endpoints',
    'candidate_endpoints',
    'candidates',
    'discover_relay_endpoints',
    'discover_relays',
    'normalize_endpoint',
    'relay_address',
]


def candidate_endpoints(packet: bytes, uid: bytes) -> tuple[RelayEndpoint, ...]:
    """Parse 152-byte 0x00821052 directory IPv4 slots using per-slot flags and BE16 ports."""
    return p4p_relay.candidate_endpoints(packet, uid)


candidates = candidate_endpoints


async def _query(master: str, request: bytes, uid: bytes, report: DirectoryEvidence) -> tuple[RelayEndpoint, ...]:
    """One connected ephemeral socket and one UID-only datagram per distinct server."""
    return await p4p_relay.query_directory_master(master, request, uid, report, socket_factory=socket)


async def discover_relay_endpoints(
    uid: str,
    report: DirectoryEvidence,
    *,
    reference: str | None = None,
    meter: Meter | None = None,
) -> tuple[RelayEndpoint, ...]:
    """Return fresh, corroborated (ip, port) endpoints. No token, password, wake or static fallback."""
    return await p4p_relay.discover_relay_endpoints(
        uid,
        report,
        reference=reference,
        meter=meter,
        master_pins=_MASTER_PINS,
        socket_factory=socket,
        clock=monotonic,
    )


discover_relays = discover_relay_endpoints


def agree_endpoints(
    replies: list[tuple[RelayEndpoint, ...]],
    report: DirectoryEvidence,
    *,
    reference: str | None = None,
) -> tuple[RelayEndpoint, ...]:
    """Require one ordered endpoint list from at least three distinct peers and a strict majority."""
    return p4p_relay.agree_endpoints(replies, report, reference=reference)


agree = agree_endpoints
