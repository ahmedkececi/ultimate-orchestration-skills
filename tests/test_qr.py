"""Hand-entered QR vectors and a round trip through both renderers."""

from pathlib import Path
import re
import sys
import unittest
from xml.etree import ElementTree

import _test_env  # noqa: F401

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "qb-benchmarks" / "scripts"))
import qr


class QRTests(unittest.TestCase):
    def test_reed_solomon_and_byte_stream(self):
        # Standard HELLO WORLD example (the parity calculation is mode independent).
        message = [32, 91, 11, 120, 209, 114, 220, 77, 67, 64, 236, 17, 236, 17, 236, 17]
        self.assertEqual(qr._parity(message, 10), [196, 35, 39, 119, 235, 215, 231, 226, 93, 23])
        # 0100 | 00000101 | 68 65 6c 6c 6f | 0000, then pad and parity.
        self.assertEqual(qr._codewords(b"hello"), (1, bytes.fromhex(
            "40 56 86 56 c6 c6 f0 ec 11 ec 11 ec 11 ec 11 ec 16 4f df d4 8c 11 d1 5c 2f b7")))

    def test_version_one_against_core_image(self):
        # CIQRCodeGenerator, UTF-8 'hello', M, mask 0, omitting its outer border.
        expected = """111111100110001111111
100000101100001000001
101110100101101011101
101110100011001011101
101110101100101011101
100000100000101000001
111111101010101111111
000000000011100000000
101010100101000010010
001011000010001000011
010100101110100011111
110010000000001000010
011010110010101010000
000000001111010100111
111111100011011100111
100000100011110110000
101110101011011100011
101110100100001100110
101110101110100010101
100000100100001010010
111111101110101100011"""
        self.assertEqual(qr.matrix("hello"), [list(map(int, row)) for row in expected.splitlines()])

    def test_symbol_sizes_and_version_information(self):
        for version, capacity in enumerate((14, 26, 42, 62, 84, 106, 122, 152, 180, 213), 1):
            grid = qr.matrix(b"x" * capacity)
            n = 17 + 4 * version
            self.assertEqual(len(grid), n)
            self.assertTrue(all(len(row) == n and set(row) == {0, 1} for row in grid))
            if version in (7, 10):
                bits = "".join(str(grid[i // 3][n - 11 + i % 3]) for i in reversed(range(18)))
                self.assertEqual(bits, {7: "000111110010010100", 10: "001010010011010011"}[version])
        self.assertEqual(len(qr.matrix("ş" * 8)), 25)
        with self.assertRaises(ValueError):
            qr.svg("x" * 214)

    def test_rendered_modules_and_quiet_zone(self):
        value = "https://pc.test-net.ts.net:17443/#pair=" + "a" * 32
        grid = qr.matrix(value)
        n = len(grid) + 8
        expected = {(x, y) for y, row in enumerate(grid, 4) for x, bit in enumerate(row, 4) if bit}
        svg = ElementTree.fromstring(qr.svg(value))
        self.assertEqual(svg.get("viewBox"), f"0 0 {n} {n}")
        self.assertEqual(svg[0].get("fill"), "white")
        dots = re.findall(r"M(\d+) (\d+)h1v1h-1z", svg[1].get("d"))
        self.assertEqual({(int(x), int(y)) for x, y in dots}, expected)
        lines = qr.terminal(value, ansi=False).splitlines()
        self.assertEqual(len(lines), (n + 1) // 2)
        actual = set()
        for y, line in enumerate(lines):
            self.assertEqual(len(line), n)
            for x, cell in enumerate(line):
                if cell in "▀█":
                    actual.add((x, 2 * y))
                if cell in "▄█":
                    actual.add((x, 2 * y + 1))
        self.assertEqual(actual, expected)
        self.assertNotIn("<script>", qr.svg("<script>"))


if __name__ == "__main__":
    unittest.main()
