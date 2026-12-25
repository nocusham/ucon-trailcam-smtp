# XG-23 offline tests

These tests preserve the independent XEGA XG-23 reader experiments for the [internal camera library](../../../docs/INTERNAL_CAMERA_LIBRARY.md). They run entirely on synthetic inputs. The bridge does not install or import this directory.

## Run from the repository root

Use Linux, Python 3.12 or later, the Europe/Berlin time-zone database and a C compiler available as `cc`. The suite uses the Python standard library. It needs no package downloads, account, camera, SMTP server or camera SDK.

```sh
python3 -B -m unittest discover -s archive/research/xg23/tests -t . -v
```

The native test compiles the included KCP source into a temporary directory, loads the resulting library and passes messages between two endpoints in memory. The file tests also use temporary directories. The suite has no live login, camera connection or mail entry point.

## What the tests cover

| Suite | Coverage |
| --- | --- |
| [21 adapted follow-up tests](tests/test_read_probe.py) | Complete and incomplete lists, paging, identity and time windows, daylight saving, recording selection, transfer integrity, safe file creation, repeated events, KCP acknowledgements, close replies and reconnect timing. |
| [4 additional compatibility tests](tests/test_compatibility.py) | Packet round trips for all 1,501 supported lengths, split and queued frames, intraday filtering and rejection of a companion JPEG during an original transfer. |

The synthetic type-3 transfer checks a parser rule. The XG-23 hardware observations cover MP4 clips and type-2 companion JPEGs. Automatic original stills and continuous event intake remain open in [#32](https://github.com/nocusham/ucon-trailcam-smtp/issues/32). See the [earlier field results](../../../docs/development/XG23_UBOX_FOLLOWUP.md) and [compatibility review](../../../docs/development/XG23_UBOX_COMPATIBILITY.md).

## Provenance and privacy

The project owner reports creating the XG-23 investigation data and test materials with **ChatGPT Sol 6.2**. This checkout adapts the independent reader's December 4 follow-up. The [project license](../../../LICENSE) covers the project code. The upstream components below retain their own notices.

| Component | Origin and changes |
| --- | --- |
| [KCP](vendor/kcp/) | [skywind3000/kcp 1.7.1](https://github.com/skywind3000/kcp/tree/8004f7eba5d1bf33f0691eef5f887f2cd3140cb5) · [MIT notice](vendor/kcp/LICENSE). Both source files matched the tag before import. This copy uses LF line endings and removes trailing whitespace and extra final blank lines. |
| [Codec excerpt](vendor/ubox_p4p/codec.py) | [mahumadad/ubox-p4p](https://github.com/mahumadad/ubox-p4p/blob/6f9f87fc31da4eb86531a81b08b3b1ffa4db5fa8/p4p_crypto.py) · [MIT notice and disclaimer](vendor/ubox_p4p/LICENSE). The four codec functions and their tables match the pinned source. The short-tail handling is in the project test helper. |

The [source history](../../../docs/development/XG23_UBOX_EVIDENCE.md#implementation-provenance-and-project-decision) records earlier comparisons with the SDK. No SDK package or source file is bundled here. The runtime dependency review remains open in [#31](https://github.com/nocusham/ucon-trailcam-smtp/issues/31).

The import retains the tests and their offline helpers. It omits the archive, live account and network code, local state, logs, recordings, capture files, real media names and checksums. The [fixtures](tests/fixtures.py) use sample dates, invented capacity values, a generated solid-color 16 × 8 JPEG and an MP4 header. Tests supply a temporary state path and a synthetic boot identifier. The [local ignore rules](.gitignore) admit only the reviewed paths. Review any new fixture before adding its path.
