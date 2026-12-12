# Revierwelt SMTP port 5465 verification report

**Overall result · Failed**

Server identity verification for `smtp.revierwelt.de:5465` failed on December 7, 2026 with `SSLCertVerificationError`, verification code **18** (`self-signed certificate`). The acceptance test stopped before SMTP authentication or message submission. A separate certificate inspection at 07:49:25 CET found that the presented certificate named only `devextern03`. SMTP acceptance and the portal import of a new synthetic JPEG were untested. The forum report prompted the port 5465 diagnostic. The later DL04 camera-to-portal check passed on the documented port 5025. [Revierwelt setup guide](https://wiki.revierwelt.de/index.php/knowledge-base/wildkamera-per-e-mail-mit-revierwelt-verbinden/) · [DL04 live evidence](TEST_EVIDENCE.md#revierwelt-dl04-live-delivery-2026-12-12)

## 1. Test scope

| Item | Value |
| --- | --- |
| Test date | 2026-12-07 |
| Test environment recorded | 07:40:52 CET (06:40:52 UTC) |
| TLS network probe | 07:44:12.675109 CET (06:44:12.675109 UTC) |
| Supplementary certificate inspection | 07:49:25 CET (06:49:25 UTC) |
| Time zone | Europe/Berlin, UTC+01:00 |
| Endpoint | `smtp.revierwelt.de:5465` |
| Transport | Implicit TLS (`SMTP_SECURITY=tls`) |
| Test device | `RW-TEST-01` (neutral alias for a dedicated device confirmed by the operator) |
| Repository | `nocusham/ucon-trailcam-smtp`, branch `main` |
| Source commit reviewed | `2c379c44724b046b31f9632a648f96cc12d519e0` |
| Network probe | Standalone Python standard library probe using `smtplib.SMTP_SSL`, a 15-second timeout and `ssl.create_default_context()` |
| Supplementary diagnostic | `openssl s_client` with SNI and `openssl x509 -checkhost`, with no change to the trust configuration |
| Project probe | `smtp_probe.py` / `tools/smtp_probe.py`, reviewed statically |
| Evidence | Operator-supplied terminal output from the test system and read-only review of the GitHub source |

The test covered the standalone SMTP route. It ran independently of cameras, Ucon/UBIA credentials, the SDK and the production service. GitHub access during the test was read-only. The operator created a private temporary directory with `umask 077` and saved the sanitized TLS output as `tls-check.txt`. The report omits the personal directory path. Removal of the temporary directory remains unconfirmed.

## 2. Procedure and results

| Step | Result | Evidence or reason |
| --- | --- | --- |
| Test environment and dedicated test device | Passed | Environment output and operator confirmation |
| Review the GitHub baseline and source | Passed (static review) | Recorded the commit and reviewed the launcher, transport, message construction, size measurement and configuration |
| TLS certificate verification | **Failed** | Code 18, self-signed certificate |
| Hostname verification | **Failed (supplementary diagnostic)** | The Python probe stopped during trust verification. A separate OpenSSL hostname check rejected the certificate for `smtp.revierwelt.de` |
| Certificate inspection | Recorded | One certificate presented at 07:49:25 CET. PEM and fingerprint are in Section 2.4 |
| SMTP greeting and EHLO | Unreached | The TLS handshake failed |
| Local checkout and test message | Skipped | The test stopped before message preparation |
| Explicit authorization to send | Unrequested | The server identity verification prerequisite failed |
| Authentication and SMTP submission | Skipped | `Authentication attempted: NO` and `Mail submitted: NO` |
| SMTP acceptance after DATA | Untested | Zero messages submitted |
| Revierwelt portal import | Untested | Zero new test JPEGs sent and no import observation for this run |

### 2.1 Test environment

| Item | Observed value |
| --- | --- |
| Operating system | Ubuntu 26.04.1 LTS |
| `systemd-detect-virt` | `microsoft` |
| User ID | 1000 (unprivileged) |
| Interpreter | `/usr/bin/python3` |
| Python | 3.14.4 |
| Git | 2.53.0 |
| OpenSSL (CLI and Python) | 3.5.5, 2026-01-27 |

The operator ran the probe on the designated Linux test system. The virtualization result leaves the specific product and isolation boundary undetermined.

### 2.2 Source review and acceptance status

The static review used the recorded commit. The README and release roadmap at that commit listed certificate-verified TLS on port 5465 as open. The earlier JPEG import was documented separately because its diagnostic SMTP send ran with server identity verification disabled.

| File | Finding |
| --- | --- |
| `smtp_probe.py` | The compatibility launcher delegates to `tools.smtp_probe.main()` and preserves the historical helper imports. |
| `tools/smtp_probe.py` | The probe validates a local image file. It requires `--send` to submit a message and reports SMTP acceptance after a successful send. |
| `src/ucon_trailcam_smtp/smtp_settings.py` | Reads local SMTP settings, supports `tls` and an explicit port, and validates the authentication configuration. |
| `src/ucon_trailcam_smtp/smtp_transport.py` | Creates `ssl.create_default_context()` and uses `smtplib.SMTP_SSL` for `tls` with a 30-second timeout. It enforces a lower positive numeric SMTP `SIZE` before `send_message`. Acceptance after DATA remains conclusive if a later operation fails. |
| `src/ucon_trailcam_smtp/mail_message.py` | Provides image loading and validation, message construction and the call into the SMTP transport. |
| `src/ucon_trailcam_smtp/smtp_size.py` | `message_bytes()` measures the MIME message serialized with CRLF line endings. |
| `docs/CREDENTIALS.md` | Documents selecting a local secrets file through `UCON_SECRETS_FILE` and configuring SMTP. |
| `docs/RELEASE_ROADMAP.md` | Documents the configurable project default of 10 MiB (10,485,760 bytes) for the full SMTP message and the use of a lower advertised `SIZE` limit. |

The standalone network probe used the same Python default trust mechanism as the project transport. The static review found the project transport consistent with the verification requirement. The test stopped before cloning the checkout, running the project launcher or checking the actual SMTP configuration. It used no secrets file. The intended settings were `SMTP_HOST=smtp.revierwelt.de`, `SMTP_PORT=5465` and `SMTP_SECURITY=tls`. The standalone probe used the equivalent explicit arguments.

The single-message probe has no explicit check for the project's 10 MiB default. At a future send attempt, measure the message that will actually be submitted and enforce that limit locally before calling the single-message probe or its message and transport functions. The size measurement and check remain outstanding.

### 2.3 TLS, trust configuration and SMTP greeting

The standalone probe used the following connection call.

```python
import ssl
import smtplib

ctx = ssl.create_default_context()
client = smtplib.SMTP_SSL(
    "smtp.revierwelt.de", 5465, timeout=15, context=ctx
)
```

Before connecting, the probe confirmed `CERT_REQUIRED` and `check_hostname=True`. The trust configuration matched the previously recorded defaults for the same interpreter.

| Item | Observed value |
| --- | --- |
| Verify mode | `CERT_REQUIRED` |
| Hostname verification | `True` |
| CA file (`cafile`) | `/usr/lib/ssl/cert.pem` |
| CA directory (`capath`) | `/usr/lib/ssl/certs` |
| OpenSSL CA environment variable names | `SSL_CERT_FILE`, `SSL_CERT_DIR`, as reported by `get_default_verify_paths()`. The test did not determine whether they were set |
| X.509 certificates in context | 112 |
| X.509 CA certificates in context | 112 |
| CRLs in context | 0 |
| Trust verification | Failed |
| Failure phase | TLS certificate verification |
| Error class | `SSLCertVerificationError` |
| Verification code | `18` |
| Verification message | `self-signed certificate` |
| Verified server identity | Unestablished |
| TLS version and cipher | Unrecorded because the verified connection did not complete |
| Subject, issuer, SAN, validity and fingerprint | Unrecorded in this probe because it stopped before certificate inspection |
| Verified certificate chain | Unestablished |
| SMTP greeting status | Unrecorded |
| EHLO status | Unrecorded |
| Current SMTP `SIZE` | Unrecorded |

Sanitized terminal excerpt supplied by the operator, with the German labels translated.

```text
Test time: 2026-12-07T06:44:12.675109+00:00
Endpoint: smtp.revierwelt.de 5465
Verify mode: CERT_REQUIRED
Hostname verification: True
Trust store: {'x509': 112, 'crl': 0, 'x509_ca': 112}
Phase: TLS certificate verification
Error type: SSLCertVerificationError
Verify code: 18
Verify message: self-signed certificate
RESULT: FAIL
Authentication attempted: NO
Mail submitted: NO
```

The failure establishes that the probe could not verify the server identity with its configured trust store. Code 18 alone leaves the hostname match and provider-side cause undetermined. Hostname verification was enabled, and the probe stopped before establishing a hostname result. The first probe also left the certificate's identity relative to the historical test undetermined.

The Python acceptance probe ran with verification enabled. At 07:49:25 CET a separate OpenSSL diagnostic was allowed to continue through trust errors to capture the presented certificate. The operator left the trust store unchanged and made zero SMTP submissions, including on port 5025.

### 2.4 Supplementary inspection of the presented TLS certificate

The operator ran this diagnostic on December 7, 2026 at 07:49:25 CET (06:49:25 UTC) on the same designated Linux test system with OpenSSL 3.5.5. Its purpose was certificate capture and hostname checking following the acceptance failure.

The operator used the following connection command and filtered the local output for PEM blocks.

```bash
timeout 20s openssl s_client \
    -connect smtp.revierwelt.de:5465 \
    -servername smtp.revierwelt.de \
    -showcerts </dev/null
```

The client explicitly sent `smtp.revierwelt.de` as SNI. It ran without `-verify_return_error` so it could capture the certificate even if trust verification failed. It sent no SMTP authentication or message submission commands. The raw OpenSSL output was unavailable to the report author, so the TLS version, cipher and verification code for this second connection remain unrecorded.

| Certificate field | Observed value |
| --- | --- |
| Certificates presented | One (`cert-01.pem`). No additional chain certificates were observed |
| X.509 version | 3 |
| Subject | `CN=devextern03` |
| Issuer | `CN=devextern03` |
| Serial number | `17:3e:57:e6:04:cd:06:0a:52:93:2e:50:5f:67:7f:5a:18:16:95:1f` |
| Not before | 2018-12-04 10:03:46 UTC |
| Not after | 2028-12-01 10:03:46 UTC |
| Validity on test date | Within the stated time interval. Trust remained unestablished |
| Signature algorithm | `sha256WithRSAEncryption` |
| Public key | RSA, 2048 bits, exponent 65537 |
| Basic Constraints | `CA:FALSE` |
| Subject Alternative Name (SAN) | `DNS:devextern03` (only entry) |
| SHA-256 fingerprint (DER) | `F7:E6:E9:A6:4A:76:A5:ED:22:B5:52:26:39:53:D1:D7:3D:C7:27:64:32:CE:45:D9:DC:5E:15:5E:B7:BA:2C:86` |
| Hostname check for `smtp.revierwelt.de` | **Failed** |

The separate hostname check returned the following result.

```text
Hostname smtp.revierwelt.de does NOT match certificate
```

The command `openssl x509 -in cert-01.pem -noout -checkhost smtp.revierwelt.de` checked the captured certificate's hostname independently of CA trust. The check failed because its only DNS SAN was `devextern03`. Its common name was also `devextern03`. The matching subject and issuer, together with the earlier code 18, are consistent with a self-signed certificate. The diagnostic did not perform a separate cryptographic self-signature check. The certificate's dates and 2048-bit RSA key leave both the trust failure and hostname mismatch unresolved.

#### Complete presented certificate (PEM)

```pem
-----BEGIN CERTIFICATE-----
MIIC3zCCAcegAwIBAgIUFz5X5gTNBgpSky5QX2d/WhgWlR8wDQYJKoZIhvcNAQEL
BQAwFjEUMBIGA1UEAwwLZGV2ZXh0ZXJuMDMwHhcNMTgxMjA0MTAwMzQ2WhcNMjgx
MjAxMTAwMzQ2WjAWMRQwEgYDVQQDDAtkZXZleHRlcm4wMzCCASIwDQYJKoZIhvcN
AQEBBQADggEPADCCAQoCggEBAPC8VfFo2M783hY/YGgTJD9IP28S5jt4rFWvqzMK
8Af0DwW8AyuuTrRdtdOvPztNcVInvYrrP/CAlWFnmfluRqBcYdLbQfNzIvs7gk/N
8XNDYsfivR/DFlG6esLslVKlWwQ0x0wLE1NSgOsnTxQwLZ2VhbiqfuRwwEymtBkB
geX80mxAue+sX3LU9Po61alYzOu8BAoAJo1ITAfBdk5DtuzdBpI0gT/Ruo8SHe3G
0Ti3iGFKmzS8VoEyghx7omSceH5beUaja3K+Gi/n1p9IU6Kv0N4m1NQZhGMIwkER
LIR8SlFWoUEnnxOJCvSoC3EEebVcAE/zvx1O8aytaNKJUNMCAwEAAaMlMCMwCQYD
VR0TBAIwADAWBgNVHREEDzANggtkZXZleHRlcm4wMzANBgkqhkiG9w0BAQsFAAOC
AQEA8J1Lmj4iJ1gGEwBItcHQvDgprYvha/rREwvuEsooBwQQsoXOVSKIgCXHP79U
qwmX2mK1TLoeCL/zLiMsYd0qasEjIVmy5rPVJd7KTQTTyWwxs5xx9Jpb05iMnfAt
okDC0gqooC2HcjzlPcB3igT6/lK/8dI6FJjh5D6tz3SQ50ncSeadzmgplh7Xb+XK
0z10a+s17FVRZzAxYZXp8CElC+flmDsNNj+oj1HP3/cJp8WlYGjDmt71QJXQ5NjA
zdMTW1HzxIezYdQ9bXmEoyL4nZPR1Xa6i7S/eqSOkH1XPGn1oXk84j1up4P0C+4s
dn1sw4N86nbUKDqYYhyUBOryJg==
-----END CERTIFICATE-----
```

The PEM block is the public X.509 certificate with its public key and signature. The report author recalculated the SHA-256 fingerprint offline from the supplied PEM and confirmed it matched the terminal output. The author also reproduced the hostname mismatch offline. These checks used the supplied data without a new connection or a change to the trust store.

The 07:44:12 CET probe failed with code 18 before capturing a fingerprint or a separate hostname result. The 07:49:25 CET connection establishes which certificate was presented at that later time. Without a fingerprint from the first connection, the observations cannot establish that both received the same certificate. They also leave its relationship to the December 2 certificate unconfirmed. The evidence establishes a trust failure in the first connection and a hostname mismatch in the second. Trusting the later certificate would leave its hostname mismatch unresolved.

The local diagnostic saved the certificate and extracts as `chain.pem`, `cert-01.pem` and `certificate-report.txt` in the private temporary directory. The report omits the personal path. A verified certificate chain remains unestablished.

### 2.5 Synthetic JPEG, MIME message and SMTP submission

The TLS failure stopped the test before message preparation. The following entries refer to this run.

| Item | Status |
| --- | --- |
| Unique visible test marker and filename | Unassigned |
| JPEG validation | Skipped |
| Image dimensions, file size and SHA-256 | Unrecorded |
| MIME attachment (`image/jpeg`) | Not created |
| Serialized MIME message size | Unmeasured |
| Project default for the full SMTP message | 10,485,760 bytes (10 MiB), from the project configuration documentation |
| Current server `SIZE` | Unrecorded |
| Effective send limit | Undetermined |
| Dedicated test device | Available, alias `RW-TEST-01` |
| Authorization to send | Unrequested. Test device availability was the only confirmation obtained |
| Authentication | Not attempted |
| Submission attempts | 0 |
| SMTP acceptance after DATA or project success output | Unreached |
| Automatic retry | None |
| Portal import count, visible marker and time | Untested. No current operator observation |

SMTP acceptance and portal import are separate acceptance criteria. Both require evidence from a new send with a verified connection.

## 3. Comparison with the December 2, 2026 test

The December 2 evidence refers to source commit `56bd4882e27302575db6fdfa8b4eed1073f8190b`. [Historical SMTP verification evidence](TEST_EVIDENCE.md#server-verification-on-port-5465)

| Item | December 2, 2026 (historical) | December 7, 2026 |
| --- | --- | --- |
| Certificate verification with system CAs | Code 18 (`self-signed certificate`) | Code 18 (`self-signed certificate`) |
| Hostname verification | Code 62 in a separate check that trusted the presented certificate | Python probe stopped before a hostname result. The 07:49:25 CET OpenSSL check confirmed a mismatch |
| Implicit TLS on port 5465 | TLS 1.3 during the diagnostic send with server identity verification disabled | Verified connection failed |
| EHLO | 250 | Unreached |
| SMTP `SIZE` | 10,485,760 bytes | Unrecorded |
| JPEG file size on port 5465 | 1,021,695 bytes | No test JPEG created |
| SMTP acceptance | Confirmed with server identity verification disabled | Untested |
| Portal import | Confirmed | Untested |

The December 7 test reproduced code 18 with the default trust configuration. The December 2 result establishes diagnostic import, and the December 7 certificate inspection establishes a hostname mismatch for the later connection. Acceptance still requires a successful send with verified server identity.

## 4. Reason for stopping and prerequisites for a retest

Certificate verification on port 5465 failed with code 18. The supplementary inspection presented a certificate with `CN=devextern03` and `SAN=DNS:devextern03`, which failed the hostname check for `smtp.revierwelt.de`. The acceptance procedure requires verified server identity before SMTP authentication or submission.

Questions for Revierwelt

- Is `smtp.revierwelt.de:5465` an officially supported endpoint for implicit TLS with full certificate and hostname verification?
- Why does verification with the standard trust configuration return `self-signed certificate`? Why did the supplementary connection with SNI set to `smtp.revierwelt.de` receive a certificate for `devextern03`? Can Revierwelt serve a certificate and the required chain that validate with standard system CAs and identify `smtp.revierwelt.de`?
- If port 5465 is designed to use a different trust model, what are its officially documented and independently verifiable requirements? A change to the trust configuration would require a separately authorized test.

The general Revierwelt setup guide cited in the test brief documents port 5025. This run did not recheck the guide or establish official support for certificate-verified delivery on port 5465. [Revierwelt setup guide](https://wiki.revierwelt.de/index.php/knowledge-base/wildkamera-per-e-mail-mit-revierwelt-verbinden/)

Once the provider supplies a TLS configuration that passes standard trust and hostname verification, repeat the direct probe on the designated test system with `CERT_REQUIRED` and `check_hostname=True`. Require a verified server identity and `EHLO 250` before using the selected checkout. Then create and validate the JPEG, measure the full MIME message, configure the local SMTP settings and explicitly authorize one message to the dedicated test device. Verify TLS again on the sending connection, record SMTP acceptance and confirm the corresponding portal import. If SMTP acceptance is unclear, check the portal before considering another send. Avoid automatic retries.

## 5. Evidence limits and data handling

- The operator performed both network checks. The report evaluates the supplied sanitized terminal output. The report author used the PEM offline to reproduce the fingerprint and hostname mismatch.
- The operator confirmed the dedicated test device, represented here by the neutral alias `RW-TEST-01`.
- The TLS stop left local checkout execution, JPEG and MIME preparation, SMTP credentials, SMTP acceptance and portal import untested.
- The report omits credentials, recipient addresses, SIM and device identifiers, portal screenshots and raw SMTP transcripts. The test itself used read-only GitHub access.
- The result covers the standalone route and the observed test window. Camera integration and the reachability of other SMTP ports fall outside this test.

## 6. References

Source and project status at the reviewed commit

- [Commit 2c379c44724b046b31f9632a648f96cc12d519e0](https://github.com/nocusham/ucon-trailcam-smtp/commit/2c379c44724b046b31f9632a648f96cc12d519e0)
- [README](https://github.com/nocusham/ucon-trailcam-smtp/blob/2c379c44724b046b31f9632a648f96cc12d519e0/README.md)
- [Release roadmap](https://github.com/nocusham/ucon-trailcam-smtp/blob/2c379c44724b046b31f9632a648f96cc12d519e0/docs/RELEASE_ROADMAP.md)
- [Default SMTP message size](https://github.com/nocusham/ucon-trailcam-smtp/blob/2c379c44724b046b31f9632a648f96cc12d519e0/docs/RELEASE_ROADMAP.md#default-smtp-message-size)
- [Historical SMTP evidence and server verification](https://github.com/nocusham/ucon-trailcam-smtp/blob/2c379c44724b046b31f9632a648f96cc12d519e0/docs/development/TEST_EVIDENCE.md#server-verification-on-port-5465)
- [Checkout launcher](https://github.com/nocusham/ucon-trailcam-smtp/blob/2c379c44724b046b31f9632a648f96cc12d519e0/smtp_probe.py)
- [SMTP probe](https://github.com/nocusham/ucon-trailcam-smtp/blob/2c379c44724b046b31f9632a648f96cc12d519e0/tools/smtp_probe.py)
- [SMTP settings](https://github.com/nocusham/ucon-trailcam-smtp/blob/2c379c44724b046b31f9632a648f96cc12d519e0/src/ucon_trailcam_smtp/smtp_settings.py)
- [SMTP transport](https://github.com/nocusham/ucon-trailcam-smtp/blob/2c379c44724b046b31f9632a648f96cc12d519e0/src/ucon_trailcam_smtp/smtp_transport.py)
- [Message construction](https://github.com/nocusham/ucon-trailcam-smtp/blob/2c379c44724b046b31f9632a648f96cc12d519e0/src/ucon_trailcam_smtp/mail_message.py)
- [SMTP message size measurement](https://github.com/nocusham/ucon-trailcam-smtp/blob/2c379c44724b046b31f9632a648f96cc12d519e0/src/ucon_trailcam_smtp/smtp_size.py)
- [Credentials](https://github.com/nocusham/ucon-trailcam-smtp/blob/2c379c44724b046b31f9632a648f96cc12d519e0/docs/CREDENTIALS.md)

Background references from the test brief

- [Python 3.14 `SMTP_SSL`](https://docs.python.org/3.14/library/smtplib.html#smtplib.SMTP_SSL)
- [Python 3.14 `ssl.create_default_context`](https://docs.python.org/3.14/library/ssl.html#ssl.create_default_context)
- [Revierwelt help on connecting a trail camera by email](https://wiki.revierwelt.de/index.php/knowledge-base/wildkamera-per-e-mail-mit-revierwelt-verbinden/)
