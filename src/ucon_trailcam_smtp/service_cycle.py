"""One sequential service cycle; callbacks isolate network and local operations."""
import sqlite3

from ucon_trailcam_smtp.cloud_providers import PROVIDERS, get_provider
from ucon_trailcam_smtp.safe_diagnostics import error_fields


async def run_cycle(profiles, *, cloud, devices, download, deliver, alerts,
                    download_enabled, relay_uids=None, emit=print):
    """Cloud failures never prevent delivery of already verified originals.

    A relay may only be opened after this cycle's successful cloud check,
    using the same authenticated device response. All relays close before mail.
    SQLite failures abort the cycle rather than trying another operation.
    """
    failed = False
    try:
        status = await cloud()
    except sqlite3.Error:
        raise
    except Exception as exc:
        emit(f'Cloud cycle stopped; stage=cloud_cycle {error_fields(exc)}.')
        status = 'error'
    failed |= status != 'ok'
    if download_enabled and status in ('ok', 'partial'):
        eligible = relay_uids() if relay_uids is not None else None
        for p in profiles:
            key = getattr(p, 'queue_key', p.uid)
            if eligible is not None and key not in eligible and p.uid not in eligible:
                continue
            try:
                failed |= bool(await download(p, devices()))
            except sqlite3.Error:
                raise
            except Exception as exc:
                emit(f'Camera {p.name}: download stopped; stage=download {error_fields(exc)}.')
                failed = True
    elif download_enabled:
        emit('Cloud not ready; defer all camera downloads.')
    try:
        failed |= bool(alerts(status))
    except sqlite3.Error:
        raise
    except Exception as exc:
        emit(f'Alarm dispatch stopped; stage=alarm_dispatch {error_fields(exc)}.')
        failed = True
    try:
        failed |= bool(deliver(profiles))
    except sqlite3.Error:
        raise
    except Exception as exc:
        emit(f'Image delivery stopped; stage=delivery {error_fields(exc)}.')
        failed = True
    return int(failed)


async def run_provider_cycle(profiles, *, clouds, devices, download, deliver, alerts,
                             download_enabled, relay_keys=None, emit=print):
    """Gate downloads on each provider independently, then dispatch alarms and images."""
    active_providers = tuple(prov for prov in PROVIDERS if any(p.provider == prov for p in profiles))
    statuses = {}
    failed = False
    for prov in active_providers:
        try:
            statuses[prov] = await clouds[prov]()
        except sqlite3.Error:
            raise
        except Exception as exc:
            emit(f'Cloud cycle stopped; provider={prov} stage=cloud_cycle {error_fields(exc)}.')
            statuses[prov] = 'error'
        failed |= statuses[prov] != 'ok'
    if download_enabled:
        ready = {}
        for prov in active_providers:
            if statuses.get(prov) in ('ok', 'partial'):
                ready[prov] = relay_keys(prov) if relay_keys is not None else None
            else:
                emit(f'Cloud not ready; defer {get_provider(prov).display_name} camera downloads.')
        for p in profiles:
            if p.provider not in ready:
                continue
            eligible = ready[p.provider]
            if eligible is not None and p.queue_key not in eligible:
                continue
            try:
                failed |= bool(await download(p, devices(p.provider)))
            except sqlite3.Error:
                raise
            except Exception as exc:
                emit(f'Camera {p.name}: download stopped; stage=download {error_fields(exc)}.')
                failed = True
    try:
        failed |= bool(alerts(statuses))
    except sqlite3.Error:
        raise
    except Exception as exc:
        emit(f'Alarm dispatch stopped; stage=alarm_dispatch {error_fields(exc)}.')
        failed = True
    try:
        failed |= bool(deliver(profiles))
    except sqlite3.Error:
        raise
    except Exception as exc:
        emit(f'Image delivery stopped; stage=delivery {error_fields(exc)}.')
        failed = True
    return int(failed)
