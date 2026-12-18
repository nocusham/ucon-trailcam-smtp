"""Synthetic card, motion window and in-memory relays shared by DL04 tool tests."""
import tempfile
from unittest.mock import patch

from .test_dl04_inventory import InventoryFixture
from .test_dl04_original import HD, PREVIEW, ROW, STAMP, OriginalRelay
from .test_dl04_sd import T


class OriginalFixture(InventoryFixture):
    def setUp(self):
        super().setUp()
        self.first, self.second = OriginalRelay(self.clock), OriginalRelay(self.clock)
        self.udp.side_effect = [self.first, self.second]
        self.history.update(late_sample=True,
                            windows=[{'label': 'baseline', 'start': T, 'end': T + 5},
                                     {'label': 'motion_1', 'start': T + 10, 'end': T + 30},
                                     {'label': 'relay_2', 'start': T + 40, 'end': T + 50}],
                            photos=[{'alias': 1, 'stamp': STAMP, 'conflict': False}])
        self.root = self.card(ROW)
        self.options += ['--zone', 'UTC', '--sd-copy', str(self.root)]
        self.hd = self.root / 'HDPic/260101/000020_000_65535_PH.jpg'
        self.preview = self.root / 'SNAPS/260101/000020_000_65535_P.jpg'
        for path, data in ((self.hd, HD), (self.preview, PREVIEW)):
            path.parent.mkdir(parents=True)
            path.write_bytes(data)
        self.temp = self.home / 'scratch'
        self.temp.mkdir()
        self.enterContext(patch.object(tempfile, 'tempdir', str(self.temp)))
