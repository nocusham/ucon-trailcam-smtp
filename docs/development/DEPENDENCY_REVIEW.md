# DL04 dependency review

**2026-12-18 · [Phase D](../RELEASE_ROADMAP.md#phase-d-implementation-decision) · [#31](https://github.com/nocusham/ucon-trailcam-smtp/issues/31)**

The owner selected [private DL04 source builds](../RELEASE_ROADMAP.md#private-dl04-source-builds) on Linux x86-64. This completes Phase D for that scope. The service sources match [the step 10 merge](https://github.com/nocusham/ucon-trailcam-smtp/commit/c965881813bc6561963ae7a4135b863bf89ffe6c). The operator builds the wheel and ZIP locally. The installer obtains the dependencies separately. The [private installation guide](../../deploy/README.md#private-source-installation) shows the build, digest check and inspection of a fresh installation. The checkout recorder has a separate test environment. Public release archives, bundled dependencies and preinstalled images require a fresh review. Publication and production activation remain subject to [#36](https://github.com/nocusham/ucon-trailcam-smtp/issues/36).

## What ships

- The application wheel contains the project runtime, metadata and [project license](../../LICENSE). Its [DL04 codec](../../src/ucon_trailcam_smtp/camera/_p4p.py) retains the complete upstream [MIT notice and disclaimer](https://github.com/mahumadad/ubox-p4p/blob/6f9f87fc31da4eb86531a81b08b3b1ffa4db5fa8/LICENSE). The wheel check compares each packaged module with the source, including that notice.
- The [locally built ZIP](../../deploy/README.md#private-source-installation) contains the project wheel, templates, selected deployment helpers, pins, documentation, license and manifest. It contains no dependency wheels. The package installer resolves dependencies separately. The [XG-23 research and notices](../../archive/research/xg23/README.md#provenance-and-privacy) remain outside both application artifacts.
- The recorder is a development tool. Use [its separate requirements](../../tools/requirements-capture.txt) in the private test environment. Existing test environments need a deliberate update before new recordings.

## Artifacts and advisory checks

The [digest list](dependency-inputs-2026-12-18.sha256) identifies the 24 reviewed public inputs for 20 package versions. The extra files are interpreter-specific KCP and Pillow artifacts. Each downloaded file matched its release-specific [PyPI metadata](https://docs.pypi.org/api/json/#get-a-release) by filename and SHA-256. None of the selected files was marked as yanked. Matching PyPI metadata establishes consistency with that source. It does not independently authenticate the publisher.

| Debian 13 x86-64, glibc 2.41 | KCP 0.1.6 input | Pillow 13.0.0 input | Step 10 tests | Extended check |
| --- | --- | --- | --- | --- |
| CPython 3.12.16 | CPython 3.12 manylinux 2.39 wheel | CPython 3.12 wheel | 908 passed | 914 passed |
| CPython 3.13.5 | CPython 3.13 manylinux 2.39 wheel | CPython 3.13 wheel | 908 passed | 914 passed |
| CPython 3.14.4 | Source archive, local wheel built with GCC 14.2.0 | CPython 3.14 wheel | 908 passed | 914 passed |

The extended check includes [six additional tests](../../tests/test_dependency_evidence.py) for the report and advisory handling. It checked the pinned pip version even when the new virtual environment already had it. Every package check used committed sources, verified wheel contents and ZIP manifests, imported installed modules outside the checkout and confirmed absence of the SDK. [Installation, update and rollback evidence](TEST_EVIDENCE.md#sdk-removal) is separate. This table describes one Linux target family. A different platform or Python version can select different artifacts.

The [OSV batch API](https://google.github.io/osv.dev/api/#tag/queries/operation/OSV_QueryAffectedBatch) returned no advisory IDs for the 13 distinct project build and reference versions or the eight KCP build versions, two of which overlap. The optional recorder pin `dnspython 2.8.0` had two advisories, [GHSA-45c3-73f7-pv4m](https://osv.dev/vulnerability/GHSA-45c3-73f7-pv4m) and [GHSA-vvf4-9x63-8xvv](https://github.com/advisories/GHSA-vvf4-9x63-8xvv). The first concerns DNS messages and the second concerns zone files. The recorder resolves DNS names and does not load external zone files. The reviewed replacement [2.9.2](https://github.com/rthalley/dnspython/releases/tag/v2.9.2) had no returned IDs. The digest list includes this replacement. PyPI also listed no active advisories for the 20 selected versions.

These results describe a point in time. They cover PyPI project versions, without an independent audit of bundled libraries, OS packages, Python itself, compiler, host recorder or transitive native code. Repeat the check on each intended target before release.

## Notices and native builds

| Scope | Package metadata observed |
| --- | --- |
| Direct runtime | httpx 0.28.1 (BSD-3-Clause), httpcore 1.0.9 (BSD-3-Clause), Pillow 13.0.0 (MIT-CMU), kcp 0.1.6 (MIT) |
| Other reference inputs | anyio 4.16.0 and h11 0.16.0 (MIT), certifi 2026.11.20 (MPL-2.0), idna 3.20 (BSD-3-Clause), packaging 26.4 (Apache-2.0 OR BSD-2-Clause), typing-extensions 4.16.0 (PSF-2.0) |
| Project build | pip 26.3, setuptools 84.2.1 and wheel 0.48.0 (MIT), plus packaging above |
| Additional isolated KCP build inputs | Cython 3.0.11 (Apache-2.0), attrs 26.1.0, entrypoint 2.1.0, named 1.4.2, poetry-core 2.5.0 and typing-aliases 1.10.1 (MIT), plus setuptools and typing-extensions above |
| Checkout capture only | dnspython 2.9.2 (ISC) |

All selected archives contained license or notice files. These labels summarize project metadata. They do not capture every component inside a wheel. In particular, retain the [KCP Python binding](https://pypi.org/project/kcp/0.1.6/) and [upstream C implementation](https://github.com/skywind3000/kcp/blob/master/LICENSE) notices when assessing a future binary image. Recheck embedded components including Pillow's native libraries, the certificate bundle and vendored build tools before any redistribution of dependencies.

For Python 3.14.4 the isolated builder reported eight packages. The corresponding wheels were resolved again and checked by hash. A second local build used the reviewed KCP source and these eight wheels with network package indexes disabled. The original build log lists versions only. It cannot verify the bytes of each temporary build input. The reviewed hashes cover the downloaded source and build wheels. They do not make a local compiler output reproducible or enforce a lock in the installer.

## Legacy dependency

The current wheel, development ZIP and dependency inputs exclude `p4p-camera-sdk`. Rebuilding an older program during rollback can still require version 0.1.16 in its own environment. The [upstream tag](https://github.com/ArtemKiyashko/p4p_camera_sdk/tree/v0.1.16) resolves to `327939db193116269fd06c6c86a25ae4affa44ad`. The PyPI provenance records for its [wheel](https://pypi.org/integrity/p4p-camera-sdk/0.1.16/p4p_camera_sdk-0.1.16-py3-none-any.whl/provenance) and [source](https://pypi.org/integrity/p4p-camera-sdk/0.1.16/p4p_camera_sdk-0.1.16.tar.gz/provenance) identify the same repository and revision. Both subject digests matched the downloaded files. No independent signature validation is claimed.

The wheel metadata supplies no SDK-wide license expression or license classifier. Its [NOTICE](https://github.com/ArtemKiyashko/p4p_camera_sdk/blob/327939db193116269fd06c6c86a25ae4affa44ad/NOTICE) attributes earlier MIT-licensed work. The [request for SDK terms](https://github.com/ArtemKiyashko/p4p_camera_sdk/issues/1) remains open. This review grants no approval for SDK use or redistribution in a legacy bundle. Keep the existing rollback material separate. Review any proposed legacy distribution independently.

## Repeat the check

Run the [package check](../../deploy/README.md#development-bundle) from a trusted checkout as a regular user with a supported interpreter and a fresh absolute report path. Inspect the commit and dependency versions, the package and recorder input hashes, any isolated build versions and every returned advisory. The report contains the digest of that run's development ZIP. Use a private directory for reports and logs. A clean advisory check alone does not establish that the artifacts match this review.

For an independent check of a directory containing all 24 reviewed downloads, run `sha256sum --check "$CHECKOUT/docs/development/dependency-inputs-2026-12-18.sha256"` from that directory. The filenames are relative. A different artifact, a changed version or a new target needs a fresh review. Keep the original evidence intact.
