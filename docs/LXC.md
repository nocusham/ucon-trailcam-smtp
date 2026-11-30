# Debian 13 LXC reference environment

The LXC is the owner's intended target, not a requirement for this
application. The same installation contract applies to Linux VMs,
bare-metal systems and ordinary unprivileged users. See
[deployment architecture](../deploy/README.md).

Target: unprivileged Debian 13 LXC under Proxmox VE, standard bridged
network, DNS and outbound HTTPS, HTTP snapshot downloads, UDP relay
traffic and SMTP. No Docker, nesting, privileged container, public
inbound service or device passthrough required. Suggested starting
allocation: 1–2 vCPU, 1 GiB RAM, 8–16 GiB storage; adjust for original media.

The administrator may provision OS dependencies (python3, python3-venv,
ca-certificates, tzdata, and build tools/python3-dev if native KCP requires
them) and optionally a service account. Application installation is
performed as the chosen non-root account into its selected directory,
default ~/ucon-trailcam-smtp. No fixed /opt, /etc or /var application
directories. A system unit is optional; user systemd or manual operation
are also supported by the implemented development architecture.

Debian 13 Python 3.13 and native dependency installation are not yet
validated. Do not silently change pinned dependencies to bypass a build
failure. Use a new queue and media directory, not the active reference
state. Proxmox backup can supplement the private application backup.

**Production remains deferred.** S5.1–S5.4 reference acceptance has been reported. Prepare a separate disposable test LXC only; production activation requires later explicit approval. See readiness gates in PRODUCTION_READINESS.md.

## S5.5a target acceptance

Suggested test resources: 2 vCPU, 2 GiB RAM, 16 GiB root disk; Debian 13 amd64, unprivileged, normal networking, no extra nesting/device access, no production bind mounts or credentials. The extra disk/RAM is for temporary repeated wheel and venv builds, not a runtime minimum. Use the Proxmox console as root INSIDE the new container (not on the host) to provision OS dependencies:

```sh
apt update
apt install -y ca-certificates git python3 python3-venv tzdata dbus-user-session
adduser trailcam-test
```

Use the new account, clone the trusted repository (with your existing authorized Git access if required), fetch refactor/repository-layout and select the reviewed S5.5a commit. Run `bash deploy/check-target.sh`. Do not clone or transfer the live installation, queue or secrets. If a native dependency cannot build, retain the error and workspace; review before adding build-essential/python3-dev or changing anything. Do not use sudo pip or change pins. No daemon is contacted by package/installation tests; systemd lifecycle and lingering are later gates. No unit is installed or activated. Network access is for dependencies/Git only. The LXC is disposable and may be removed after testing, not promoted with synthetic state to production.

S5.4 reference acceptance at 0a6ccfe (owner-reported final success marker): actual keep-data uninstall, both complete purge paths, fresh reinstall, protected external fixtures and no service start. S5.1–S5.4 disposable lifecycle acceptance on reference host complete, except separate S5.1 package final marker not supplied. S5.5a adds deploy/check-target.sh requiring non-root Debian 13 x86_64 LXC with Python 3.13 and systemd PID 1; runs existing cache-free package and real disposable install checks using /usr/bin/python3, prints target metadata, no dependency pin changes or service activation. Test LXC only; no production container or live data. Owner must provision the disposable target and execute checks; not yet validated. S5.5b real maintenance lifecycle on target and S5.5c isolated systemd verification/lifecycle including user manager and lingering remain separate gates.

S5.5a initial target attempt at 750dbb0 (owner-provided): Debian GNU/Linux 13, Python 3.13.5 x86_64, LXC and systemd PID 1 checks passed, host kernel 7.0.12-1-pve. Metadata collection stopped at systemd --version (command not found for ordinary account); likely executable search path, not missing init. Use systemctl --version for client version metadata without contacting the daemon. Package and install checks not reached; reference retest pending. No runtime, dependency or OS changes.
