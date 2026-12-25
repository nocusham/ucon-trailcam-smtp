"""Checkout-only interlocks around the worker's existing callback and transport boundaries."""
import smtplib
import socket
import time
from collections import Counter
from contextlib import contextmanager
from dataclasses import asdict
from unittest.mock import patch

from ucon_trailcam_smtp import camera_smtp, cloud_api, trailcam_service as worker
from ucon_trailcam_smtp.camera.dl04_discovery import DirectoryEvidence
from ucon_trailcam_smtp.camera.dl04_metrics import Meter
from ucon_trailcam_smtp.safe_diagnostics import KINDS, SMTP_STAGES, allowed, error_kind
from ucon_trailcam_smtp.service_download import plan_download
from ucon_trailcam_smtp.smtp_transport import SafeSMTPFailure, SMTPSizeLimit

from . import dl04_coverage as coverage
from . import dl04_pcap as pcap
from . import dl04_record as record
from .dl04_delivery import digest


class Transfer:
    """One meter and directory report per actual selection, including failed attempts."""

    def __init__(self, trial, number):
        self.trial, self.number = trial, number
        self.directory = DirectoryEvidence()
        self.meter = Meter(number=number, notify=self.mark, guard=trial.check)
        self.offset = record._request_boundary()
        self.observed = Counter()
        self.meter.mark('read_start')

    def reconcile(self, *, final=False):
        end = record._request_boundary()
        with pcap.private_file(record.active().raw) as stream:
            for _, data, original in pcap.packets(stream, begin=self.offset, end=end):
                if len(data) != original:
                    raise ValueError
                info = pcap.classify(data)
                if info and info[0] in ('directory', 'relay'):
                    scope, direction, size = info
                    self.observed[scope, direction] += 1
                    self.observed[scope, direction + '_bytes'] += size
        self.offset = end
        for scope, totals in [('directory', self.directory.udp), ('relay', self.meter.data.relay_udp)]:
            if totals.possibly_truncated:
                raise ValueError
            for key in ('sent', 'received', 'sent_bytes', 'received_bytes'):
                difference = self.observed[scope, key] - getattr(totals, key)
                if difference < 0 or (final and difference):
                    raise ValueError

    def mark(self, label):
        record.event(label, 'native', self.number, cycle=self.trial.cycle)
        if label in ('directory_end', 'wake_ack', 'bound', 'settings_reply', 'list_validated',
                     'metadata_reply', 'last_block'):
            self.reconcile()
        if label == 'directory_end':
            udp = self.directory.udp
            if not (1 <= udp.sent <= 6 and udp.received):
                raise ValueError

    def finish(self):
        self.reconcile(final=True)
        data = self.meter.data
        required = ('directory_end', 'wake_ack', 'bound', 'list_validated', 'metadata_reply',
                    'data_request', 'last_block', 'verified', 'local_closed')
        if (not all(k in data.at_ms for k in required) or not data.verified_bytes
                or not 1 <= data.by_phase['wake'].sent <= 8):
            raise ValueError

    def save(self):
        record.attempt({'measurements': asdict(self.meter.data), 'directory': asdict(self.directory)})


def smtp_failure(exc, *, submitting):
    """Expose the transport stage and error class without a server response or message data."""
    if isinstance(exc, SMTPSizeLimit):
        return dict(stage='ehlo', category='size_limit')
    if isinstance(exc, SafeSMTPFailure):
        return dict(stage=allowed(exc.diagnostic_stage, SMTP_STAGES),
                    category=allowed(exc.diagnostic_kind, KINDS))
    return dict(stage='submission' if submitting else 'setup', category=error_kind(exc))


class Mail:
    def __init__(self, trial):
        self.trial = trial
        self.last = None
        self.pacing = None
        self.counts = Counter()
        self.incident = None
        self.pending_close = None

    def reservation(self, db, kind, message):
        mid, = message.get_all('Message-ID', [])
        if (db.in_transaction or not mid or message.get_all('Cc') or message.get_all('Bcc')
                or message.get_all('To') != [self.trial.profile.recipient]
                or message.get_all('From') != [self.trial.profile.sender]):
            raise ValueError
        pacing, = db.execute('SELECT last_attempt_ns FROM smtp_pacing WHERE id=1').fetchone()
        if self.pacing is not None and pacing - self.pacing < 30 * 10**9:
            raise ValueError
        self.pacing = pacing
        if kind == 'image':
            row, = db.execute('''SELECT e.camera_uid,e.itemid,e.state,d.accepted_utc,f.sha256
                              FROM deliveries d JOIN events e USING(camera_uid,itemid)
                              JOIN downloads f USING(camera_uid,itemid) WHERE message_id=?''', (str(mid),))
            uid, ident, state, accepted, sha = row
            attachment, = message.iter_attachments()
            if (uid != self.trial.uid or ident not in self.trial.seen or state != 'uncertain'
                    or accepted is not None or digest(attachment.get_payload(decode=True)) != sha):
                raise ValueError
        else:
            row, = db.execute("""SELECT category,scope,first_failure,recovered_utc FROM alert_deliveries
                              WHERE message_id=? AND outcome='uncertain'""", (str(mid),))
            if row[-1] is None:
                if self.incident is not None:
                    raise ValueError
                self.incident = row[:3]
            elif self.incident != row[:3]:
                raise ValueError

    def submit(self, db, kind, message, send):
        trial = self.trial
        port = trial.profile.port
        original = smtplib.SMTP.send_message
        lookup = socket.getaddrinfo
        split = None

        def first_address(host, number, *args, **kwargs):
            # smtplib uses create_connection, which normally tries every resolved address.
            if host != trial.profile.host or number != port:
                raise ValueError
            addresses = lookup(host, number, *args, **kwargs)
            record._request_boundary()
            return addresses[:1]

        def submit_once(client, msg, *args, **kwargs):
            nonlocal split
            if msg is not message or split is not None:
                raise ValueError
            trial.check()
            split = record._request_boundary()
            try:
                coverage.verify(raw, begin, split, port=port, kind='setup')
            except Exception:
                trial.stop('smtp_capture')
                raise SafeSMTPFailure('Incomplete SMTP setup capture') from None
            trial.check()
            return original(client, msg, *args, **kwargs)

        try:
            trial.check()
            if (self.pending_close is not None or self.counts[kind] >= trial.limits[kind] or
                    self.last is not None and time.monotonic() - self.last < 30):
                raise ValueError
            self.reservation(db, kind, message)
            raw = record.active().raw
            self.counts[kind] += 1
            record.event(kind + '_connect', cycle=trial.cycle)
            begin = record._request_boundary()
            self.last = time.monotonic()
        except Exception:
            trial.stop('mail_guard')
            raise SafeSMTPFailure('Blocked before connection') from None
        try:
            with (patch.object(smtplib.SMTP, 'send_message', submit_once),
                  patch.object(socket, 'getaddrinfo', first_address)):
                send()
        except BaseException as exc:
            trial.stop('smtp', smtp_failure=smtp_failure(exc, submitting=split is not None))
            raise
        # Never turn an actual acceptance into a failed submission. Commit its receipt,
        # then stop the worker before any further action if the recording is incomplete.
        try:
            end = record._request_boundary()
            exchange = coverage.verify(raw, begin, end, port=port, kind=kind, split=split)
            self.pending_close = exchange, time.monotonic_ns()
            record.event('exchange', kind=kind, begin=begin, split=split, end=end)
        except Exception:
            trial.stop('smtp_capture')

    def finish_capture(self):
        """Only wait for buffered traffic once the worker has committed its receipt."""
        if self.pending_close is None:
            return
        self.trial.check()
        exchange, started = self.pending_close
        try:
            time.sleep(0.5)
            end = record._request_boundary()
            if end != exchange.end:
                coverage.verify_close(record.active().raw, exchange, end, self.trial.profile.port)
                if time.monotonic_ns() - started > coverage.SMTP_CLOSE_LIMIT_NS:
                    raise ValueError
                record.event('smtp_close', begin=exchange.end, end=end)
            self.pending_close = None
        except Exception:
            self.trial.stop('smtp_capture')
            raise


@contextmanager
def interlocks(trial):
    """Scope all adapters to the isolated, single-worker child. Keep the installed service unchanged."""
    cycle = worker.run_cycle
    download_one = worker.download_one
    route = camera_smtp.route_batch
    sender = worker.smtp_sender
    query = cloud_api.list_cloud_events
    prune = worker.prune_history
    mail = trial.mail

    async def events(client, headers, uid, begin, end):
        response = await query(client, headers, uid, begin, end)
        for item in response['items']:
            if (not isinstance(item, dict) or type(item.get('et_utc')) is not int
                    or item.get('uid', item.get('device_uid')) != trial.uid
                    or (begin <= item['et_utc'] <= end
                        and (type(item.get('type')) is not int or item['type'] != 1))):
                trial.stop('unexpected_identity')
                raise ValueError
        return response

    async def download(db, args, profile, devices, policy, settings, **kwargs):
        trial.check()
        trial.poll(db)
        plan = plan_download(db, profile.uid, int(time.time()), 1)
        if not plan:
            # If selection changes between the two decisions, block at the very
            # first native guard, before directory DNS or a wake.
            def unexpected():
                trial.stop('unplanned_read')
                raise ValueError
            return await download_one(db, args, profile, devices, policy, settings,
                                      meter=Meter(guard=unexpected), **kwargs)
        if trial.reads >= trial.limits['image'] or plan[2] != [next(reversed(trial.seen))]:
            trial.stop('read_limit')
            raise ValueError
        trial.reads += 1
        attempt = Transfer(trial, trial.reads)
        try:
            result = await download_one(db, args, profile, devices, policy, settings,
                                        meter=attempt.meter, directory=attempt.directory, **kwargs)
            if not result:
                attempt.finish()
                trial.downloaded(db, plan[2][0])
            return result
        finally:
            attempt.save()

    async def strict(profiles, *, cloud, download, alerts, deliver, **kwargs):
        # The regular worker can dispatch old images after a cloud failure. Only enter
        # each real callback once the preceding one has positively completed.
        ready = False

        async def checked_download(*args):
            nonlocal ready
            if not ready:
                return 1
            ready = False
            result = await download(*args)
            ready = not result
            return result

        async def checked_poll():
            nonlocal ready
            try:
                status = await cloud()
            except Exception:
                trial.stop('cloud')
                raise
            ready = status == 'ok'
            if not ready:
                trial.stop('cloud')
            return status

        def checked_alerts(status):
            nonlocal ready
            if not ready or trial.db is None:
                trial.stop('download')
                return 1
            ready = False
            trial.check()
            result = alerts(status)
            if not result:
                mail.finish_capture()
            ready = not result
            return result

        def checked_images(selected):
            if not ready:
                trial.stop('alerts')
                return 1
            trial.check()
            result = deliver(selected)
            if not result:
                mail.finish_capture()
            return result

        return await cycle(profiles, cloud=checked_poll, download=checked_download, alerts=checked_alerts,
                           deliver=checked_images, **kwargs)

    def images(db, *args, send_message, **kwargs):
        def send(msg, *params):
            mail.submit(db, 'image', msg, lambda: send_message(msg, *params))
        return route(db, *args, send_message=send, environ=trial.values, **kwargs)

    def alerts(settings):
        send = sender(settings, environ=trial.values)
        return lambda msg: mail.submit(trial.db, 'alert', msg, lambda: send(msg))

    def preview(db, now, days, *, apply):
        return prune(db, now, days, apply=False)

    with (patch.object(worker, 'run_cycle', strict), patch.object(worker, 'download_one', download),
          patch.object(cloud_api, 'list_cloud_events', events),
          patch.object(worker, 'smtp_sender', alerts), patch.object(camera_smtp, 'route_batch', images),
          patch.object(worker, 'prune_history', preview)):
        yield
