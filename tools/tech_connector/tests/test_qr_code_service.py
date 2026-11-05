from __future__ import annotations

import hashlib
import unittest

from tech_connector.services.qr_code_service import qr_matrix


class QRCodeServiceTests(unittest.TestCase):
    def test_official_apk_url_matches_known_good_qr_pattern(self):
        matrix = qr_matrix(
            "https://theentireworld.net/downloads/TechConnector-Mobile.apk"
        )
        modules = "".join(
            "1" if value else "0"
            for row in matrix.modules
            for value in row
        ).encode("ascii")

        self.assertEqual(matrix.size, 33)
        self.assertEqual(
            hashlib.sha256(modules).hexdigest(),
            "792d2f4ad4574099780c491bc1df33ef06fa55c9ccabe49883fa328e066d212d",
        )


if __name__ == "__main__":
    unittest.main()
